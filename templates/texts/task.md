# <Topic> — task

Coordinator, <YYYY-MM-DD HH:MM>. <What the owner has already decided — "don't revisit, just do" / "a short design, then STOP".>

**Session:** "<exact session name>" (<session code>) — same | new — <why>. <Executor and model; why this one.>
**Complexity:** <1–4> — <why: 1 exact edit, 2 pattern-based, 3 several mechanisms or integration, 4 a new mechanism / high cost of error>.
**Folder:** <full path to the working copy>. Not there — go there; impossible — STOPPED "wrong folder". If the session creates the copy itself, name the command and the existing main clone.
**Signal:** `<workspace>/agents/outbox/<signal-name>.md` (format — `templates/texts/signal.md`). **Report:** `<workspace>/reports/<date>-<topic>.md`, summary and reading order at the top. **Diff:** `<workspace>/agents/review/<date>-<branch>/branch.diff` (from round 2 on, `delta.diff` beside it).
**Start:** <now | when `<command>` gives <result> — only the fixed forms of AGENTS.md / the rules file; why>.
**Base:** `<remote>/main` (`<sha>` or newer). Branch `<feat|fix|chore>/<name>`. Your own working copy (worktree) from <remote>. <A stacked branch: fixed base <sha>; don't catch up the lower branch before its APPROVED; rebase once after it.>
**Numbers:** <§N, BUG-NNNN — reserved by the coordinator | none>.
**Forbidden:** <live systems; the owner's inventory and keys; secrets; another lane's main checkout; commits to main; …>. Always: a step of the procedure or the environment (a command, an install, access) that doesn't pass as written — stop, NEEDS DECISION with the options found; don't choose another way and don't install packages to get around it. A red test before the change, a failing build or a REJECTED round are ordinary work, not this case; a start condition that isn't met or isn't in a fixed form is STOPPED (`AGENTS.md` / the rules file, section "Tasks, numbers and reports").

## What to read — in order of precedence
1. This file.
   - <An open repository: also `<workspace>/agents/<project-slug>-rules.md` — the process rules are there, not in the repository's `AGENTS.md`; both files override the task.>
2. <Design / report: which section overrides.>
3. <The previous task and the owner's decisions.>
Line numbers are from `<sha>`; if they moved — search by function names.
<Next round of the same task: this file is a short followup — "what changed" — and names the previous task here. The previous task plus this followup rule together; this file wins only where it contradicts them.>

## What to do
1. **<Item>.** <What exactly, where (`path:line` / function), done criterion. The measurement or fact the decision rests on.>
2. ...

## What to keep in mind
- <Already issued/deployed instances, compatibility, migration.>
- <Tests: one per change; red before the change; valid data from the producing code; hostile input by hand; no stub on what is checked; behaviour, not a substring; producer against spec or golden sample; writer→readers contract; translations — catalog keys and pseudo-language.>
- <A product with a window: the default window rules (docs/07) are checked e2e from the first round; the owner names only the differences.>
- <A live system: what the check itself changes; checks in one batch over one login, passive reading first (docs/06).>
- <Merge order relative to neighbouring branches; a conflict in <file> — stop and signal.>
- <A repository without the method's `AGENTS.md`: this task is only the skeleton from the coordinator's draft, no code; the skeleton is protected files, so the task carries the owner's direct instruction. If code still goes into such a repository, repeat here: round limits, stop from the second REJECTED, reports and signals only in the workspace.>

## Review and hand-in
- Subagent pre-review → ai-review (at most 3 rounds for this text; nits after [APPROVED] go to the report; round limits of `AGENTS.md` / the rules file). Before every ai-review in an open repository — `python <workspace>/tools/check-internal-words.py --words <workspace>/agents/internal-words.txt --range <remote>/main..HEAD` after `git fetch <remote>`; a hit is fixed before the review. Without the script or list — the same manual check over the range.
- If pre-review or your own check finds behaviour the owner must decide (refusals, security, data, promises), do not run ai-review: NEEDS DECISION with options and a recommendation.
- Before ai-review read `<workspace>/agents/quota/max.json` (times in it are UTC, ISO-8601). `five_hour` or `seven_day` with `pct` ≥ 100 and `resets_at` in the future is a limit, however old `at` is: up to 60 minutes to the reset — wait and run; longer — STOPPED "Claude limit until HH:MM UTC". `resets_at` empty or already past — not a limit. In every other case, `at` older than 10 minutes and a missing file included, run as usual.
- <An import of finished code: a separate first branch; full pre-review in parts before ai-review. If not separated — full pre-review of the whole branch before the first round.>
- <A protective mechanism (emergency mode, rollback, root, data deletion): before the first ai-review the report has the table "event → expected by documents → code path:line → test → checked on what (emulator / real system)"; external-system behaviour checked only on an emulator is checked on the real system.>
- <Rounds without ai-review: every change to checks has a mutant in the exact excluded/narrowed window, and the check still catches it; a test rewritten for a new implementation is a change of checks too (the mutant is the old implementation or a removed key part of the new one); the signal gives event counts by class and names each changed check as `<check>: mutant → outcome`.>
- <High cost of error:> after [APPROVED] — a second-review pack `<workspace>/agents/review/<date>-<branch>/`; hand-in — READY-FOR-CHECK, `NEXT: second review, pack <path>`, not DONE. Root/protective mechanisms — two independent reviewers from different families; changes after second review — delta review before the lab.
- <Lab: what to check, on which machines; STATE — `<workspace>/agents/handoff/STATE-<date>-<topic>.md`.>
- <Temporary access (accounts, tokens, keys): the list of what is given — account names, token ids, key fingerprints — is recorded in STATE when it is given; cleanup removes exactly that list, nothing by pattern (access found outside the list is not removed: it is listed in the report, NEEDS DECISION), on every machine the session touched — accounts, tokens, keys in `authorized_keys` (root's too), passwords in files, rules opened for the task; the check — a fresh login attempt is refused; the report has a table "machine → what was removed → login check"; the signal says "temporary access: removed | still given | none".>
- Work in the named folder; paths in report, STATE and signal — full. Before the signal mask public IPs in the pass files.
- Large files (over ~3000 lines or ~100 KB) — only search and line ranges. Long runs — in the background, output to a file; wait in the same turn, checking the file every 5–10 minutes, and finish with a signal.
- If there are commits, first check the hooks (`pre-commit` in the clone, for a worktree in the main clone; `pre-push` in an open repository) — missing means STOPPED before any commit. The hub is the local central copy defined in `AGENTS.md`, section "A signal at the end of any task" (an open repository: the project's rules file). Push the branch to the hub without `--force` before the signal at any status — except after an internal-words hit: then the push waits for the rewrite or the coordinator's decision. A rewritten branch goes under a new `<branch>-rN` name. Copy `git ls-remote <hub> <branch>` into HUB. Don't merge to main — only on the owner's word.
- End of hand-in: the required test output is in the report; a check is green only with EXIT 0 in its run log; the signal is complete (DIFF, HUB, TESTS with the EXIT code of each run, REVIEW with the head sha, SESSION). Any end of the pass is a signal; never stop silently.
