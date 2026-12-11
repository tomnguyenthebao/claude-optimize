#!/usr/bin/env python3
"""Token / context usage report from Claude Code transcripts (stdlib only).

Reads ~/.claude/projects/*/*.jsonl (+ subagents). Prints only names, counts and
sizes: never prompt text or file contents. Use --json PATH for the full data.
"""
import argparse, collections, datetime as dt, json, os, re, statistics, sys

W_IN, W_CW, W_CR, W_OUT = 1.0, 1.25, 0.1, 5.0
SKIP_TYPES = {"api-request", "api-request-blob", "api-request-route", "api-request-shape",
              "file-history-snapshot", "file-history-delta", "data-flow-records"}
WT_RE = re.compile(r"(?:[\\/]\.claude[\\/]worktrees[\\/].*|--claude-worktrees-.*|[\\/]\.claude-worktrees[\\/].*)$")
CWD_RE = re.compile(r'"cwd":"((?:[^"\\]|\\.)*)"')
SECRET_RE = re.compile(r"[A-Za-z0-9_\-]{28,}")
BANDS = [(80000, "<80k"), (120000, "80-120k"), (160000, "120-160k"), (200000, "160-200k"), (None, ">200k")]


def make_scrub():
    home = os.path.expanduser("~")
    user = os.path.basename(home.rstrip("\\/"))
    forms = {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}
    m = re.match(r"^([A-Za-z]):[\\/]+(.*)$", home)
    if m:
        forms.add("/%s/%s" % (m.group(1).lower(), m.group(2).replace("\\", "/")))
    forms = sorted((f for f in forms if f), key=len, reverse=True)
    def scrub(t):
        for f in forms:
            t = re.sub(re.escape(f), "~", t, flags=re.I)
        if user:
            t = re.sub(r"(?<![A-Za-z0-9])" + re.escape(user) + r"(?![A-Za-z0-9])", "<user>", t, flags=re.I)
        return t
    return scrub


scrub = make_scrub()


def lp(p):
    p = os.path.abspath(p)
    if os.name == "nt" and len(p) > 240 and not p.startswith("\\\\?\\"):
        return "\\\\?\\" + p
    return p


def parse_ts(s):
    try:
        return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception:
        return None


def weighted(u):
    return (u[0] * W_IN + u[1] * W_CW + u[2] * W_CR + u[3] * W_OUT)


def norm_project(p):
    p = WT_RE.sub("", p or "").rstrip("\\/")
    return p or "(unknown)"


def decode_dir(name):
    return WT_RE.sub("", name)


def pct(vals, q):
    if not vals:
        return 0
    s = sorted(vals)
    return s[min(len(s) - 1, int(round(q * (len(s) - 1))))]


def band(ctx):
    for lim, lab in BANDS:
        if lim is None or ctx < lim:
            return lab


def tr_chars(c):
    """chars and image count of a tool_result content."""
    if isinstance(c, str):
        return len(c), 0
    n = im = 0
    if isinstance(c, list):
        for b in c:
            if isinstance(b, dict):
                if b.get("type") == "image":
                    im += 1
                elif isinstance(b.get("text"), str):
                    n += len(b["text"])
    return n, im


class Stats:
    def __init__(self):
        self.tot = collections.defaultdict(lambda: [0, 0, 0, 0, 0])   # (model,scope)->in,cc,cr,out,msgs
        self.proj = collections.defaultdict(lambda: {"w": 0.0, "msgs": 0, "subw": 0.0, "sessions": set()})
        self.sctx_main, self.sctx_sub = [], collections.defaultdict(list)
        self.bands = collections.Counter()
        self.compactions = 0
        self.subruns = collections.defaultdict(list)       # (type,model)->[(w,promptlen)]
        self.tcalls = collections.Counter()
        self.tchars = collections.defaultdict(lambda: [0, 0])
        self.big = []
        self.reads = collections.Counter()
        self.cmds = collections.Counter()
        self.skills = collections.Counter()
        self.att = collections.defaultdict(lambda: [0, 0, 0, 0])   # type -> chars_main,n_main,chars_sub,n_sub
        self.hooks = collections.defaultdict(lambda: [0, 0, 0, 0, ""])
        self.prompts = 0
        self.substarts = 0
        self.images = 0
        self.idle = {"5m": [0, 0], "60m": [0, 0]}          # gaps, cc tokens after
        self.cost = collections.defaultdict(float)
        self.sessions = set()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--since"); ap.add_argument("--until")
    ap.add_argument("--compare", action="store_true")
    ap.add_argument("--project")
    ap.add_argument("--projects-dir", default=os.path.join(os.path.expanduser("~"), ".claude", "projects"))
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--json")
    a = ap.parse_args()

    utc = dt.timezone.utc
    today = dt.datetime.now(utc).replace(hour=0, minute=0, second=0, microsecond=0)
    until = (dt.datetime.strptime(a.until, "%Y-%m-%d").replace(tzinfo=utc) if a.until else today) + dt.timedelta(days=1)
    since = dt.datetime.strptime(a.since, "%Y-%m-%d").replace(tzinfo=utc) if a.since else until - dt.timedelta(days=a.days)
    span = until - since
    pstart = since - span
    lo = pstart if a.compare else since

    def win(ts):
        if ts is None:
            return None
        if since <= ts < until:
            return 0
        if a.compare and pstart <= ts < since:
            return 1
        return None

    S = [Stats(), Stats()]
    seen_msg = {}               # message.id -> (win, entry) dedup
    agent_info = {}             # agentId -> (type, promptlen)
    skills_called = set()
    pf = a.project.lower() if a.project else None

    # collect files: main first, then subagents
    mains, subs = [], []
    if not os.path.isdir(a.projects_dir):
        print("projects dir not found:", a.projects_dir); return 1
    for d in os.listdir(a.projects_dir):
        dp = os.path.join(a.projects_dir, d)
        if not os.path.isdir(dp):
            continue
        for f in os.listdir(dp):
            fp = os.path.join(dp, f)
            if f.endswith(".jsonl"):
                mains.append((d, fp, None))
            elif os.path.isdir(fp):
                sd = os.path.join(fp, "subagents")
                if os.path.isdir(sd):
                    for g in os.listdir(sd):
                        if g.endswith(".jsonl"):
                            subs.append((d, os.path.join(sd, g), g[:-6].replace("agent-", "", 1)))
    cutoff = lo.timestamp()
    nfiles = 0
    tool_reg = {}              # tool_use id -> (name, project, win)
    sess_proj = {}
    cost_last = {}             # sessionId -> (cost, modelUsage, win)

    for kind, lst in (("main", mains), ("sub", subs)):
        for d, fp, aid in lst:
            try:
                if os.path.getmtime(lp(fp)) < cutoff:
                    continue
                fh = open(lp(fp), encoding="utf8", errors="replace")
            except OSError:
                continue
            nfiles += 1
            is_sub = kind == "sub"
            proj = None
            sub_msgs = []           # (win, model, w) for subagent run aggregation
            sub_first = None
            order = []              # deduped assistant entries in order for context analysis
            last_ts = None
            pf_checked = False
            if is_sub:
                proj = sess_proj.get(os.path.basename(os.path.dirname(os.path.dirname(fp))))
            if proj is None:
                with open(lp(fp), encoding="utf8", errors="replace") as ph:
                    for k_, pl in enumerate(ph):
                        m_ = CWD_RE.search(pl)
                        if m_:
                            try:
                                proj = norm_project(json.loads('"' + m_.group(1) + '"'))
                            except ValueError:
                                pass
                            break
                        if k_ > 400:
                            break
                if proj is None:
                    proj = norm_project(decode_dir(d))
                if not is_sub:
                    sess_proj[os.path.splitext(os.path.basename(fp))[0]] = proj
            with fh:
                for line in fh:
                    i = line.find('"type":"', 0, 600)
                    if i >= 0:
                        t0 = line[i + 8:i + 40].split('"', 1)[0]
                        if t0 in SKIP_TYPES:
                            continue
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    t = r.get("type")
                    if t in SKIP_TYPES:
                        continue
                    if t == "cost-state":
                        cost_last[(r.get("sessionId"), d)] = r
                        continue
                    if pf and not pf_checked:
                        pf_checked = True
                        if pf and pf not in proj.lower():
                            break
                    ts = parse_ts(r.get("timestamp", "")) if r.get("timestamp") else None
                    w = win(ts)
                    sid = r.get("sessionId") or d
                    st = S[w] if w is not None else None
                    if st:
                        st.sessions.add((proj, sid))
                    msg = r.get("message") if isinstance(r.get("message"), dict) else {}
                    if t == "assistant":
                        mid = msg.get("id")
                        usage = msg.get("usage") or {}
                        model = msg.get("model") or "unknown"
                        content = msg.get("content") if isinstance(msg.get("content"), list) else []
                        for b in content:
                            if isinstance(b, dict) and b.get("type") == "tool_use":
                                tid, name, inp = b.get("id"), b.get("name", "?"), b.get("input") or {}
                                if tid in tool_reg:
                                    continue
                                tool_reg[tid] = (name, proj, w)
                                if st is None:
                                    continue
                                st.tcalls[name] += 1
                                if name == "Read" and isinstance(inp.get("file_path"), str):
                                    st.reads[(sid, aid, inp["file_path"])] += 1
                                elif name in ("Bash", "PowerShell") and isinstance(inp.get("command"), str):
                                    st.cmds[(sid, aid, inp["command"].strip())] += 1
                                elif name == "Skill" and isinstance(inp.get("skill"), str):
                                    st.skills[(inp["skill"], proj)] += 1
                                    skills_called.add(inp["skill"])
                                elif name in ("Agent", "Task"):
                                    agent_info[tid] = (inp.get("subagent_type") or "general-purpose",
                                                       len(inp.get("prompt") or ""))
                        if model == "<synthetic>" or not usage:
                            continue
                        u = [usage.get("input_tokens") or 0, usage.get("cache_creation_input_tokens") or 0,
                             usage.get("cache_read_input_tokens") or 0, usage.get("output_tokens") or 0]
                        if mid and mid in seen_msg:
                            ent = seen_msg[mid]
                            if u[3] >= ent["u"][3]:
                                ent["u"] = u
                            continue
                        ent = {"u": u, "model": model, "ts": ts, "w": w, "proj": proj, "sid": sid, "gap": None}
                        if mid:
                            seen_msg[mid] = ent
                        if last_ts is not None and ts is not None:
                            ent["gap"] = (ts - last_ts).total_seconds()
                        order.append(ent)
                        if ts:
                            last_ts = ts
                    elif t == "user":
                        c = msg.get("content")
                        if ts and last_ts is None:
                            pass
                        is_prompt = False
                        if isinstance(c, str):
                            is_prompt = not r.get("isMeta")
                        elif isinstance(c, list):
                            for b in c:
                                if not isinstance(b, dict):
                                    continue
                                bt = b.get("type")
                                if bt == "tool_result":
                                    tid = b.get("tool_use_id")
                                    n, im = tr_chars(b.get("content"))
                                    reg = tool_reg.get(tid)
                                    if st:
                                        st.images += im
                                    if reg and st:
                                        nm = reg[0]
                                        st.tchars[nm][0] += n; st.tchars[nm][1] += 1
                                        st.big.append((n, nm, reg[1]))
                                        if len(st.big) > 400:
                                            st.big.sort(reverse=True); del st.big[a.top * 3:]
                                    tur = r.get("toolUseResult")
                                    if isinstance(tur, dict) and tur.get("agentId") and tid in agent_info:
                                        agent_info.setdefault("id:" + tur["agentId"], agent_info[tid])
                                elif bt == "image":
                                    if st:
                                        st.images += 1
                                elif bt == "text" and not r.get("isMeta"):
                                    is_prompt = True
                        if is_prompt and st and not is_sub:
                            st.prompts += 1
                    elif t == "attachment":
                        at = r.get("attachment") or {}
                        if st:
                            n = len(json.dumps(at, ensure_ascii=False))
                            ty = at.get("type", "?")
                            e = st.att[ty]
                            e[2 if is_sub else 0] += n; e[3 if is_sub else 1] += 1
                            hn = at.get("hookName")
                            if hn:
                                h = st.hooks[hn]
                                h[2 if is_sub else 0] += n; h[3 if is_sub else 1] += 1
                                h[4] = at.get("hookEvent") or h[4]
                    elif t == "system":
                        if r.get("subtype") == "compact_boundary" and st:
                            st.compactions += 1
                    if is_sub and sub_first is None and ts:
                        sub_first = w
            if pf and proj and pf not in proj.lower():
                continue
            if is_sub and order:
                first_win = order[0]["w"]
                if first_win is not None:
                    S[first_win].substarts += 1
            # per-file analysis of ordered assistant entries
            if order:
                ent0 = order[0]
                if ent0["w"] is not None:
                    c0 = ent0["u"][0] + ent0["u"][1] + ent0["u"][2]
                    if is_sub:
                        S[ent0["w"]].sctx_sub[ent0["model"]].append(c0)
                    else:
                        S[ent0["w"]].sctx_main.append(c0)
            run_w = 0.0
            for ent in order:
                ww = ent["w"]
                if ww is None:
                    continue
                st = S[ww]
                u = ent["u"]; wt = weighted(u)
                row = st.tot[(ent["model"], "sub" if is_sub else "main")]
                for k in range(4):
                    row[k] += u[k]
                row[4] += 1
                p = st.proj[ent["proj"]]
                p["w"] += wt; p["msgs"] += 1; p["sessions"].add(ent["sid"])
                if is_sub:
                    p["subw"] += wt
                else:
                    st.bands[band(u[0] + u[1] + u[2])] += 1
                    g = ent["gap"]
                    if g is not None:
                        if g > 300:
                            st.idle["5m"][0] += 1; st.idle["5m"][1] += u[1]
                        if g > 3600:
                            st.idle["60m"][0] += 1; st.idle["60m"][1] += u[1]
            if is_sub and order and order[0]["w"] is not None:
                mdl = collections.Counter()
                tw = 0.0
                for ent in order:
                    if ent["w"] is not None:
                        tw += weighted(ent["u"]); mdl[ent["model"]] += 1
                info = agent_info.get("id:" + aid)
                stype = info[0] if info else "unknown"
                plen = info[1] if info else 0
                S[order[0]["w"]].subruns[(stype, mdl.most_common(1)[0][0])].append((tw, plen))

    # cost-state: last record per session, windowed by session start
    for (sid, d), r in cost_last.items():
        st0 = r.get("startTime")
        ts = dt.datetime.fromtimestamp(st0 / 1000, utc) if isinstance(st0, (int, float)) else None
        w = win(ts)
        if w is None or not r.get("totalCostUSD"):
            continue
        mu = r.get("modelUsage") or {}
        if mu:
            for m, v in mu.items():
                if isinstance(v, dict):
                    S[w].cost[m] += v.get("costUSD") or 0
        else:
            S[w].cost["(total)"] += r["totalCostUSD"]

    # installed skills (names only)
    installed = set()
    home = os.path.expanduser("~")
    ud = os.path.join(home, ".claude", "skills")
    if os.path.isdir(ud):
        installed.update(x for x in os.listdir(ud) if os.path.exists(os.path.join(ud, x, "SKILL.md")))
    pc = os.path.join(home, ".claude", "plugins", "cache")
    if os.path.isdir(pc):
        for root, dirs, files in os.walk(pc):
            if "SKILL.md" in files and os.path.basename(os.path.dirname(root)) == "skills":
                rel = os.path.relpath(root, pc).split(os.sep)
                plug = rel[1] if len(rel) > 2 else ""
                installed.add(f"{plug}:{os.path.basename(root)}" if plug else os.path.basename(root))
            if root.count(os.sep) - pc.count(os.sep) > 7:
                dirs[:] = []

    # ------------------------------------------------------------ output
    def fk(n):
        n = float(n)
        for u_, d_ in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
            if abs(n) >= d_:
                return f"{n / d_:.1f}{u_}"
        return f"{n:.0f}"

    def delta(cur, prev):
        if not a.compare:
            return ""
        if not prev:
            return " (new)" if cur else ""
        return f" ({(cur - prev) / prev * 100:+.0f}%)"

    def total_w(st):
        return sum(weighted(v[:4]) for v in st.tot.values())

    out = []
    P = out.append
    P(f"Usage report {since:%Y-%m-%d}..{(until - dt.timedelta(days=1)):%Y-%m-%d} UTC"
      + (f" vs prev {pstart:%Y-%m-%d}..{(since - dt.timedelta(days=1)):%Y-%m-%d}" if a.compare else "")
      + (f" project~{a.project}" if a.project else "") + f"  files={nfiles}")
    cur, prv = S[0], S[1]
    P(f"weights: in 1, cache-write 1.25, cache-read 0.1, out 5. sessions={len(cur.sessions)}")

    P("\n[A] Totals by model x scope (tokens: in / cache-write / cache-read / out; weighted)")
    rows = sorted(cur.tot.items(), key=lambda kv: -weighted(kv[1][:4]))
    for (m, sc), v in rows[:a.top + 6]:
        P(f"  {m[:28]:28} {sc:4} msgs={v[4]:<6} {fk(v[0]):>7} {fk(v[1]):>7} {fk(v[2]):>7} {fk(v[3]):>7}  w={fk(weighted(v[:4]))}")
    tw, tp = total_w(cur), total_w(prv)
    mw = sum(weighted(v[:4]) for (m, sc), v in cur.tot.items() if sc == "main")
    P(f"  TOTAL weighted={fk(tw)}{delta(tw, tp)}  main={fk(mw)} sub={fk(tw - mw)} ({(tw - mw) / tw * 100 if tw else 0:.0f}% sub)")
    if cur.cost:
        P("  harness cost (cost-state, by session start): " + ", ".join(f"{m[:20]} ${c:.2f}" for m, c in sorted(cur.cost.items(), key=lambda x: -x[1])[:6]) + f"  sum=${sum(cur.cost.values()):.2f}")

    P("\n[B] Projects by weighted tokens")
    pr = sorted(cur.proj.items(), key=lambda kv: -kv[1]["w"])
    for p, v in pr[:a.top]:
        pw = prv.proj.get(p, {}).get("w", 0)
        P(f"  {os.path.basename(p)[:30]:30} w={fk(v['w']):>7} {v['w'] / tw * 100 if tw else 0:4.1f}%  sess={len(v['sessions']):<3} msgs={v['msgs']:<5} sub={v['subw'] / v['w'] * 100 if v['w'] else 0:3.0f}%{delta(v['w'], pw)}")

    P("\n[C] Context")
    def med(l): return int(statistics.median(l)) if l else 0
    P(f"  startup ctx main: median={fk(med(cur.sctx_main))} p90={fk(pct(cur.sctx_main, .9))} n={len(cur.sctx_main)}"
      + (f"  (prev median={fk(med(prv.sctx_main))})" if a.compare else ""))
    for m, l in sorted(cur.sctx_sub.items(), key=lambda kv: -len(kv[1]))[:6]:
        P(f"  startup ctx sub {m[:26]:26} median={fk(med(l))} p90={fk(pct(l, .9))} n={len(l)}")
    nb = sum(cur.bands.values()) or 1
    P("  main msgs by ctx band: " + "  ".join(f"{lab}={cur.bands[lab]} ({cur.bands[lab] / nb * 100:.0f}%)" for _, lab in BANDS))
    P(f"  compactions={cur.compactions}" + ("" if cur.compactions else " (none recorded)") + delta(cur.compactions, prv.compactions))

    P("\n[D] Subagents by type x model (runs, mean weighted tokens/run, mean prompt chars)")
    runs = sorted(cur.subruns.items(), key=lambda kv: -sum(x[0] for x in kv[1]))
    for (ty, m), l in runs[:a.top]:
        P(f"  {ty[:28]:28} {m[:22]:22} runs={len(l):<4} mean_w={fk(sum(x[0] for x in l) / len(l)):>7} total_w={fk(sum(x[0] for x in l)):>7} prompt={int(sum(x[1] for x in l) / len(l))}")
    P(f"  total subagent runs={sum(len(l) for l in cur.subruns.values())}{delta(sum(len(l) for l in cur.subruns.values()), sum(len(l) for l in prv.subruns.values()))}")

    P("\n[E] Tools")
    P("  calls (mean result chars): " + ", ".join(f"{n}={c}({int(cur.tchars[n][0] / cur.tchars[n][1]) if cur.tchars[n][1] else 0})" for n, c in cur.tcalls.most_common(a.top + 5)))
    big = sorted(cur.big, reverse=True)[:a.top]
    P("  largest results: " + "; ".join(f"{n} {fk(c)} {os.path.basename(p)[:18]}" for c, n, p in big))
    rd = collections.Counter()
    for (sid, aid, fp), c in cur.reads.items():
        if c >= 3:
            rd[(os.path.basename(fp), sid[:8])] = c
    P(f"  files Read >=3x in a session: {len(rd)}  " + "; ".join(f"{b} x{c}" for (b, _), c in rd.most_common(a.top)))
    cm = collections.Counter()
    for (sid, aid, cmd), c in cur.cmds.items():
        if c >= 3:
            cm[SECRET_RE.sub("<x>", " ".join(cmd.split()))[:60]] += c
    P(f"  identical shell cmds >=3x in a session: {len(cm)}")
    for c_, n in cm.most_common(a.top):
        P(f"    x{n} {c_}")

    P("\n[F] Skills")
    sk = collections.Counter()
    skp = collections.defaultdict(collections.Counter)
    for (nme, p), c in cur.skills.items():
        sk[nme] += c; skp[nme][os.path.basename(p)] += c
    for nme, c in sk.most_common(a.top + 5):
        P(f"  {nme[:34]:34} x{c}  " + ", ".join(f"{p[:16]}:{n}" for p, n in skp[nme].most_common(3)))
    called = {n for (n, _p) in cur.skills}
    never = sorted(n for n in installed if not any(n == s or n.endswith(":" + s) or s.endswith(":" + n) for s in called))
    grp = collections.defaultdict(lambda: [0, 0])
    for n in installed:
        pre = n.split(":", 1)[0] if ":" in n else ""
        grp[pre][0] += 1
        if n in never:
            pass
        else:
            grp[pre][1] += 1
    P(f"  installed={len(installed)}; by plugin (installed, called in window):")
    P("    " + "; ".join(f"{k}: {v[0]} installed, {v[1]} called" for k, v in sorted(grp.items()) if k))
    un = [n for n in never if ":" not in n]
    P(f"  user-level never called ({len(un)}): " + ", ".join(un[:20]) + (f" +{len(un) - 20} more" if len(un) > 20 else ""))

    P("\n[G] Injected context (chars)")
    STARTUP = ["skill_listing", "mcp_instructions_delta", "deferred_tools_delta", "deferred_tools_record", "instructions",
               "agent_listing_delta", "environment", "model", "session_context"]
    ms, ss = max(len(cur.sctx_main), 1), max(cur.substarts, 1)
    pp = max(cur.prompts, 1)
    P(f"  (a) startup context: mean chars per main session start (n={len(cur.sctx_main)}) / per subagent start (n={cur.substarts})")
    sm = ssub = 0
    for ty in STARTUP:
        v = cur.att.get(ty)
        if v:
            sm += v[0] / ms; ssub += v[2] / ss
            P(f"    {ty[:28]:28} main={fk(v[0] / ms):>7}  sub={fk(v[2] / ss):>7}")
    P(f"    {'SUM':28} main={fk(sm):>7}  sub={fk(ssub):>7}")
    v = cur.att.get("prompt_snapshot")
    if v:
        P(f"    prompt_snapshot (snapshot of system prompt, overlaps others; excluded from sums): main={fk(v[0] / ms)} sub={fk(v[2] / ss)} per start")
    P(f"  (b) per-turn injections: per main prompt (n={cur.prompts}) / per subagent start")
    others = [(ty, v) for ty, v in cur.att.items() if ty not in STARTUP and ty != "prompt_snapshot"]
    for ty, v in sorted(others, key=lambda kv: -(kv[1][0] + kv[1][2]))[:a.top + 4]:
        P(f"    {ty[:28]:28} total={fk(v[0] + v[2]):>7} ({v[1]}/{v[3]})  /prompt={fk(v[0] / pp)} /subagent={fk(v[2] / ss)}")
    P("  by hook (name [event]):")
    for hn, v in sorted(cur.hooks.items(), key=lambda kv: -(kv[1][0] + kv[1][2]))[:a.top]:
        P(f"  {hn[:40]:40} [{v[4][:18]}] {fk(v[0] + v[2]):>7} ({v[1]}/{v[3]})  /prompt={fk(v[0] / pp)} /subagent={fk(v[2] / ss)}")

    P("\n[H] Images")
    P(f"  count={cur.images}  est tokens={fk(cur.images * 1600)} (estimate, 1600 each){delta(cur.images, prv.images)}")

    P("\n[I] Idle gaps in main sessions (between consecutive assistant msgs), tokens cache-written by the next msg")
    for k in ("5m", "60m"):
        g, cc = cur.idle[k]
        P(f"  gap>{k}: {g} gaps, {fk(cc)} cache_creation tokens rewritten (~{fk(cc * W_CW)} weighted){delta(g, prv.idle[k][0])}")

    text = scrub("\n".join(out))
    print(text)

    if a.json:
        def dump(st):
            return {
                "totals": {f"{m}|{sc}": {"in": v[0], "cache_write": v[1], "cache_read": v[2], "out": v[3], "msgs": v[4], "weighted": weighted(v[:4])} for (m, sc), v in st.tot.items()},
                "projects": {p: {"weighted": v["w"], "msgs": v["msgs"], "sub_weighted": v["subw"], "sessions": len(v["sessions"])} for p, v in st.proj.items()},
                "startup_ctx_main": st.sctx_main, "startup_ctx_sub": st.sctx_sub, "bands": st.bands, "compactions": st.compactions,
                "subagents": {f"{k[0]}|{k[1]}": v for k, v in st.subruns.items()},
                "tool_calls": st.tcalls, "tool_result_chars": st.tchars, "largest_results": sorted(st.big, reverse=True)[:50],
                "reads_ge3": {f"{s}|{aid}|{os.path.basename(f)}": c for (s, aid, f), c in st.reads.items() if c >= 3},
                "cmds_ge3": {f"{s}|{aid}|{SECRET_RE.sub('<x>', c)[:60]}": n for (s, aid, c), n in st.cmds.items() if n >= 3},
                "skills": {f"{n}|{p}": c for (n, p), c in st.skills.items()},
                "attachments": st.att, "hooks": st.hooks, "prompts": st.prompts, "subagent_starts": st.substarts,
                "images": st.images, "idle": st.idle, "harness_cost": st.cost,
            }
        data = {"since": str(since), "until": str(until), "current": dump(S[0]), "skills_installed": sorted(installed), "skills_never_called": never}
        if a.compare:
            data["previous"] = dump(S[1])
        with open(lp(a.json), "w", encoding="utf8") as fh:
            fh.write(scrub(json.dumps(data, default=lambda o: sorted(o) if isinstance(o, set) else str(o))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
