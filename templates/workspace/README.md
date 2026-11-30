# <Project> workspace (Prorab)

Everything the coordinator and the agents produce that isn't product code. The code lives in `<path to the repository>`.
There are no secrets here and there never will be: no passwords, keys or tokens — only paths to them.

| Folder | What's inside | Who writes |
|---|---|---|
| `agents/next/` | tasks not yet sent out | coordinator |
| `agents/outbox/` | agents' completion signals (`<name>.md`) | agents |
| `agents/handoff/` | STATE files for handoff between sessions | agents and coordinator |
| `agents/review/<date>-<branch>/` | second-review packs: `pack.md`, `branch.diff`, `verdict*.md` | executor, reviewers |
| `agents/inbox/`, `agents/sent/` | AUTO mode: tasks and picked-up tasks | coordinator / executor |
| `agents/locks/` | test locks (only via `tools/tests-lock.ps1`) | the wrapper |
| `agents/model-budget.md` | models, roles, budgets, round limits | coordinator, on the owner's word |
| `agents/numbers.md` | the registry of §N and BUG-NNNN numbers (`numbers-<project>.md` when the workspace serves several projects) | coordinator (the only writer) |
| `agents/internal-words.txt` | the list of internal words for checking pushes to an open repository (`tools/check-internal-words.py`, the pre-push hook); several projects in one workspace — `agents/<name>-internal-words.txt` each | coordinator |
| `agents/<project-slug>-rules.md` | an open repository: the project's rules of the process — tasks and numbers, review, hand-in, the test lock, AUTO mode, the release list, internal words, the public text rules (written by `new-project.py --public-repo`; read by every session, named in every task under "What to read" and in every text that starts a working session; never in the repository) | coordinator |
| `agents/auto-queue.md` | AUTO mode rules: which task files to run without asking | coordinator |
| `reports/` | agents' reports `YYYY-MM-DD-topic.md` | agents |
| `coord/` | exchange between coordinators of different projects and the living rules `rules.md` between releases | coordinators |
| `pult/` | the local dashboard: `start-pult.cmd`, http://localhost:8787 | coordinator (files), owner (buttons) |
| `docs/` | coordinator handoffs, roadmap, glossary, research | coordinator |
| `tools/` | test lock, lock-share check, status line, AUTO inbox waiter, the internal-words check for an open repository | — |

## How to work
- A new coordinator chat — with this folder attached to the coordinator's application. `templates/texts/coordinator-instructions.md` and its table "Coordinator's environment / Where the text goes" say where the coordinator instructions go in each environment. First read the latest handoff `docs/handoff-*.md`. The workspace may be on another machine; when the chat application cannot take a network path, it is attached as a drive with a letter. Executors work on their machines in local clones/worktrees and write full workspace paths; SSH keys stay where they are used. During a workspace move or maintenance window, write nothing into the workspace until the move is declared complete.
- The owner writes "board" or "done" to the coordinator — the coordinator reads signals and reports and gives decisions and texts as cards.
- The whole method — Prorab (`METHOD.md` in the Prorab repository, not in this folder).
