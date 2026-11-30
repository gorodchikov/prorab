# STATE — <task> (<YYYY-MM-DD>)

The handoff file between sessions: every session on the task writes here, the coordinator appends
"Coordinator, <date time> — …" sections. A new session starts from this file and doesn't re-explore the repository.

## Where
- Branch `<name>`, HEAD `<sha>`, base `<remote>/main` `<sha>`. Working copy: `<path>`.
- Task: `<path>`. Design: `<path, section>`.
- <An open repository: the rules of the process — the path to the project's rules file; they are not in the repository's `AGENTS.md`.>

## Done
- <item — commit>

## Open findings
| # | Where (`path:line`) | What's wrong | What to do (a fix, or an answer for a note) | Source (review/lab) |
|---|---|---|---|---|

## Checks
- Tests: `<command under the lock>` — expected green ×2 (×3 before merge).
- Review: `python tools/ai-review.py --base <remote>/main` (round N of 3 for the current text; an open repository: the script is `<workspace>/tools/ai-review.py`).

## Don't touch
- <files, functions, live systems>

## Lab plan (if needed)
| # | Case | How to reproduce | Expected |
|---|---|---|---|

## Lab results (after the run)
`differs` — done as written and the product works as intended, but the result didn't match the plan. `fail` — anything that breaks the product, also when the cause is outside this branch (marked "not from this branch"). A written way that doesn't work is not `differs`: stop, NEEDS DECISION with the options found. A start condition that isn't met is no result: nothing runs, the signal is `STOPPED`.

| # | Result — exactly one word: ok / differs / fail | Expected | Got (a "fail" includes how it showed and how to reproduce it) | For "differs": why it's not a defect |
|---|---|---|---|---|

---
**Coordinator, <YYYY-MM-DD HH:MM>:** <decisions on the session's proposals; what's next; who executes the next step>.
