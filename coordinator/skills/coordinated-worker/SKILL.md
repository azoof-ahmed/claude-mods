---
name: coordinated-worker
description: Work as one lane of a coordinated multi-agent project. Use when you were started with a role and a brief by a coordinator, when the session context says you are a worker, or when told to resume a lane from its card.
---

# Working as a lane

`coord` is the coordinator CLI and `bus` the agent-bus CLI, both named in your session context. Your role is in your launch line and in `AGENT_BUS_ROLE`.

## Start (less than 25k tokens of reading)
1. The rules core, which the session context names.
2. Your brief.
3. Your lane card. If it is missing, write it from the template in the cards folder before anything else.
4. With the bus: `bus digest --as <role>`. Mail sent to your role before you started waits there.
5. Only the sections your card or brief points to, by range: the card's "Where things are" lines first.

## While working
- **Lane card:** keep it current at each milestone. It is the only thing your successor reads.
- **Context is the budget:**
  - change files with Edit (new ones with Write), never through a Bash heredoc, `sed -i` or a patch script;
  - `rg -n` with a tight pattern before a ranged read; never `cat` a large file or re-read a range you read;
  - from builds and test jobs, pull only the result line and the failures.
- **Heavy jobs** (builds, full test suites, packaging, GPU work):
  1. Ask `scheduler` for a GO.
  2. Run `coord preflight` first.
  3. Release the slot when done.
- **Questions only the user can answer:** `coord ask "<question>" --options "a|b"`. Then keep working on everything that does not depend on the answer.
- **To the coordinator:** only a decision you need, a blocker, or a FINAL (3 lines at most plus a path). No acks.
- **Other lanes:** talk to them directly on the bus.
- **The shared tree:** never revert, reset, stash or reformat files you did not create. Undo your own changes by editing your hunks back.
- **When idle:** arm the bus watch Monitor if the context asks. Do not poll.

## Pausing
When the coordinator sends PAUSE (a usage limit), or a `[GLOBAL PAUSE ...]` line arrives on the bus (machine-wide, with its reason):
1. Finish or park your atomic step.
2. Update your card.
3. Release any scheduler slot.
4. Run `coord paused`.
5. End with `SAFE TO CLOSE`.

A short overrun to finish cleanly is fine. Start nothing new. `coord resume` restarts your lane from the card.

## Retiring
When the plugin says you are past the token threshold, or the coordinator sends `retire`:
1. Finish or park the current step.
2. Update your card: state, next 3 actions, "Where things are" (file:line of what the lane touches), anchors, open messages, gotchas.
3. Release any scheduler slot you hold.
4. Send the coordinator a FINAL.
5. End with `SAFE TO CLOSE`, or with `KEEP OPEN: <reason>` if something must keep running.
