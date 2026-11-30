# Prorab on one page

**Who it's for:** the owner builds a product with AI agents and doesn't write code (may not be a programmer at all). The owner decides and approves. The coordinator (a Claude chat) plans, writes tasks and checks the results. The executor writes the code. Independent reviewers catch mistakes. It works for any software product: web, mobile and desktop apps, server systems, tools, games, data processing.

## Ten principles
1. **Roles don't mix.** The owner decides. The coordinator doesn't write code or run labs. The executor doesn't change the rules. Reviewers only read. A project led by another coordinator is read-only for you: ask by message, don't edit.
2. **Everything is a file.** Task, completion signal, STATE for handoff, report, review pack, verdict, message between coordinators. Nothing lives only in a chat's memory: a new chat or a new session continues from the files.
3. **Every diff gets an independent review.** The reviewer is a separate reviewer session with a clean context ("independent" here means a clean context, not a different model family — that is what the second review is for). Nothing reaches main without `[APPROVED]`, ever. There is no "merge as is" option.
4. **Anything risky is reviewed by two models from different families.** Security, money, data, irreversible operations. A model from another family finds different things. Expensive branches get one more independent reviewer.
5. **Check the code, not the report.** Descriptions in commits and reports are not evidence. A weakened test without a justification inside the diff is a blocker.
6. **Tests are code too.** A test for every change, a regression test for every bug fix. Intermediate runs ×2, the last commit before merge ×3. Shared suites run under a lock.
7. **One task — one branch.** Rebase onto a fresh main before review and before merge. Code removal is a separate commit with an archive tag. Rollback code stays while old installations are alive.
8. **The owner's decisions carry a date; agents don't revisit them.** Deviated from the task — stop and `NEEDS DECISION`. Only the owner grants exceptions.
9. **Budget is rules.** A cap on review rounds, nits after `[APPROVED]` go to the report (the coordinator carries them into the backlog), mechanics go to the free model, the strong model only where thinking is needed. Spending snapshots are recorded with a date. Never buy extra limits.
10. **Save the owner's attention.** A visual status instead of a wall of text, links to files, "Needed from the owner" in plain words. One text per session at a time. No periodic polling. The owner decides what to work on and at what pace.

## The loop at a glance
```mermaid
flowchart LR
  O([Owner]) -- "decisions, «board» / «done»" --> C[Coordinator]
  C -- "task (file) + text as a card" --> O
  O -- "pastes the text" --> E[Executor<br/>code, tests, labs]
  O -- "pastes the text" --> D[Strong model<br/>design, escalation]
  E --> R1{{ai-review<br/>every diff}}
  D --> R1
  R1 -- REJECTED --> E
  R1 -- APPROVED --> R2{{Second review<br/>if the risk is high}}
  R2 -- blockers --> E
  R2 -- no blockers --> L[Lab] --> M[(main)]
  E -- "report + signal" --> C
  D -- "result in STATE + signal" --> C
```

## Details
| Topic | Document |
|---|---|
| Roles, models, who does what | [docs/01-roles-and-models.md](docs/01-roles-and-models.md) |
| Branch path to main, review, escalation | [docs/02-branch-lifecycle.md](docs/02-branch-lifecycle.md) |
| Coordinator's work, dashboard, session texts | [docs/03-coordination.md](docs/03-coordination.md) |
| All file formats | [docs/04-formats.md](docs/04-formats.md) |
| Budgets and limits | [docs/05-budgets.md](docs/05-budgets.md) |
| Hygiene and prohibitions | [docs/06-safety.md](docs/06-safety.md) |
| Tests, the lock, labs | [docs/07-tests-and-labs.md](docs/07-tests-and-labs.md) |
| Working with the owner | [docs/08-working-with-owner.md](docs/08-working-with-owner.md) |
| Bootstrapping a new project | [docs/09-bootstrap.md](docs/09-bootstrap.md) |
| Reference setup: models, lab host, two VMs | [docs/10-reference-setup.md](docs/10-reference-setup.md) |
| A small product without a build (static site): a lighter mode | [docs/11-small-products.md](docs/11-small-products.md) |
| Why the rules are what they are | [docs/lessons.md](docs/lessons.md) |
| Glossary | [docs/glossary.md](docs/glossary.md) |
| Diagrams | [diagrams/prorab.html](diagrams/prorab.html) |
