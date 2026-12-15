# claude-optimize

A [Claude Code](https://claude.com/claude-code) skill that audits your setup
for token use and helps you cut it without losing output quality.

It reads your local session transcripts and config, works out where tokens
go, ranks your most-used project folders, and proposes fixes. Each fix comes
with an estimated saving and a quality risk. Nothing changes until you
approve it, and every edited file gets a backup first.

## What it measures

- Tokens by model and kind (input, cache write, cache read, output), main
  thread vs subagents, with weighted totals and the harness cost when present.
- Projects ranked by spend, with session counts and subagent share.
- Context size: startup context, messages by context band, compactions.
- Subagents by type and model: runs, tokens per run, prompt size.
- Tools: call counts, result sizes, largest results, repeated reads and
  repeated commands (retry loops).
- Skills called and never called; injected context per hook and per
  attachment type; screenshots; cache rewrites after idle gaps.
- Static inventory: settings, env, hooks, enabled plugins, skills and their
  description sizes, agents, MCP servers, CLAUDE.md and memory sizes.

The scripts are read-only, use only the Python standard library, never run
your hooks, and print no prompt text or file contents.

## Install

```
git clone https://github.com/tomnguyenthebao/claude-optimize ~/.claude/skills/claude-optimize
```

On Windows (PowerShell):

```
git clone https://github.com/tomnguyenthebao/claude-optimize "$env:USERPROFILE\.claude\skills\claude-optimize"
```

Needs Python 3.9 or newer on PATH. Start a new Claude Code session.

## Use

Ask Claude: "optimize my Claude setup" or "audit my token use". It asks how
far back to look (default 14 days), measures, reports, then applies the fixes
you pick.

Run the scripts yourself:

```
python scripts/usage_report.py --days 14 --compare
python scripts/usage_report.py --project my-app --top 20
python scripts/setup_inventory.py
```

Both accept `--json <file>` for the full data.

## How it decides

`references/playbook.md` maps each signal to its usual cause, a fix and the
quality risk. Principles: measure before changing, fix the biggest folders
first, scope before removing, prefer supported settings over patching plugin
code, keep strong models on design and debugging.

## Privacy

Everything runs locally. Transcripts never leave your machine unless you
send the report somewhere yourself.

## License

MIT
