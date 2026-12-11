---
name: claude-optimize
description: Audit and optimize a Claude Code setup for token cost without losing quality. Measures where tokens go across sessions, subagents, tools, hooks, skills, plugins, MCP servers and CLAUDE.md files, ranks the most-used project folders, then proposes and (on approval) applies fixes with backups. Use when the user asks to cut token use, hit usage limits less, audit their Claude setup, find what is eating tokens, or "optimize claude".
---

# claude-optimize

Measure first, change second, verify third. Every fix must name its token
saving AND its quality risk. Cheap but worse is not an optimization.

## Principles

- Numbers come from the bundled scripts, not from guesses. Quote them.
- Fix the biggest folders first: usually 2-3 folders carry 80% of spend.
- Prefer scoping over removal: turn a plugin off in folders that never use it
  before uninstalling it everywhere.
- Prefer supported switches (settings, env, per-project config) over patching
  plugin code. A patch to `~/.claude/plugins/cache/` is lost on update: say so.
- Never trade away verification, judgement or design quality. Route mechanical
  work to cheaper models; keep reasoning on strong ones.
- Back up every file before editing it: `<file>.bak-YYYY-MM-DD`.
- Nothing changes without the user's explicit OK per fix or batch.

## Workflow

### 1. Scope (ask)

Ask with AskUserQuestion (multiple choice, recommended option first):
- How far back to audit: 14 days (Recommended), 7, 30, or custom.
- Scope: all projects (Recommended) or named folders only.
- Goal: hit usage limits less (subscription) or lower API cost. This decides
  whether cache reads matter (cost) or total volume does (limits).

### 2. Measure

Run from this skill's folder (stdlib Python 3.9+, read-only, prints no prompt
text). Send long output to a file and read the summary.

```
python scripts/usage_report.py --days <N> --compare --json "<tmp>/usage.json"
python scripts/setup_inventory.py --json "<tmp>/inventory.json"
```

Add `--project <substr>` to focus one folder. If the user has subagents, run
these in a cheap subagent and ask for the numbers back, not the raw output.

### 3. Diagnose

Rank the top folders by weighted tokens. For each, walk the signals in
`references/playbook.md` (signal, likely cause, fix, quality risk). Read
config files only where a signal points. Check facts before claiming them:
open the hook or plugin file a number points at.

Estimate each fix's saving from the measured numbers, e.g. "4.7k chars per
subagent start x 310 starts/14d = ~360k tokens/14d".

### 4. Report

Write a short ranked report (chat, or a file if the user wants one):

| # | Finding | Evidence | Fix | Est. saving / window | Quality risk | Reversible |

Then a "Keep as is" list: spend that buys quality (strong model on design,
verification runs, needed context). End with done-when metrics for the
rerun, e.g. "main msgs above 160k context below 15% (now 33%)".

### 5. Apply on OK

Ask which fixes to apply (AskUserQuestion, multiSelect, max 4 per dialog).
For each approved fix:
1. Back up the file.
2. Make the smallest edit that does the job.
3. Verify it: JSON still parses, hook test with sample stdin, script output.
4. Record file, change, backup path and check result.

Never edit permission or safety settings, never disable audit logs, never
delete user content. Tell the user which changes need a fresh session.

### 6. Follow up

Write a short note (where the user keeps notes, or the scratchpad) with the
baseline numbers, applied fixes, backups and the rerun command:

```
python scripts/usage_report.py --since <start> --until <end> --compare
```

Suggest rerunning after one window of normal use to confirm the savings.

## Files

- `scripts/usage_report.py` token use from transcripts in `~/.claude/projects`.
- `scripts/setup_inventory.py` static inventory of settings, hooks, plugins,
  skills, agents, MCP servers and CLAUDE.md sizes. Never runs hooks.
- `references/playbook.md` signals, causes, fixes and quality risks.
