# coordinator

Run a project from one **coordinator** session that steers many **worker** agents. Each worker runs in its own terminal, with a brief and a lane card.

The plugin brings the playbook (a skill), a CLI, a `/coordinator` command and hooks. The hooks tell each session whether it coordinates or works a lane, and remind workers to retire.

It works on its own. With [agent-bus](../agent-bus) it also messages workers, and with [task-tracker](../task-tracker) it shows each lane's tasks.

## Install

```
/plugin install coordinator --marketplace azoof-ahmed/claude-mods
```

Answer `y` to add the marketplace, then pick a scope. Python 3.9 or newer must be on PATH (or set the `python` option).

To get the whole setup, install the companions too:

```
/plugin install agent-bus --marketplace azoof-ahmed/claude-mods
/plugin install task-tracker --marketplace azoof-ahmed/claude-mods
```

## Quick start

```
/coordinator init                         # scaffold rules, templates, the question queue and config
/coordinator spawn worker-a .claude/coord/briefs/worker-a.md
/coordinator status                       # lanes, card states, questions for you, safe-to-close lanes
```

Or ask Claude: "coordinate this project with three workers". The `coordinator` skill covers the rest.

## What `init` creates

| Path (default) | What it is |
| --- | --- |
| `.claude/coord/RULES_CORE.md` | The short rules every worker reads first. Edit section 1 to describe your project. |
| `.claude/coord/lanes/README.md` | The lane-card template. A card is at most 150 lines and is the worker's handoff. |
| `.claude/coord/lanes/lanes.json` | Which lanes exist, where they run, and their generation. |
| `.claude/coord/briefs/TEMPLATE.md` | The brief template: goal, scope, steps, proof, constraints, report. |
| `.claude/coord/briefs/RESUME.md` | The successor startup: read the rules, the card and the backlog, then work. |
| `.claude/coord/briefs/scheduler.md` | A scheduler worker that grants one heavy job at a time, by RAM, battery and the user's activity. |
| `.claude/coord/briefs/HANDOFF_PROTOCOL.md` | How a worker retires and how a successor resumes. |
| `.claude/coord/reports/questions.jsonl` | The question queue: questions for the user, asked at status time and never blocking. |
| `.claude/claude-mods.json` → `coordinator` | The resolved configuration, shared by every worker. |

With agent-bus installed, `init` also creates the bus and registers the roles (default: `coordinator,scheduler`).

## Commands

`/coordinator <verb>` runs `coord.py <verb>`. Sessions also get the CLI as `$COORD_CLI`.

| Verb | What it does |
| --- | --- |
| `init [--roles a,b] [--force]` | Scaffolds the files above. Existing files are kept unless you pass `--force`. |
| `spawn <role> [brief] [--model M] [--repo P] [--profile lean\|full] [--mcp a,b] [--coordinator] [--dry-run]` | Starts a worker on a brief (default: the resume brief) through the backend. `--profile` and `--mcp` set the lane's [worker profile](#lean-workers); the lane keeps them, so `respawn` and `resume` start its successor the same way. It refuses past `maxLanes`; the coordinator's own lane (role `coordinator`, or `--coordinator`) never counts, so a coordinator can always start its successor. A tmux session still running an earlier generation of the role is killed first. |
| `retire <role> [--close]` | Asks the worker, by urgent bus mail, to update its card and stop. `--close` also closes its terminal. |
| `respawn <role>` | Closes the worker and starts a successor on the resume brief. The successor picks up from the card. It refuses if the old worker is still running after the close. |
| `status` | A report: live lanes with their card's State lines, open questions, safe-to-close lanes, orphan sessions and detached lanes, and the coordinator's inbox. An orca lane whose terminal is gone, with nothing left running, is marked closed. |
| `lanes [--json]` | Lanes with backend, generation, card age and size, tracker tasks and the last SAFE TO CLOSE / KEEP OPEN. |
| `close-idle [--dry-run]` | Closes lanes whose last word is SAFE TO CLOSE. |
| `reap [<role>...] [--dry-run]` | Kills the orphan sessions (a retired or replaced lane, see below), or every session of the named lanes. Never a live lane that is only detached. |
| `ask "<q>" [--from R] [--options "a\|b"]` | Queues a question for the user. |
| `questions [--all]` | Lists open questions (or all of them). |
| `answer <qid> "<a>"` | Records the answer and sends it to the asker on the bus. |
| `preflight [--min-ram-gb N] [--min-battery P] [--max-user-idle-s S]` | GO (exit 0) or WAIT (exit 1) for a heavy job, with the reasons. Works on Windows, Linux and macOS. |
| `usage [--probe] [--json] [--debug]` | The latest usage reading (session and weekly %). `--probe` reads `/usage` now (orca, herdr, nicotine, tmux). `--debug` saves every raw screen read to `<reportsDir>/usage-debug/`. |
| `usage-watch [--start] [--once] [--probe] [--debug]` | Probes usage on the `probeIntervals` schedule and alerts the coordinator at the thresholds. A reading younger than the interval is reused (and says so); one without numbers never is, and a probe that reads no numbers never replaces a good reading. `--probe` forces a probe now. `--start` runs it in its own terminal. |
| `pause [--tick] [--wait]` | The graceful pause: asks every live lane to checkpoint and stop. `--tick` advances it; `--wait` runs it to the end. The plugin ticks it every minute. |
| `paused` | A worker reports that it has checkpointed (uses `AGENT_BUS_ROLE`, or `--role`). |
| `resume [--dry-run]` | Respawns every paused lane from its card on the resume brief. |
| `config` | The resolved configuration. |

## Backends

| `backend` | How a worker starts | Retire/close |
| --- | --- | --- |
| `manual` (default) | Prints the command, with `AGENT_BUS_ROLE` set, for you to run in a new terminal. | You close it. |
| `orca` | `orca terminal create --worktree path:<repo> --title <role>`, then the worker command is typed into it. The handle is registered on the bus. | `orca terminal close --tab` |
| `herdr` | A tab labelled `<role>` in the herdr workspace that already has a pane in `<repo>` (else a new, unfocused workspace named after the repo): `herdr tab create --env AGENT_BUS_ROLE=<role> --env COORD_LANE=...`, then `herdr pane run`. The lane keeps the pane id (registered on the bus), the tab id and the terminal id. | `herdr tab close` |
| `nicotine` | A nicotine agent named `<role>`: `nicotine --json agent run -n <role> -- sh -c 'cd <repo> && COORD_LANE=... AGENT_BUS_ROLE=<role> <workerCommand>'`, run from `<repo>`. The nicotine daemon starts the agent, so it inherits the daemon's environment: the command first unsets every inherited `AGENT_BUS_*` and `COORD_*` variable, and `NICOTINE_AGENT`/`NICOTINE_BROWSER_TAB` while they still name the spawner, then sets the lane's env and cwd. The lane keeps the agent id as its handle, plus its name and nicotine session. `status` counts a lane live while `nicotine agent ls` lists its id as live. The usage probe reads the screen with `nicotine agent read --scrollback`. | `nicotine agent kill`, then `agent rm --force`, only while the id still carries the lane's name |
| `tmux` | `tmux new-window -n <role> -c <repo> -e AGENT_BUS_ROLE=<role>`, in the current session or a detached `coord` session. | `tmux kill-window` |
| `wt` | A new Windows Terminal tab (`wt -w 0 nt --title <role> -d <repo>`). | You close it. |
| `auto` | `nicotine` inside a nicotine agent (`NICOTINE_AGENT`), `herdr` inside a herdr pane (`HERDR_ENV=1`), `orca` inside an Orca terminal (`ORCA_TERMINAL_HANDLE`) while the Orca app runs, `tmux` inside tmux, else `manual`. An Orca terminal outlives the Orca app (its terminal host daemon keeps it), but new tabs need the app: when the app isn't running (no `orca-runtime.json`, or `orca terminal create` answers `runtime_unavailable`), `auto` uses tmux instead (a detached `coord` session outside tmux; `tmux attach -t coord`), or `manual` without tmux, and says so. An explicit `orca` backend fails with that reason. The setting stays `auto` in the project file and is resolved by each session, so one project can be run from Orca one day and from herdr the next. | As above |

**nicotine agents run as kind `sh`**, so nicotine's Claude usage tracking does not cover them. `nicotine agent new claude -n <role> -- <args>` would keep it, but nicotine has no `--env` flag to carry the lane's env, and it would bypass `workerCommand`. coord will switch once nicotine gains `--env`.

**herdr pane ids** (`w1:p3`) are stable while the herdr server runs but can be renumbered when it restarts. A herdr lane is therefore found by its terminal id first; its pane id counts only while that pane's tab still carries the lane's name. Every lane records its own backend, so lanes started under orca keep closing through orca after a project switches to herdr or `auto`.

**Wrappers that run the agent in their own tmux session** (claude-auto-retry, for one) only attach the terminal to that session, so closing the terminal leaves the agent running, detached, beside its successor. Every close (`retire --close`, `respawn`, `close-idle`, a pause interrupt) therefore also kills the tmux sessions whose environment names the lane: `ORCA_TERMINAL_HANDLE` = its handle, or `COORD_LANE` = `<project root>#<role>` (spawn exports it; a session from an older worker without it matches on `AGENT_BUS_ROLE`). Inside herdr the session's `HERDR_PANE_ID` is recorded as its handle for `status`, but never matches a lane on its own: a pane id can be reused after a herdr restart, and herdr lanes always carry `COORD_LANE`. Sessions are targeted by id, and their processes are waited for, then sent SIGTERM and SIGKILL, only while each pid's start time is unchanged. The caller's own session is never touched.

`status` lists two kinds of leftover session. An **orphan** provably should not run: its lane is closed or paused, or the lane's live terminal is another one (a successor). A bare `reap` kills orphans. A **detached** lane is live but its terminal is gone (an Orca or herdr restart, a tab closed by mistake): its agent may still be working, so it is only listed, with the `tmux attach` command to get it back; `reap <role>` stops it. Coordinator lanes (role `coordinator`, or spawned with `--coordinator`) are skipped by `pause`, `close-idle` and a bare `reap`; only `retire`, `respawn` or `reap <role>` touch them.

The worker command comes from two templates:

- `workerCommand`, default `claude --model {model} {flags} "{prompt}"`;
- `workerPrompt`, default `Read {brief} and execute it. Your role is {role}.`

Add flags such as a permission mode to `workerCommand`. `{flags}` is where the worker profile's Claude Code flags go. A template without `{flags}` (one saved by an older `init`) gets them right after its leading `claude`; a template that doesn't start with `claude` gets none, with a note.

## Lean workers

A worker starts with everything its user has: every MCP server's deferred tools and instructions, every skill's listing. A coding lane uses almost none of it, and pays for it in every call. The `lean` profile (the default) starts workers with only what the lane names:

| Key | Default | What it does |
| --- | --- | --- |
| `workerProfile` | `lean` | `lean` passes the flags below; `full` passes none (the worker gets everything). `spawn --profile` sets it per lane. |
| `workerMcp` | (none) | The MCP servers a lean worker keeps, comma-separated: names from `~/.claude.json` (user and this project's local servers) or `.mcp.json`, or paths to MCP config files. coord writes the named ones to `<cardsDir>/profiles/<role>.mcp.json` and passes `--strict-mcp-config --mcp-config=<file>`. With none, `--strict-mcp-config` alone: no MCP servers at all, claude.ai connectors and plugin servers included. `spawn --mcp` sets it per lane (`--mcp none` for none). A plugin's server has no entry in those files: give it as a config file. |
| `workerSkills` | `all` | `none` adds `--disable-slash-commands`: no skills and no slash commands. |
| `workerDisallowedTools` | (none) | `--disallowedTools=<value>`, e.g. `WebSearch,NotebookEdit`. |
| `workerSettings` | (none) | `--settings=<file>`: a settings file, or a JSON object that coord writes to `<cardsDir>/profiles/<role>.settings.json`. Use it for `skillOverrides` (per skill: `on`, `name-only`, `user-invocable-only`, `off`) and `enabledPlugins`. |

`workerProfile`, `workerMcp` and `workerSkills` are also plugin options; all five can be set in the project file.

**Measured** (Claude Code 2.1.334, Opus, `claude -p` in an empty folder with this machine's user setup: 43 skills, 4 MCP servers with 151 deferred tools; the first call's input tokens from the transcript's usage fields, within 150 tokens across two runs):

| Flags | First call | Saved |
| --- | --- | --- |
| none (`full`) | 31.3k | |
| `--strict-mcp-config` (`lean`, the default) | 26.1k | 5.1k |
| `lean` + `workerSkills: none` | 23.5k | 7.8k |
| `lean` + `workerSettings: {"skillOverrides": {...: "name-only"}}` for the 40 skills a coding lane doesn't use | 18.9k | 12.3k |

`name-only` beats `none` here: with no skill listing at all, Claude Code loads more tool definitions up front. A worker's real baseline adds the project's CLAUDE.md files and its brief, card and rules reads, and the servers of the project it runs in (the lanes measured in issue #22 started at 50k); the savings carry over.

## Options

Set them in `/config`, or in settings under `pluginConfigs["coordinator"].options`. A project's `.claude/claude-mods.json` (written by `init`) wins over these, so one repo can differ from your defaults.

| Option | Default | What it does |
| --- | --- | --- |
| `backend` | `manual` | `manual`, `auto`, `orca`, `herdr`, `nicotine`, `tmux` or `wt` (see Backends). |
| `shell` | `auto` | How `AGENT_BUS_ROLE` is set before the command: `auto` (PowerShell on Windows, POSIX elsewhere), `posix`, `powershell` or `cmd`. |
| `workerCommand` | `claude --model {model} "{prompt}"` | The worker command template. |
| `workerPrompt` | `Read {brief} and execute it. Your role is {role}.` | The worker's first prompt. |
| `workerModel` | `opus` | `{model}` in the template. `spawn --model` overrides it per lane. |
| `maxLanes` | `6` | The number of concurrent live lanes. |
| `workerProfile`, `workerMcp`, `workerSkills` | `lean`, none, `all` | See [Lean workers](#lean-workers). |
| `retireTokens` | `0` | A fixed number of context tokens at which a worker is told to update its card and retire (again every further 10%). `0`: retire at `retireFraction` of the window. |
| `retireFraction` | `0.6` | With `retireTokens` 0, a worker retires at this share of its model's context window: 600k on a 1M window, 120k on 200k. When the window is unknown, at 400k. A project file from an older `init` holds `retireTokens: 250000`, the old default; without `retireFraction` beside it, it counts as 0. |
| `pauseWeeklyPercent` | `80` | Weekly usage at which the coordinator is alerted to run the graceful pause. |
| `pauseSessionPercent` | `97` | 5-hour session usage at which every session is told to checkpoint and pause itself. |
| `probeIntervals` | `0:60,70:20,78:10` | The watcher's schedule as weekly%:minutes steps: every 60 min, every 20 from 70%, every 10 from 78%. |
| `probeCommand` | `claude --model haiku` | The throwaway session the watcher opens to read `/usage`. |
| `pauseReminderMin` | `10` | Minutes before a silent lane gets one reminder. |
| `pauseGraceMin` | `20` | Minutes before a silent lane is interrupted and its terminal closed. |
| `minFreeRamGb` | `4` | `preflight` answers WAIT below this. |
| `minBattery` | `40` | `preflight` answers WAIT below this when not charging. |
| `python` | `python` | The interpreter for the CLI. |

### Paths

Paths belong to one project, so they are not plugin options: set `repos`, `busDir`, `trackerDb`, `rulesFile`, `briefsDir`, `cardsDir`, `reportsDir` in the `"coordinator"` section of the project's `.claude/claude-mods.json`. A path that still comes from an old option or the environment (`COORD_BUS_DIR` and so on) is used with a warning when it is inside the project or its main checkout, and refused when it is outside; the next version stops reading it. A git worktree without its own section uses its main checkout's file and state. A worker started by `coord spawn` uses its coordinator's project, named by `COORD_LANE`, whatever its folder holds, as long as that project uses this plugin; this applies in that project's repository and worktrees, in the repository its lane was started in and in the project's `repos`, nowhere else. `init` lists the files it writes and refuses when any is outside the project. `-h` or `--help` after any verb only prints help, and an unknown flag is an error; inside free text both are words of it.

| Key | Default | What it is |
| --- | --- | --- |
| `repos` | `.` | Comma-separated repo paths workers start in. The first is the default. |
| `busDir` | `.claude/bus` | The agent-bus directory. |
| `trackerDb` | `.claude/tasks/tasks.db` | The task-tracker db, read-only, for lane tasks. |
| `rulesFile` | `.claude/coord/RULES_CORE.md` | The rules core. |
| `briefsDir` | `.claude/coord/briefs` | Briefs, the resume brief, the scheduler brief and the handoff protocol. |
| `cardsDir` | `.claude/coord/lanes` | Lane cards and `lanes.json`. |
| `reportsDir` | `.claude/coord/reports` | Progress logs, the question queue, and the message fallback without the bus. |

## What the hooks do

- **Session start, in a project that ran `init`:**
  - a coordinator session (no role, or the role `coordinator`) is told the live lanes, the open questions and the CLI;
  - a worker (`AGENT_BUS_ROLE` set) is pointed at the rules and its card.

  Other projects get nothing.
- **Every 10 tool calls**, the plugin reads the session's context size, its model's context window and the usage windows:
  - past the retirement point (`retireTokens`, or `retireFraction` of the window), it adds a retirement reminder;
  - in the coordinator session, at `pauseWeeklyPercent` of the weekly window, it adds a "start the graceful pause"
    note and a toast, once per crossing;
  - in every session, at `pauseSessionPercent` of the 5-hour window, it adds a checkpoint-and-pause notice.
- **The status line** shows `coord: N/M lanes, Q question(s)` in the coordinator session.
- **Nothing else.** With nothing to say, the hooks add nothing to the model's context. (The `hook_success` entries a transcript records for every tool call come from command hooks in settings, such as Orca's or cmux's, which print `{}`. They have empty content and are not sent to the model: the context grows by the tool call and its result alone.)

## Usage watcher and graceful pause

The goal is to stop at about 80% of the weekly limit without losing work. Going a little over while lanes finish is fine.

**Where the readings come from:**
- **The coordinator session itself.** The plugin reads the usage windows that Claude Code reports with each response (`$.session.usage()`): the 5-hour session window and the weekly window. It writes them to `<reportsDir>/usage.json`, so they count as a probe. No extra session is needed while the coordinator is busy.
- **The watcher**, for when the coordinator is idle: `coord usage-watch --start` runs it in its own terminal.
  - It reuses a fresh reading when there is one.
  - Otherwise it opens a throwaway session (`probeCommand`, a cheap model), types `/usage`, reads the screen and closes it.
  - It probes every 60 minutes, every 20 minutes from 70% and every 10 minutes from 78% (`probeIntervals`).
  - Screen reading needs the `orca`, `herdr`, `nicotine` or `tmux` backend. With `wt` or `manual`, only the coordinator session's own readings are available.
- **At the threshold**, the watcher sends the coordinator an urgent bus message, once per crossing. Without agent-bus it appends to `<reportsDir>/alerts.jsonl` and prints. In the coordinator session the plugin adds a note and a toast.

**`/coordinator pause`:**
1. Every live lane gets an urgent PAUSE. Each lane:
   - finishes or parks its atomic step;
   - updates its lane card;
   - releases any scheduler slot;
   - runs `coord paused`;
   - ends with SAFE TO CLOSE.
2. The plugin advances the pause every minute (or run `coord pause --wait`):
   - lanes that checkpointed are closed;
   - silent lanes get one reminder after `pauseReminderMin`;
   - after `pauseGraceMin`, silent lanes get an Escape and are closed. Their card is what they last wrote.
3. When every lane is done, it writes `<reportsDir>/RESUME_LIST.md`.

**`/coordinator resume`** respawns every paused lane on the resume brief. Each successor reads its card and its waiting bus mail, and carries on.

## Without the companions
- **No agent-bus:**
  - `retire` and `answer` print what to tell the worker;
  - the rules tell workers to write `<reportsDir>/<role>_progress.md`.
- **No task-tracker:** lanes show no tasks.

## Develop

From the repository root:

```
claude plugin validate ./coordinator
claude plugin test ./coordinator
python -m unittest discover -s coordinator/scripts/tests
claude --plugin-dir ./coordinator
```

## License

MIT
