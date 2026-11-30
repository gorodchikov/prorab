# 1. Roles and models

A role is permanent. The tool behind it can change: if the plan changes or a new model comes out, the right-hand column changes and the rules stay. The project's current lineup is kept in `agents/model-budget.md`, with the date of every decision.

## Who does what
| Role | Does | Doesn't | Usually now |
|---|---|---|---|
| **Owner** | Decides: accepts tasks, plans and `NEEDS DECISION`. Starts sessions and picks the model. Allows merges to main. Owns live systems, infrastructure, backups, purchases | Doesn't talk to agents around the coordinator (if so agreed). Doesn't read reports in full — only the summary | a human |
| **Coordinator** | Reviews agent passes and checks them against the code. Writes tasks, "Coordinator, date — …" sections in STATE files, rules, the roadmap. Runs the dashboard and gives the owner ready-made texts as cards. Watches budgets and hygiene | Doesn't write code (a small product without a build is the exception: the coordinator edits its pages, docs/11). Doesn't run labs, builds, tests, VMs or hosting APIs — that's a task for the executor | a Claude chat (Opus) with the workspace attached |
| **Infrastructure coordinator** (when there are many hosts, networks and backups) | Servers, network, storage, backups, service VMs. Keeps the register of hosts, pools and VM id ranges; agrees restart windows with the other coordinators by letter; changes to the network and hosts go through it. Works like the other coordinators — through tasks for the executor: SSH and work on the hosts are the executor's, the chat has no host keys. Host tasks without code: the rollback path before the change, one change — one check, a result per step (`ok` / `differs` / `fail`), anything beyond the task — a proposal in the report, stop after DONE, temporary access removed by the list; the rules on tests, ai-review and diff size don't apply (scripts and configs committed to a repository are code: review applies to them) | Doesn't write product code. Doesn't change live hosts without the owner's word | a separate coordinator chat with its own letter on the dashboard |
| **Executor** | Pattern-based code, tests, labs, VMs, deploy gates, docs, reports. Second-review packs. Rebase and merge on the owner's word. Mechanics behind the strong model | Doesn't change the protected files (the list is in `AGENTS.md`, "Protected files" and "Protected files of the process": the instructions, the reviewer's prompt and script, the gitleaks settings). Doesn't merge without `[APPROVED]` and permission | Devin, SWE2 model (unlimited) |
| **Architect / escalation** | Designed code from step one: plan → coordinator's OK → code → tests → ai-review. Escalation when the coordinator decides on it after a REJECTED (from the second on). Design documents. Checking the executor's code against its own design | remote access, labs, merge — that's the executor's job; push — only its own branch to the local central copy (the bare repository on the owner's machine that the executor pushes to, `hub` in docs/10), never main (the executor pushes it, by the merge text) or an external hosting service (only the owner works there); the rule itself is the protection: the central copy's pre-receive hook, if one is installed (`tools/hub-hook.py`, docs/10), refuses a push to main without an option naming the pushed commit's tree (`-o merge-tree=…`) and any deletion or backward move of main — the option proves nothing about a merge text (anyone can compute a tree's sha), so the hook catches an accidental push, not a deliberate one; with the hook or without it, a push to main shows up as a moved head in the executor's next merge check | Claude Code, Opus, in its own worktree |
| **ai-review** | Reviews every diff: a separate `claude -p` with a clean context and read-only code access | Changes nothing | `tools/ai-review.py` |
| **Second review** | Branches with a high cost of error (security, money, data, irreversible operations): a model from another family, using `pack.md` | Read only | Gemini (inside Devin) |
| **Independent review** | Expensive branches — one more model that doesn't see the second reviewer's verdict | Read only | Claude Fable or another strong model |
| **Researcher** | "How it works in the world" research: survey, measurements, comparison | Doesn't change product code | a Claude Code or Devin session with a brief |

## Where work goes
```mermaid
flowchart TD
  T[New work] --> Q1{Need to invent a mechanism?<br/>security, races, rollbacks}
  Q1 -- yes --> D[Strong model from step one:<br/>plan → OK → code]
  Q1 -- no --> Q2{Pattern-based change,<br/>tests, lab, docs?}
  Q2 -- yes --> E[Executor]
  Q2 -- "no: exact edit<br/>«file, place, what to change»" --> S[Cheaper model]
  E -- "2nd+ REJECTED, the coordinator decides" --> X[Escalation:<br/>STATE → strong model]
  X -- "APPROVED" --> E2[Back to the executor:<br/>lab, second review, merge]
  D --> E2
```

- **The executor is the default.** All pattern-based code, tests, labs, reports, merges. If the executor is unlimited, everything that doesn't require thinking goes there.
- **Designed code goes to the strong model right away**, without waiting for two review rejections. Examples: a locking or single-writer mechanism, parsing untrusted data, an authorization check, rolling back changes.
- **Mechanics never go to the strong model.** Mechanics are rebases without semantic conflicts, pushes (the strong model pushes only its own branch to the local central copy), review packs, labs, reports from ready numbers, cleanup.
- **Exact edits** ("in file X replace line Y with Z", sorting review findings into a table, a README from ready data) go to a cheaper model. The model is named on the dashboard card.
- **Pre-review by a subagent** inside a strong-model session uses a cheaper model for the subagent.

## Two lanes
The executor and the strong model can work in the same repository at the same time:
- the executor in the main checkout, the strong model **in its own worktree** (`git worktree add <path>-cc <branch>`);
- nobody changes anything in someone else's checkout;
- before merge, a branch is rebased onto a fresh main;
- tools that take a repository path point to their own worktree.

## An owner who isn't a programmer
The method accounts for that:
- the coordinator explains through the owner's domain (for example, for a system administrator — networks, services, processes, permissions; for an accountant — ledgers and reconciliations);
- new terms go into a glossary (`docs/glossary.md` or your own);
- the owner doesn't read code or full reports: they need a summary, what to check by hand and decisions with a recommendation, so they can answer "accepted";
- "Needed from the owner" — in plain words: what to click, what to paste, where.
