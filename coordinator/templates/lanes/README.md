# Lane cards: one file per lane, the only thing a successor reads about its lane

`{{cards}}/<role>.md` is at most 150 lines.

- **Who keeps it current:** the lane itself. Update it at every milestone, and again before retiring at about {{retire_tokens}} tokens.
- **It is a card, not a diary.** Overwrite stale lines. History lives in your progress log and on the bus.

## Template (copy these headings)

```markdown
# <role> lane card (updated <YYYY-MM-DD HH:MM> by <session>)

## State (5 lines max)
What is landed, what is staged, and what is waiting on whom. One line each.

## Next 3 actions
1. <action> -- <file or command> -- <done when>
2. ...
3. ...

## Owned
| item | state | proof / path | waiting on |
|---|---|---|---|

## Rules that matter for this lane (pointers only)
- {{rules}} section N

## Where things are (fill in before retiring; a successor reads this before it explores)
- src/module/file.ext:123 -- <the module this lane changes: what is there>
- src/policy/rules.ext:45 -- <the policy or config it depends on>
- tests/module.test.ext:10 -- <the tests that prove it; the command that runs them>

## Anchors (file:line of open work, so nobody reads whole files)
- src/module/file.ext:200 -- <half-done or next edit>

## Open messages / questions
- <id> from <role>: <one line> -- <what you owe>

## Gotchas (one line each)
```

## How a successor starts
The whole reading list is in {{briefs}}/RESUME.md. "Where things are" is the successor's map: it opens those lines
by range instead of searching the tree again. Keep it to the 5-15 places this lane actually touches, with line numbers
that are current when you retire.
