# Playbook: signal, cause, fix, quality risk

Use the sections of `usage_report.py` (A-I) and `setup_inventory.py`. Each
entry: what you see, why, what to change, what it could cost in quality.
Savings are estimates: compute them from the measured counts.

## Startup context (report C)

**Signal**: main session startup context well above the user's own config
size (inventory: CLAUDE.md + memory + skill descriptions + MCP).
- Cause: large CLAUDE.md or memory index. Fix: move rarely needed detail into
  separate files that are read on demand; keep rules, drop history. Risk: low
  if rules stay; medium if facts Claude needs every session move out.
- Cause: many skill descriptions (always loaded). Fix: archive unused skills
  (report F "never called"), shorten long descriptions (>500 chars), scope
  plugins per folder via project `.claude/settings.json` `enabledPlugins`.
  Risk: low for skills unused in the window; ask about seasonal ones.
- Cause: many MCP servers or connectors. Fix: disable per project or per
  session; keep a disabled copy of the config. Risk: low; the user re-enables.
- Part of the baseline is the host's own system prompt and built-in tools.
  It is not configurable: do not promise savings there.

**Signal**: subagent startup large. Every subagent reloads CLAUDE.md, skills
list and SubagentStart hook output.
- Fix: gate SubagentStart injections (style or persona plugins) with an env
  flag or setting; keep CLAUDE.md lean. Risk: subagents lose the injected
  style; their output only goes back to the main thread, so usually none.

## Long context (report C bands, compactions)

**Signal**: a large share of main messages above 160k context.
- Cause: one session runs many tasks. Fix: one task per session; a handoff
  note when a milestone lands; a context-size warning hook. Risk: low if the
  handoff carries decisions; medium if it loses nuance.
- Cause: big tool results and images re-billed on every later turn (E, H).
  Fix: below.

## Injected context (report G)

**Signal**: high chars per prompt from hooks (UserPromptSubmit, PreToolUse).
- Fix: shorten the hook text; inject only when the prompt matches; inject
  once per session instead of every prompt. Risk: rules the hook enforces
  fade late in long sessions; keep a one-line reminder.

## Subagents (report D)

**Signal**: subagents carry most tokens; expensive model on mechanical runs.
- Fix: route search, log reading, test runs and fully specified edits to a
  cheap model; write specs with file, exact change and check command so the
  cheap model does not guess. Risk: medium; cheap models fail on vague work.
  Keep design, debugging and review on strong models; escalate on failure,
  never rerun the same agent on the same failure.

**Signal**: high mean tokens per run, or many runs per task.
- Fix: smaller prompts, compressed answers, one agent per independent chunk.
  Risk: low.

**Signal**: subagents spawned for 1-3 tool calls. Each start costs the full
startup context. Fix: do tiny lookups on the main thread. Risk: none.

## Tools (report E)

**Signal**: large mean result chars for Bash/PowerShell (tests, builds).
- Fix: pipe to a log file and show the tail or failing lines; add quiet
  commands to the project CLAUDE.md. Risk: low; full log stays on disk.

**Signal**: same file read 3+ times in a session. Fix: rule "do not re-read
unchanged files"; Grep then read with offset/limit for big files. Risk: none.

**Signal**: identical command repeated 3+ times. Cause: retry loops. Fix:
"never retry the same fix; diagnose first" rule. Risk: none.

## Images (report H)

**Signal**: many screenshots. Each is re-billed on every later turn.
- Fix: prefer text checks (DOM, numbers, logs); take screenshots in a
  subagent that returns numbers; scale images down. Risk: medium for visual
  work; keep one screenshot per review point.

## Cache (report I)

**Signal**: many idle gaps followed by large cache writes. The prompt cache
expired and the whole context was written again.
- Fix: start a fresh session from a handoff after long breaks in a big
  context instead of resuming. Risk: low.

## Models (report A)

**Signal**: strongest model on the main thread for routine work.
- Fix: a planning/execution model split, or a cheaper default with the
  strong model for design and hard debugging. Risk: medium; ask the user
  which work needs the strong model.

## Skills and plugins (report F, inventory)

**Signal**: plugin or skill never used in a folder over the window.
- Fix: disable it there (project settings), not globally. Risk: low.
**Signal**: a skill loaded many times per session. Cause: overlapping
triggers, or the skill reloads on every match. Fix: tighten its description.
Risk: low.

## Never

- Weaken permission, safety or audit settings to save tokens.
- Remove verification steps or tests.
- Delete user content; archive with a backup instead.
- Promise savings on the host's fixed system prompt.
