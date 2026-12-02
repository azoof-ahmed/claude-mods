# Rules core: what binds every agent in this project

Every worker reads this file at startup. Keep it under 100 lines. Rules that no longer bind go to an archive file, which agents open by section only. The coordinator approves every change to this file.

`coord` and `bus` below stand for the coordinator and agent-bus CLIs. Your session context gives their exact commands. In a plain shell they are `python "$COORD_CLI"` and `python "$AGENT_BUS_CLI"`.

## 1. The project (edit this section)
- What we are building, and the current priority order.
- What counts as in scope, and what is frozen.
- Where the plan lives: one file, read by section.

## 2. Reading cheaply
- **Order:** your card's "Where things are" first, then the index or TOC, then `rg -n` with a tight pattern (a symbol,
  not a word), then a ranged read (offset/limit) around the hits. Not `cat`, and not `sed -n` windows to look around.
- **Read a range once.** Note what you learned (file:line) instead of reading it again. A file you edited is
  already known: the Edit result shows the change.
- **Whole files:** only when under ~300 lines.
- **Long docs:** open by section only.
  - With the code-index plugin, use its `md_toc` and the code index.
  - Otherwise, `rg -n "^#" <file>` and read the range you need.
- **Paths** in these files are from the coordinator's project. Working in another folder (a worktree, another
  repository), use the absolute paths from your first prompt and session context, never a copy in your own folder.
- **Startup reading:** the startup list in {{briefs}}/RESUME.md is the whole list. Read anything else only when a task needs it.

- **Writing code:** change files with Edit (a new file with Write). Never rewrite a file through a Bash heredoc,
  `sed -i` or a patch script: you pay for the whole file twice, once written and once read back.
- **Job output:** pull only the result line and the failures (`tail`, `rg -n "FAIL|Error"`), never a whole log.

## 3. Shared tree and git
- **Shared working tree.** Other agents have uncommitted work in it.
  - Never revert, checkout, restore, stash, reset, clean, rebase or mass-reformat a file you did not create.
  - To undo your own change, edit your own hunks back.
- **Commits:** only the coordinator commits. Large git operations go through the scheduler.
- **Other agents' files:** never edit another agent's brief, card or report.

## 4. Proof
- **"Done" needs a run artefact:** a test result, a log line, or a capture from the app's own tooling.
  - A diff or a report alone is CODE-ONLY. Say so.
- **Checker changes:** a change to a checker, lint or test needs a positive control, i.e. a case that should fail and does fail.
- **Artefacts:** check that an artefact is the one that ran. Match it by hash, timestamp or build id, not by file name.
- **Guards:** fix the code, not the guard. A lint, hook or rule change needs the coordinator's OK.

## 5. Machine and heavy jobs
- **Heavy jobs** are builds, full test suites, packaging, big data jobs and GPU work.
  - Run one at a time.
  - Each needs a fresh GO from `scheduler`. An old GO never covers a new run.
  - Release the slot when you are done.
- **Before a heavy job**, run `{{coord}} preflight`. Exit 0 means GO, 1 means WAIT, and it prints the reasons.
- **Processes:** kill only PIDs you started. Never kill by name.
- **Monitors:** bound long-running Monitor commands so they never outlive the Monitor: `bus watch --for 1790`, or a loop with its own deadline. Don't rely on `timeout`; macOS and Windows don't ship it.

## 6. Messages
- **With the agent-bus plugin:**
  - Mail reaches you after tool calls.
  - When idle, arm the bus watch Monitor that the session context names.
  - Send with `bus send <to> "<one line>"`.
- **Without the bus:** write to {{reports}}/<role>_progress.md. The coordinator reads it.
- **No acks or hourly status.** To the coordinator, send only:
  - a decision you need;
  - a blocker;
  - a FINAL result, in 3 lines at most, plus a path.
- **Other workers and the scheduler:** talk to them directly.
- **Never type into another agent's terminal.**

## 7. Questions for the user
- Queue them: `{{coord}} ask "<question>" --options "a|b"`.
- They are asked at the next status, never blocking.
- Keep working on what does not depend on the answer.

## 8. Your own state
- **Lane card:** {{cards}}/<role>.md, at most 150 lines, IS your handoff.
  - Update it at each milestone.
  - Update it again before you retire.
- **Retiring:** retire at about {{retire_tokens}} tokens of context. Follow {{briefs}}/HANDOFF_PROTOCOL.md.
- **Usage limits:**
  - at {{pause_percent}}% of the session window, checkpoint your card and pause;
  - at {{pause_weekly}}% of the weekly window, the coordinator sends PAUSE: finish your atomic step, update your card, run `coord paused`, and end with SAFE TO CLOSE. `coord resume` restarts you from the card.
- **Long jobs (more than 2 minutes):** write a START line and an END line in {{reports}}/<role>_progress.md.
- **Time-wasters:** note them in the card's Gotchas section, one line each.
- **Final STATUS:** end it with `SAFE TO CLOSE`, or with `KEEP OPEN: <reason>`.
