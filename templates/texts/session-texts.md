# Texts for sessions — samples

The owner pastes a text into an agent session; the coordinator puts it into a dashboard card (the `pastes` field).
Rules: every text starts with "Session name: <name> (<session code>)"; the code is the dashboard session id and never changes when the model or title changes. One text per session at a time; the task is a file, the text holds its path and the gist. Names of dashboard files and letters use UTC. A session is identified by the Check line and its signal, not by the chat title: a running session's Check mentions what is visible only in that chat; a new session gets the "new task" wording. The next round of the same task stays in the same session when the previous pass did not stop on a limit and its signal says `SESSION: can continue`; otherwise it is a new session — the task says `Session: same | new — why`, and without a SESSION line the default is new. A followup (`followup`) is a new round with its own report and `signal=`; the previous task and it apply together, and it wins only where it contradicts them. An amend (`amend`) only clarifies a running task, keeps the same signal and has no new `signal=`; an amend to a finished or archived session never produces a signal — restore it and send a normal text with the same `signal=`. An open repository: every text that starts a working session — a new session, the merge text, escalation, an AUTO wait — also names the project's rules file, `agents/<project-slug>-rules.md`: the rules of the process (review, merge, round limits, AUTO) are not in the repository's `AGENTS.md`, and a session that is not told about the file will not find them. A reviewer's session reads only its pack and needs no such line.

Standard tail for an executor's text (adapt the paths; keep the meaning verbatim):
```
Start at once, don't wait for confirmation. If the owner's answer is needed — a signal with STATUS: NEEDS DECISION.
Folder: <full path>. Not there — go there; impossible — STOPPED "wrong folder".
Any end of the pass — a signal. Done — DONE or READY-FOR-CHECK. Blocked (red tests, a limit, an answer needed) — STOPPED or NEEDS DECISION with the reason. Don't stop silently.
Before ai-review read <workspace>/agents/quota/max.json (times in it are UTC). five_hour or seven_day: pct ≥ 100 and resets_at in the future — a limit, however old at is: up to 60 min to the reset — wait and run; longer — STOPPED "Claude limit until HH:MM UTC". resets_at empty or past — not a limit. Otherwise — at older than 10 min or no file included — run as usual.
Before the first commit check the hooks: pre-commit in the clone (for a worktree, in the main clone); in an open repository pre-push as well. Missing — STOPPED before any commit.
In the signal: APPROVED only if ai-review ran on this exact head, with its sha — except after one identity-preserving rebase or squash: then APPROVED keeps the sha ai-review saw and AFTER [APPROVED] names the step; otherwise "none — why". A check is green only when its run log has EXIT 0. TESTS — one line per run: command, EXIT code from the run log, checks/failed/skipped or event counts by class; each changed check as `<check>: mutant → outcome`. DIFF as text — the diff file named in the task: first `git log --format='%h %s' <base>..<head>`, then `git diff <base>...<head>`. The hub is the local central copy defined in `AGENTS.md`, section "A signal at the end of any task" (an open repository: the project's rules file). If there are commits — push the branch to the hub without `--force` at any status, except after an internal-words hit: then the push waits for the rewrite or the coordinator's decision; a rewritten branch is pushed under a new `<branch>-rN` name, never with `--force`; HUB is the exact output of `git ls-remote <hub> <branch>`. Before the signal check the pass files for public IPs and mask real ones. In the signal — SESSION: can continue | context almost exhausted | exhausted.
Large files (over ~3000 lines or ~100 KB) — search and line ranges only. Long runs — in the background, output to a file, only summaries in the context. Don't end the turn: wait in the same turn, checking the file every 5–10 minutes; the turn ends only with a signal. If the session is almost exhausted — push, write "where stopped" in the report, signal STOPPED.
```


## For a running session (with a self-check)
```
Session name: <name> (<code>). Check: you were doing <branch / last task>. If this chat has no such earlier conversation, do nothing and answer in one line "not my session".

Coordinator, <date>. <The gist in 2–4 sentences.> Task — <path>. <Forbidden: …>. Result — signal <full workspace path to outbox>/<name>.md.
```

## For a new session
```
Session name: <name> (<code>). Check: this is a new task; if this chat already has another one, answer "not my session" and do nothing. Put this name at the start of your summary.

Coordinator, <date>. Task — <path> (read it in full: it sets the order of precedence of documents). <An open repository: also the rules of the process — the path to the project's rules file.> In short: <gist>. Base: … Branch: … <Forbidden: …>. Result — signal <full workspace path to outbox>/<name>.md.
```

## For a coordinator's chat (a letter from another coordinator is waiting, or an instruction to a coordinator)
Three parts, always in this order, and the feedback line. The letter itself is a file in `coord/to-<project>/`; the body only names it.
```
Session name: <coordinator, as in the chat title> (<code>).

1. Check: you are the <project> coordinator. If not, do nothing and answer in one line "not my session".
2. Read your inbox: coord/to-<project>/ — everything newer than the "Read until" mark in coord/status/<project>.md (file names are UTC). Then move the mark.
3. <The body: the gist in 1–3 sentences — which letter (<file name>), what's needed and by when. If no reply is needed, say so.>
Feedback for Prorab — when there is a reason, a file in coord/to-<method keeper>/ in the same turn; in the reply — the line "Feedback for Prorab: <file> | none".
```
A body example when the letter is feedback for Prorab: "feedback for Prorab — file 20261117-0900-<from>-<topic>.md, please answer in the nearest turn".

## Second review (a new session, a model from another family — e.g. Gemini)
```
Session name: <name> (<code>). Check: this is a new task; if this chat already has another one, answer "not my session" and do nothing. You are the second reviewer. Read <pack folder>/pack.md and follow its header. Verdict — in verdict.md in the same folder; don't read verdict-<other>.md.
```

## Critical / independent review (one more model family, for expensive branches)
```
Session name: <name> (<code>). Check: this is a new task; if this chat already has another one, answer "not my session" and do nothing. You are an independent second reviewer, read only (edits and running tests are forbidden; reading and git diff/log are allowed). Read <folder>/pack.md and follow its header. Verdict — in verdict-<model>.md in the same folder; don't read verdict.md.
```

## A card with steps for the owner (the dashboard, `ask … steps`)
One block — one action; the next block opens after "Passed". The waiting block names the result that allows "Passed".
```
ask <id> "<branch>: smoke, commit, diff, review, merge" when=now where="terminal in <repository>, then the reviewer's session" steps <<<
The steps open in order: the next one is shown only after "Passed" on the previous one.
>>>
paste <id> - "1. Smoke tests (only them)" <<<
<commands>
>>>
paste <id> - "2. One commit (only after ALL PASSED)" <<<
<commands>
>>>
paste <id> - "3. Diff for the reviewer (only after the commit)" <<<
<commands: write first `git log --format='%h %s' <base>..<branch>` into <pack folder>/branch.diff, then append `git diff <base>...<branch>` to the same file>
>>>
paste <id> <reviewer session> "4. Text for the reviewer" <<<
Session name: <name> (<code>). … Read <pack folder>/pack.md and follow its header …
>>>
paste <id> - "5. Verdict" <<<
The reviewer writes <path>/verdict.md. When it appears, tell me "board". Press "Passed" only if the verdict is APPROVED and you allow the merge.
>>>
paste <id> - "6. Merge — after APPROVED and the owner's word" <<<
<after checking the verdict the coordinator writes this block again with the same label and session (`-`), so it replaces this placeholder in place; the commands name the expected heads, as in the merge text below>
>>>
end
```

## The merge text (step 9 — the coordinator's card for the owner)
The coordinator writes it after checking the pass; the owner sending it is the merge word, and that word refers to the shas in the text.
```
Session name: <name> (<code>). Check: you were doing <branch>. If this chat has no such earlier conversation, do nothing and answer in one line "not my session".

Merge of <branch> — the owner's word. Expected heads after step 8: <remote>/main = <sha>, the head of <branch> = <sha>. The approval chain by head sha (the journal is read by sha, not by the branch name): <approved head> [← <the head its run rests on> …]. Allowed repeats of the same diff in the journal: <run time — why it is allowed> | none. Later runs past the approval (under this branch's names or on heads that descend from it), allowed: <run time — why> | none. Before merging run the check of AGENTS.md, section "Review", item "Merge" <an open repository: of the project's rules file — its path>: both heads as named, the heads of the chain approved in the journal by their sha, no later run past the approval but those named here, earlier runs of the same diff only as named here, the tree if this text asks for a squash. A head that moved ahead or isn't approved — stop, NEEDS DECISION. Merge with --no-ff, push main to the hub <the central copy has the hook of docs/10: with -o merge-tree=<the full sha of the branch head's tree>>, the signal — <path to outbox>/<name>-merge.md.
```

## Escalation (when the coordinator decides on it after a REJECTED)
```
Session name: <name> (<code>). Check: this is a new task; if this chat already has another one, answer "not my session" and do nothing. You are the escalation session. First check that CLAUDE.md points to the rules in AGENTS.md, and follow them <an open repository: and the rules of the process in the project's rules file — its path>. The task — <path to the STATE file>. Session rules — the "Rules for a session on a paid model" section in agents/model-budget.md. Only fixes for the blockers (each note fixed within the task or answered), tests, ai-review; then stop and put the result at the end of STATE.
```

## Checking code against the design (the design's author checks the executor's code)
```
Session name: <design author's name> (<code>). Check: you wrote the design <path>. If this chat has no such earlier conversation, do nothing and answer in one line "not my session".

Coordinator, <date>. The executor handed in code: branch <name>, signal <path> (READY-FOR-CHECK). Check the code against the design (the decisions section overrides the rest): what's missing, what's done differently. Read only. Result — a table "design item → done / differently / missing, path:line" in the report and signal <name>.md.
```
