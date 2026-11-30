# 4. Formats

All samples are in `templates/texts/`. This page says what goes where and why.

## Names and time
- Dates in file names: `YYYY-MM-DD-topic.md` (reports), `YYYYMMDD-HHMM` (coordinator messages), `YYYYMMDD-HHMMSS` (dashboard writes). Time in names is **UTC**; in text — local time, marked as such.
- File names sort by time: the dashboard applies them in name order.
- Change numbers `§N` and bug numbers `BUG-NNNN` are issued by the coordinator from the project's registry `agents/numbers.md` (`agents/numbers-<project>.md` when one workspace serves several projects): the coordinator reserves them in that registry the moment the task is issued and writes them into its header (the coordinator is the registry's only writer; the executor takes only the numbers in the header, and asks if it needs one that isn't there). A number is checked before it's issued.

## Task — `agents/next/<executor>-<topic>.md`
Header: **Session** (exact name, executor, model, why this one) · **Signal** · **Report** · **Start** (now or when a check command gives the named result — the task names it) · **Base** (`<remote>/main` + sha) · **Branch** · **Numbers** (reserved in the project's registry — "none" if none are needed) · **Forbidden**.
Sections: "What to read — in order of precedence", "What to do" (items with `path:line` and a criterion), "What to keep in mind" (compatibility, tests, merge order), "Review and hand-in".
The owner's decisions — "don't revisit, just do".

## Signal — `agents/outbox/<name>.md`
```
TASK: …
STATUS: DONE | STOPPED | NEEDS DECISION | FAILED | READY-FOR-CHECK
NEXT: … | —
REPORT: reports/…
BRANCH / COMMIT: …
DIFF: … | none (no code)
REVIEW: APPROVED | REJECTED | none — …
AFTER [APPROVED]: no commits | … | —
FOR THE COORDINATOR: …
NEEDED FROM THE OWNER: … | nothing
```
| Status | Means |
|---|---|
| DONE | done as tasked; nothing is left for the executor before the merge except the owner's word |
| STOPPED | stopped by a rule (a REJECTED from the branch's second on, a limit, a start condition not met) — continue per the coordinator's text |
| NEEDS DECISION | the owner has to choose: options with a recommendation |
| FAILED | didn't work out, the reason is in the report |
| READY-FOR-CHECK | the executor's part is done, but a gate is ahead of the branch: a check against the design before ai-review, a second review or a lab — the NEXT line names it |

DIFF is required in every signal about code: the branch diff against its base (`<base>...<head>`) in the workspace, over ~300 KB — in parts or a bundle of the branch (`git bundle create <file> <base>..<branch>`, the branch by name — with a bare sha git refuses it as an empty bundle); without it the coordinator doesn't accept the pass and asks for it. REVIEW is one line and starts with the final verdict word (APPROVED, REJECTED or none), so the verdict is read from the first word; M in "round N of M" is the branch's round limit, a run where any part gave blockers is REJECTED, and otherwise a run without a full verdict (APPROVED-PARTIAL, ERROR, `verdict not recognized`) is written as none with the reason; for `verdict not recognized` the status is NEEDS DECISION (the journal may show such a run as REJECTED or ERROR — the signal's word comes from the parts in `review.log`, not from the journal). AFTER [APPROVED] — commits made after the approval and the round that covers them. After the signal the work stops; if it went on, the signal and STATE are rewritten (the time and what was added), and the session's last reply says so: the dashboard doesn't reread a signal it has already taken.

A signal is written at the end of **any** task, including one the owner started by hand: first `.tmp`, then rename. The dashboard links a signal to a session by the name prefix (the `signal` field).

## STATE — `agents/handoff/STATE-<date>-<task>.md`
The handoff file between sessions of one task: where (branch, HEAD, base, working copy), what's done, open findings as a table, check commands, what not to touch, the lab plan. The coordinator appends "**Coordinator, <date time>:** …" sections at the bottom. A session on an expensive model starts from STATE and doesn't re-explore the repository.

## Report — `reports/<date>-<topic>.md`
The first 5–7 lines are the summary the owner reads in full: what's done, what isn't, risks, "needed from the owner". Below — details, the review table, documents, a "Model: …" line. Real addresses and keys — masked. A refinement round also carries a table "remark → what was done → which test" and screenshots of the touched states (see "Refinement list").

## Refinement list — `agents/next/<executor>-<topic>-fixes-N.md`
A round of the owner's remarks on a build or screens. One round — one file; the session's text points to it ("read the list in full") and doesn't retell it. The coordinator adds each remark to the file right away and answers the owner in a line or two.
- **Rules** — the owner's standing interface rules, a separate section at the top; they stay in force in later rounds.
- **The owner's decisions** — marked "more important than the layout and earlier rounds".
- **The table** — `№ · screen · what's wrong · how it should be`; numbering by source (owner / coordinator / external review / decisions).
- **Gaps in the previous round's checks** — what the probes missed.

A remark is closed only when the owner confirms it in the next build (the report carries the table "remark → what was done → test").

## Second-review pack — `agents/review/<date>-<branch>/`
- `branch.diff` — `git diff <base>...<branch>`;
- `pack.md` — a header with the reviewer's rules **verbatim** from `agents/model-budget.md` (section "Rules for a session on a paid model"), the branch goal in 3–5 lines, touched functions `path:line — what it does`, what to check first (3–7 items), what ai-review already found, the review base (the commit and, in a closed repository, the local tag `review/<branch>-rN`), "by design" (the owner's decisions with a date);
- `verdict.md` (second reviewer) / `verdict-<model>.md` (independent) — at most one page, the first line `APPROVED` or `REJECTED`.

A pack larger than ~300 KB is split by topic. A repeat pass — only on the delta with a narrow focus. The delta is `git diff` from the tag `review/<branch>-rN` to HEAD (after a rebase — the rebase's `git range-diff` instead; the tag is never passed to ai-review as `--base`): before squashing or rebasing a branch that has a verdict, the executor puts the tag on the commit the reviewer saw; the tag is lightweight and lives only in the local clone — never push it (`git push --tags` would publish it, and its name gives the workflow away); in an open repository write the commit's sha into `pack.md` instead of a tag; local tags are deleted after the merge.

## Message to a coordinator — `coord/to-<sibling-project>/<YYYYMMDD-HHMM UTC>-<from>-<topic>.md`
First line: "To: … From: …, date time". Then: what happened, what it means for the recipient, what's needed and by when (or "FYI, no reply needed"). A reply — a new file in the sender's folder. Alongside the file the sender puts a card on the dashboard for the recipient's chat, with a ready text: "Check: you lead project X; if not, do nothing and answer 'not my session'. Read the new message `coord/to-X/<file>` …". The owner copies it into that chat; without a card the message waits until the owner remembers it.

## Feedback for Prorab — `coord/to-<keeper>/`, from `templates/texts/method-feedback.md`
A coordinator's feedback about the method itself, sent to its keeper (docs/03, "Improving the method from project feedback"). One thought — one file, named like a coordinator message. Fields: Topic, Type (a rule failed · a gap · superfluous · unclear wording · works well · question), Importance, Where in the method, Method version, What you were doing, What happened (the fact, not the conclusion), What you propose, How to tell it's fixed. The answer comes back as a file into the sender's `coord/to-<project>/`.

## Independent UI review — `templates/texts/ui-review.md`
Ready texts for a windowed product's independent UI review (docs/07, "A product with a window"): **A** — the text for the reviewer's session; **B** — the task file `agents/next/<reviewer>-<product>-ui-review.md` (the review is read-only: the report and the standard signal are all it writes — `FINDINGS:` rides along as an extra line of the signal); **C** — the list of states for screenshots, which goes into the executor's task before the review.

## Dashboard write — `pult/inbox/<YYYYMMDD-HHMMSS UTC>-<project>-<what>.json`
```json
{"ops": [
  {"op": "update", "path": "asks/aa036", "data": {"done": true}},
  {"op": "merge",  "path": "agents/ag05", "data": {"state": "waiting", "task": "…", "signal": "feature-x-2"}},
  {"op": "set",    "path": "asks/aa038", "data": {"order": 0.2575, "done": false, "title": "…", "when": "…", "where": "…", "why": "…",
                    "pastes": [{"agent": "ag10", "label": "…", "task": "…", "signal": "…", "text": "Session name: …"}]}},
  {"op": "add",    "collection": "log", "data": {"ts": "2026-01-15T12:15:00Z", "text": "…", "tone": "ok"}}
]}
```
- `set` — the whole document; `merge` — fields on top (creates if needed); `update` — fields on top of an existing one; `delete`; `add` — a new document, the server issues the id.
- `{"__delete__": true}` removes a field. `ifVersion` is compared with the document's `_v`. A batch applies entirely or not at all.
- Cards are sorted by `order` ascending (a smaller number is higher in the list). A new card without `order=` goes to the end with `max + 1`; to put one between two neighbours, give it a number between theirs.
- In a paste, `signal` moves into the session on "Sent"; the session moves to "done" (`review`) by itself when such a signal appears. A text without a `signal` clears the session's expected signal — also when it is sent to a session that is already working (a follow-up): repeat `signal=` in every such text.
- A card whose `when` starts with "now" (or «сейчас») shows its texts open; the others fold them under "Texts to paste".

## AUTO mode (optional) — `agents/inbox/AUTO-<date>-<NN>-<topic>.md`
Tasks without the owner: the coordinator drops a file, the executor waits for it with `tools/wait-inbox.ps1` (TASK / STOP / EMPTY, up to 20 minutes), moves it to `agents/sent/`, does it, writes a signal and waits again. At most 3 tasks per session. Without the owner's OK only these are allowed: continuing a task that stopped on its own (same task, same basis, with the original task's signal: STOPPED for a limit or a pause, or STOPPED after a REJECTED (from the branch's second on) once the coordinator's decision on the next round is in a coordinator's section of STATE, or READY-FOR-CHECK for a second review once `verdict.md` is written, or the coordinator's decision on the second review's result is written in a coordinator's section of STATE; not one the owner stopped or that ended in NEEDS DECISION), fixes for review blockers in the same branch (blockers from `review.log`, `verdict.md` or a coordinator's section of STATE — not ones the executor wrote down itself; its own lab `fail` is no basis either; from the branch's second REJECTED on — only with the coordinator's decision on the next round in a coordinator's section of STATE) and answers to the notes, re-running a failed test after a fix, research (reading files, logs and public documentation — not the secret files — and a report only: no commits, installs, running of project code or services tied to the project; no secret values in the report), clarifying a report (an answer only, no code changes). Everything else — items of `agents/auto-queue.md` that have the owner's OK date. AUTO prohibitions — `docs/06-safety.md`.

## Commits
`feat §N: …`, `fix §N: … (BUG-NNNN)`, `docs: …`, `test: …`, `chore: …`. Removal — a separate commit referencing the archive tag. For a sibling project — the mark "port to <sibling-project>". The last step of a task: `docs/backlog.md` is in `git diff --name-only`.

## Bug card — `docs/bugs/BUG-NNNN-<slug>.md`
Created when found, not after the fix: status, severity, component, who found it and when, symptom, how to reproduce, cause (`path:line`), fix, regression test. For lost access to a live system — a timeline.
