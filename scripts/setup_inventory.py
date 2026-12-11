#!/usr/bin/env python3
"""Static inventory of a Claude Code setup (stdlib only). Never executes hooks.

Reports settings, hooks, CLAUDE.md sizes, memory, skills, agents, plugins and
MCP server names, with flags for common token sinks. Prints names and sizes only.
"""
import argparse, glob, json, os, re, sys

HOME = os.path.expanduser("~")
CL = os.path.join(HOME, ".claude")
HOT_EVENTS = {"UserPromptSubmit", "SubagentStart", "PreToolUse"}
flags = []


def make_scrub():
    home = HOME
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


def rd(p):
    try:
        with open(lp(p), encoding="utf8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def rj(p):
    t = rd(p)
    if t is None:
        return None
    try:
        return json.loads(t)
    except ValueError:
        return None


def frontmatter(text):
    """(name, description) from simple YAML frontmatter; handles folded/multi-line values."""
    if not text or not text.startswith("---"):
        return None, ""
    end = text.find("\n---", 3)
    fm = text[3:end] if end > 0 else ""
    out, key = {}, None
    for ln in fm.splitlines():
        m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", ln)
        if m:
            key = m.group(1); v = m.group(2).strip()
            out[key] = "" if v in (">", "|", ">-", "|-") else v.strip("\"'")
        elif key and ln.strip():
            out[key] = (out.get(key, "") + " " + ln.strip()).strip()
    return out.get("name"), out.get("description", "")


def est(n):
    return n // 4


def claude_md_files(root):
    res = []
    for name in ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md"), "CLAUDE.local.md"):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            res.append(p)
    skip = {"node_modules", ".git", "dist", "build", ".venv", "venv", "release", "graphify-out", ".claude"}
    base = root.rstrip("\\/").count(os.sep)
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d not in skip and not d.startswith(".")]
        if dp.count(os.sep) - base > 4:
            dns[:] = []
        if dp != root and "CLAUDE.md" in fns:
            res.append(os.path.join(dp, "CLAUDE.md"))
    return res


def show_settings(label, path, out):
    j = rj(path)
    if j is None:
        return
    out.append(f"  {label}: {path.replace(HOME, '~')}")
    if j.get("model"):
        out.append(f"    model: {j['model']}")
    if isinstance(j.get("env"), dict) and j["env"]:
        out.append(f"    env keys: {', '.join(sorted(j['env']))}")
    ep = j.get("enabledPlugins")
    if isinstance(ep, dict):
        on = sorted(k for k, v in ep.items() if v)
        off = len(ep) - len(on)
        out.append(f"    enabledPlugins ({len(on)} on, {off} off): {', '.join(on)}")
    hk = j.get("hooks")
    if isinstance(hk, dict):
        for ev, groups in hk.items():
            for g in groups if isinstance(groups, list) else []:
                for h in g.get("hooks", []) if isinstance(g, dict) else []:
                    cmd = (h.get("command") or h.get("url") or h.get("prompt") or h.get("type") or "")
                    cmd = " ".join(str(cmd).split())[:80]
                    out.append(f"    hook {ev}[{g.get('matcher', '*')}]: {cmd}")
                    if ev in HOT_EVENTS:
                        flags.append(f"hook on {ev} ({label}): {cmd[:50]}")
    if j.get("statusLine"):
        out.append("    statusLine: set")


def inventory_skills(base, tag, out):
    n = 0
    tot_desc = 0
    for sp in sorted(glob.glob(os.path.join(base, "*", "SKILL.md"))):
        t = rd(sp) or ""
        nm, desc = frontmatter(t)
        nm = nm or os.path.basename(os.path.dirname(sp))
        n += 1; tot_desc += len(desc)
        out.append(f"    {tag} skill {nm[:34]:34} desc={len(desc):<5} SKILL.md={len(t)}")
        if len(desc) > 500:
            flags.append(f"skill description >500 chars: {nm} ({len(desc)})")
    return n, tot_desc


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--projects", nargs="*", help="project paths (default: top 5 cwd by recent transcript size)")
    ap.add_argument("--json")
    a = ap.parse_args()
    out = []
    data = {}

    projects = a.projects
    if not projects:
        pd = os.path.join(CL, "projects")
        cands = []
        if os.path.isdir(pd):
            for d in os.listdir(pd):
                dp = os.path.join(pd, d)
                if not os.path.isdir(dp):
                    continue
                files = [os.path.join(dp, f) for f in os.listdir(dp) if f.endswith(".jsonl")]
                if not files:
                    continue
                files.sort(key=os.path.getmtime, reverse=True)
                size = sum(os.path.getsize(f) for f in files[:10])
                cwd = None
                with open(lp(files[0]), encoding="utf8", errors="replace") as fh:
                    for k, ln in enumerate(fh):
                        m = re.search(r'"cwd":"((?:[^"\\]|\\.)*)"', ln)
                        if m:
                            try:
                                cwd = json.loads('"' + m.group(1) + '"')
                            except ValueError:
                                pass
                            break
                        if k > 400:
                            break
                if cwd and os.path.isdir(cwd) and ".claude" + os.sep + "worktrees" not in cwd:
                    cands.append((size, cwd))
        merged = {}
        for s, c in cands:
            merged[c] = merged.get(c, 0) + s
        projects = [c for c, _ in sorted(merged.items(), key=lambda kv: -kv[1])[:5]]
    projects = [os.path.abspath(p) for p in projects]

    out.append("== Settings ==")
    show_settings("user", os.path.join(CL, "settings.json"), out)
    show_settings("user-local", os.path.join(CL, "settings.local.json"), out)
    for p in projects:
        show_settings(os.path.basename(p) + "/settings", os.path.join(p, ".claude", "settings.json"), out)
        show_settings(os.path.basename(p) + "/local", os.path.join(p, ".claude", "settings.local.json"), out)

    out.append("\n== CLAUDE.md (chars, est tokens = chars/4) ==")
    gp = os.path.join(CL, "CLAUDE.md")
    if os.path.isfile(gp):
        n = len(rd(gp) or "")
        out.append(f"  global: {n} chars ~{est(n)} tok")
        if n > 8000:
            flags.append(f"CLAUDE.md >8k chars: global ({n})")
    data["claude_md"] = {}
    for p in projects:
        for f in claude_md_files(p):
            n = len(rd(f) or "")
            rel = os.path.relpath(f, p)
            out.append(f"  {os.path.basename(p)}/{rel}: {n} chars ~{est(n)} tok")
            data["claude_md"][f] = n
            if n > 8000:
                flags.append(f"CLAUDE.md >8k chars: {os.path.basename(p)}/{rel} ({n})")

    out.append("\n== Memory (MEMORY.md) ==")
    md = os.path.join(CL, "projects")
    for p in projects:
        enc = re.sub(r"[^A-Za-z0-9]", "-", p)
        mp = os.path.join(md, enc, "memory", "MEMORY.md")
        if os.path.isfile(mp):
            n = len(rd(mp) or "")
            nfiles = len(os.listdir(os.path.dirname(mp)))
            out.append(f"  {os.path.basename(p)}: MEMORY.md {n} chars ~{est(n)} tok, {nfiles} files in dir")
            if n > 8000:
                flags.append(f"MEMORY.md >8k chars: {os.path.basename(p)} ({n})")

    out.append("\n== Skills (desc chars = always loaded) ==")
    n, td = inventory_skills(os.path.join(CL, "skills"), "user", out)
    out.append(f"  user skills: {n}, description chars total {td}")
    for p in projects:
        n, td = inventory_skills(os.path.join(p, ".claude", "skills"), os.path.basename(p)[:12], out)
        if n:
            out.append(f"  {os.path.basename(p)} skills: {n}, description chars total {td}")

    out.append("\n== Agents ==")
    for label, base in [("user", os.path.join(CL, "agents"))] + [(os.path.basename(p), os.path.join(p, ".claude", "agents")) for p in projects]:
        for ap_ in sorted(glob.glob(os.path.join(base, "*.md"))):
            t = rd(ap_) or ""
            nm, desc = frontmatter(t)
            fm_end = t.find("\n---", 3)
            mm = re.search(r"^model:\s*(\S+)", t[:fm_end] if fm_end > 0 else "", re.M)
            out.append(f"  {label[:12]} agent {(nm or os.path.basename(ap_))[:30]:30} model={mm.group(1) if mm else '(inherit)'} desc={len(desc)}")

    out.append("\n== Enabled plugins (from cache) ==")
    enabled = set()
    for sp in [os.path.join(CL, "settings.json")] + [os.path.join(p, ".claude", s) for p in projects for s in ("settings.json", "settings.local.json")]:
        j = rj(sp) or {}
        for k, v in (j.get("enabledPlugins") or {}).items():
            if v:
                enabled.add(k)
    cache = os.path.join(CL, "plugins", "cache")
    data["plugins"] = {}
    for key in sorted(enabled):
        plug, _, mkt = key.partition("@")
        vers = sorted(glob.glob(os.path.join(cache, mkt or "*", plug, "*")), key=lambda x: os.path.getmtime(x) if os.path.exists(x) else 0)
        if not vers:
            out.append(f"  {key}: not in cache")
            continue
        v = vers[-1]
        sk = glob.glob(os.path.join(v, "skills", "*", "SKILL.md")) + glob.glob(os.path.join(v, "commands", "*.md"))
        ag = glob.glob(os.path.join(v, "agents", "*.md"))
        dchars = 0
        for f in sk + ag:
            dchars += len(frontmatter(rd(f))[1])
        hset = {}
        srcs = []
        pj_ = rj(os.path.join(v, ".claude-plugin", "plugin.json")) or {}
        ph = pj_.get("hooks")
        if isinstance(ph, dict):
            srcs.append(ph)
        elif isinstance(ph, str):
            srcs.append(rj(os.path.normpath(os.path.join(v, ph))) or {})
        elif isinstance(ph, list):
            for x in ph:
                srcs.append(x if isinstance(x, dict) else (rj(os.path.normpath(os.path.join(v, x))) if isinstance(x, str) else {}) or {})
        for hf in sorted(glob.glob(os.path.join(v, "hooks", "*.json"))):
            srcs.append(rj(hf) or {})
        for hj in srcs:
            hh = hj.get("hooks", hj) if isinstance(hj, dict) else {}
            for ev, groups in (hh.items() if isinstance(hh, dict) else []):
                for g in groups if isinstance(groups, list) else []:
                    for h in g.get("hooks", []) if isinstance(g, dict) else []:
                        cmd = " ".join(str(h.get("command") or h.get("type") or "").split())[:80]
                        hset[(ev, g.get("matcher", "*"), cmd)] = 1
        nh = len(hset)
        for ev in sorted({e for e, _, _ in hset if e in HOT_EVENTS}):
            flags.append(f"plugin hook on {ev}: {plug}")
        out.append(f"  {key[:40]:40} skills/commands={len(sk):<3} agents={len(ag):<3} hooks={nh:<2} desc chars={dchars}")
        for (ev, mt, cmd) in sorted(hset):
            out.append(f"      hook {ev}[{mt}]: {cmd}")
        data["plugins"][key] = {"skills": len(sk), "agents": len(ag), "hooks": nh, "desc_chars": dchars}

    out.append("\n== MCP servers (names only) ==")
    cj = rj(os.path.join(HOME, ".claude.json")) or {}
    if isinstance(cj.get("mcpServers"), dict) and cj["mcpServers"]:
        out.append(f"  user (~/.claude.json): {', '.join(sorted(cj['mcpServers']))}")
    pj = cj.get("projects") if isinstance(cj.get("projects"), dict) else {}
    for p in projects:
        for k, v in pj.items():
            if os.path.normcase(os.path.abspath(k)) == os.path.normcase(p) and isinstance(v, dict) and v.get("mcpServers"):
                out.append(f"  {os.path.basename(p)} (~/.claude.json): {', '.join(sorted(v['mcpServers']))}")
        mj = rj(os.path.join(p, ".mcp.json"))
        if isinstance(mj, dict) and mj.get("mcpServers"):
            out.append(f"  {os.path.basename(p)} (.mcp.json): {', '.join(sorted(mj['mcpServers']))}")

    out.append("\n== Flags ==")
    for f in sorted(set(flags)) or ["none"]:
        out.append("  - " + f)
    data["flags"] = sorted(set(flags))
    data["projects"] = projects
    print(scrub("\n".join(out)))
    if a.json:
        with open(lp(a.json), "w", encoding="utf8") as fh:
            fh.write(scrub(json.dumps({"report": out, **data})))
    return 0


if __name__ == "__main__":
    sys.exit(main())
