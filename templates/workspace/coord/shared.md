# Shared for all coordinators

Kept by the <main project> coordinator. Corrections — as a file in `to-<main>/`. Updated: <date time>.

## Budgets
- **<Subscription>** — a shared weekly limit, reset <day time>. The strong model — only where thinking is needed.
- **ai-review** — <via subscription / API credits>; after [APPROVED] nits go to the report (the coordinator carries them into the backlog); at most 3 rounds per coordinator text.
- **Second review (<model>)** — quota <day/week>, reset <when>.
- **Critical review (<model from another family>)** — only for branches with the highest cost of error; from the shared limit.
- **Executor** — <unlimited until …>, but at most <N> concurrent sessions across all projects: before a new session check `status/*.md` and ask the owner.

## Shared resources
- The test lock `tools/tests-lock.ps1` — one for everyone; take it only for a run, ≤ ~20 min.
- The dashboard — shared; project letters in record ids (`<project letter><type letter><number>`, e.g. `aa001`, `ag01`).

## The owner's rules — for all projects
- <Links to files; visual status; "Needed from the owner" in plain words; the model on the card.>
- Every text for a session starts with "Session name: <name>"; for a running one — a self-check marker. One text per session at a time.
- No periodic polling: the owner writes "board" or "done" himself.
