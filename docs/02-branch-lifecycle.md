# 2. The branch path to main

Every branch follows the same path, no matter who writes it. The one exception is a small static product without a build: a lighter mode, [docs/11](11-small-products.md).

```mermaid
flowchart TD
  A[1. Task or design<br/>owner's decisions with a date] --> B[2. Branch from a fresh main<br/>own working copy]
  B --> C[3. Code + tests + docs<br/>suites ×2 green]
  C --> P[4. Subagent pre-review<br/>free, not a round]
  P --> R{5. ai-review}
  R -- "REJECTED 1×" --> F[fix ALL blockers at once, answer every note] --> P
  R -- "REJECTED 2× for the executor" --> X[Escalation: STATE → strong model] --> P
  R -- APPROVED --> G{6. High cost of error?}
  G -- no --> L
  G -- yes --> V[Second-review pack<br/>pack.md + branch.diff] --> W{Verdict}
  W -- blockers --> F
  W -- "no blockers" --> L[7. Lab on the final code]
  L -- fail --> F
  L -- ok --> RB[8. Rebase onto a fresh main<br/>suites ×3]
  RB --> M[(9. Merge on the owner's word)]
  M --> S[10. Report + signal → coordinator]
```

## Steps
1. **Task.** A file in `agents/next/` (sample — `templates/texts/task.md`): session, base, branch, what's forbidden, what to read in what order, what to do, what to keep in mind, how to hand in. If a mechanism has to be invented — first **stage 1: a short design, then STOP**. The coordinator accepts the design ("the decisions section overrides sections 1–8"), and only then comes the code.
2. **Branch** from a fresh main, own working copy (worktree). One task — one branch.
3. **Code, tests, docs.** A test for every change. A `§N` entry in `docs/backlog.md`, a bug card for a bug, a spec update when functionality changes. Commits by topic.
4. **Subagent pre-review.** The diff goes to a file in a temp folder. The subagent only reads and answers as "blocker / note, `path:line`, failure scenario". Findings are fixed or rejected with a reason.
5. **ai-review** (`tools/ai-review.py --base <remote>/main`). Run it on a finished diff, not on WIP. Before the next round, fix all blockers of the previous one; each note is either fixed within the task or answered in the report (a proposal for the coordinator, or why not) — nothing beyond the task is added to satisfy a note.
6. **Second review** — if the cost of error is high: security, money, personal data, irreversible operations, deployment (full list — `agents/model-budget.md`, section 2). Pack: `agents/review/<date>-<branch>/pack.md` + `branch.diff`. The owner starts a reviewer from another model family. Verdict — `verdict.md`. Blockers → fix → ai-review (that's a round) → continue.
7. **Lab** — after all reviews, so the final code is what gets tested. If a review found blockers after the lab, the lab would have to be repeated. The lab plan lives in STATE.
8. **Rebase** onto a fresh main. A conflict that can't be resolved mechanically — stop and signal. Check what the rebase changed (`git range-diff`): an empty difference — go on; otherwise another ai-review round on the whole branch — `--base <remote>/main`, since a delta from the approved commit would carry main's new commits — and the lab, if code changed: what gets merged must be what was approved and tested. Suites ×3 on the last commit.
9. **Merge** — only on the owner's word, usually `--no-ff` so the branch stays visible in history. The executor does it. The merge text is the coordinator's — the text of the owner's card (or a file the card names): it names by sha the expected heads of both branches ("`<remote>/main` = `<sha>`, the branch head = `<sha>`") as they stand after step 8, and the heads of the approval chain, and the owner's merge word refers to these shas. The executor only checks them and runs the merge check of `templates/repo/AGENTS.md` (section "Review", item "Merge"), item by item in its order — the check is written there only. Anything it doesn't pass — stop, `NEEDS DECISION`. Where the central copy carries the hook of Prorab's `tools/hub-hook.py` (docs/10; the merge text says so), main is pushed with `-o merge-tree=<the full sha of the named branch head's tree>` — `git rev-parse <that head>^{tree}`: after the rebase of step 8 the merge, `--no-ff` or a squash, has that tree; without the hook — no option: a central copy that does not take push options refuses a push with `-o`.
10. **Report and signal.** The coordinator checks, updates the dashboard and the roadmap.

## ai-review round limits
| What | Limit | Then |
|---|---|---|
| One coordinator text | 3 rounds | stop, `NEEDS DECISION` with the round count and cost |
| A branch with code, total | 8 rounds | from the 2nd REJECTED on — stop after each, the coordinator decides on escalation; the 8th REJECTED — stop |
| A docs-only branch | 3 rounds | the third ends `[APPROVED]` with only wording notes — merge, notes to the report; `[REJECTED]` or factual errors — stop |

- Counted per branch over its whole life. A pause or a new branch for the same task doesn't reset the count.
- After `[APPROVED]`, non-blocking notes go to the report only and are not committed: the coordinator carries them into `docs/backlog.md` with the next task. A commit after the approval is made only for a blocker (whatever found it: the second review, the lab, the suites of step 8, the coordinator, the owner or a delta round), and each such commit is covered by a round on the delta from the approved commit (`--base <its full sha>`, not a tag) while that commit is an ancestor of HEAD — after a squash or a rebase, by a round on the whole branch (`--base <remote>/main`); step 8's rebase itself is covered as that step says. A squash that keeps the tree or a rebase with an empty `range-diff` needs no round — one of them, not both one after the other (`templates/repo/AGENTS.md`, section "Review").
- Nothing reaches main without `[APPROVED]` (the mode of docs/11 excepted: there the gate is the owner's deploy). When the limit runs out, the options are: an extra round with the owner's permission, escalation, or parking the branch. "Merge as is" is not an option. The verdict is the first run's: re-running ai-review on the same diff (the same sha256 that `review.log` records) for another verdict is not allowed, after [REJECTED] just as after [APPROVED]. On the same diff only a run that ended in ERROR with no part of it in `review.log` marked REJECTED or `verdict not recognized` may be repeated. A run with blockers in any part is answered as usual — fix them, then the next round on the new diff, even when another part has `verdict not recognized`: a run with blockers is never repeated on the same diff, whoever decides; a run with `verdict not recognized` in a part and no blockers — NEEDS DECISION with that `review.log`, and it is repeated on the same diff only by the coordinator's decision. After every run with an ERROR part, and before any repeat, the run's result line from `review.log` (`RESULT: [ERROR] — part …`) goes into the report: the journal writes a run with an ERROR part as ERROR even when an earlier part gave blockers, and `review.log` keeps only the last run; `--journal` keeps every run for the coordinator. Anything beyond the task is a proposal in the report, not a fix; the size of the work is counted from the commit the task started from (the base, the import commit, the start of a refinement round), and growth past twice the first hand-in is a stop (the exact rule — the Review section of `templates/repo/AGENTS.md`).
- The verdict comes from the executor's own run, so the coordinator checks it: `review.log` holds the HEAD, base, scope, time and sha256 of the reviewed diff (`--journal` keeps a history), and a `--path` run is marked `PARTIAL`. The coordinator compares the sha256 with the diff that is being merged.

## Escalation
From the executor's second REJECTED on → no next attempt on its own:
1. Commit WIP to the branch, write STATE: branch and commit, what's done, open blockers and notes with `path:line` and what to do (a fix, or an answer for a note), check commands, what not to touch.
2. Signal `STOPPED` with the line "REJECTED <N>, STATE: <path>". The coordinator decides: escalation — when the last two rounds failed on the same blocker or mechanism, or a blocker needs a new mechanism (security, races, rollbacks); different small blockers — the next round for the executor, with the decision in a coordinator's section of STATE.
3. On escalation the owner opens a strong-model session in its worktree with the escalation text (`templates/texts/session-texts.md`). The session only fixes the blockers (each note is fixed within the task or answered), runs tests and ai-review rounds. The result goes at the end of STATE.
4. Lab, second review, merge — back to the executor.

## When something goes wrong
- **ai-review can't run** (no credits, quota out, the CLI is missing): the branch waits and the signal is `NEEDS DECISION`. The options are the other backend (`--backend sub` or `api`), waiting for a reset, or the owner running it. A Claude quota already at 100% before the run follows the task's quota rule instead: wait up to 60 minutes for the reset, or `STOPPED` "Claude limit until HH:MM UTC". Merging unreviewed is not an option.
- **A second reviewer's blocker the executor thinks is wrong:** there is no arbiter among models. The coordinator writes the disagreement in 3–5 lines, the owner decides, the decision goes into STATE with a date and becomes a "by design" item of the next pack.
- **After a second-review blocker is fixed:** the fix goes through ai-review again; if it touched the risky part, a second-review pass on the delta only — then the lab.
- **The escalation session breaks off:** STATE is the source — a new session starts from it. Commits already on the branch stay.
- **The coordinator chat is full or lost:** a new chat starts from the coordinator handoff (`templates/texts/handoff-coordinator.md`) and the files.

## Checking code against the design
When the executor writes code from someone else's design, the author of the design (the session that wrote it) checks the code afterwards. This happens before ai-review, so a round isn't wasted on deviations from the design. The executor hands in with `READY-FOR-CHECK`; the check produces a table "design item → done / done differently / missing".

## Removing code and forks
- Removal — **a separate commit** that references a shared archive tag (for example `archive/pre-cuts-<yyyy-mm>`), set by the first branch with removals. No separate archive branches. Tests for the removed code go into the same commit.
- **Don't remove rollback code for old changes** while installations of old versions are alive. Remove only the code that makes new changes.
- Dangerous auto-answers (a function that answers "Yes" by itself to an irreversible confirmation such as "delete the data?") get removed. Instead of "continue at your own risk" — a full refusal with a clear message.
- A sibling project on shared code (a fork, a shared library): commits it needs are marked in the message "port to <sibling-project>". The sibling's coordinator is told about it in `coord/to-<sibling-project>/`.

## Merge order for several branches
- The coordinator sets the order in the roadmap: which branch goes first and after which. A branch that heavily changes a shared file goes earlier; code that depends on it starts after its merge.
- Each next branch is rebased onto a main that already has the previous ones before review and before merge.
- A design (document) can be written in parallel with someone else's code; code from that design — only after the branches it depends on.
