FROM: coordinator
MODE: AUTO
ID: AUTO-<YYYY-MM-DD>-<NN>-<topic>
BASIS: auto-queue.md item N (approved by the owner <date>) | category "<from the allowed-without-OK list>"
TASK: <text or a link to a file in agents/next/>
DONE WHEN: <criterion>
STOP IF: <when to stop and ask>

<!-- Goes into agents/inbox/. The executor picks it up via tools/wait-inbox.ps1, moves it to agents/sent/,
does it and writes a signal. Without the owner's OK, AUTO may only: continue a task that stopped on its own
(same task, same basis, with its STOPPED signal for a limit or a pause; a STOPPED after a REJECTED (from the branch's second on) — once the coordinator's decision on the next round is in a coordinator's section of STATE; a READY-FOR-CHECK for a second review — once `verdict.md` is written, or the coordinator's decision on the second review's result is written in a coordinator's section of STATE; not one the owner stopped), fix review blockers (from `review.log`, `verdict.md` or a coordinator's section of STATE — not ones you wrote down yourself; from the branch's second REJECTED on — only with the coordinator's decision on the next round in a coordinator's section of STATE) and answer the notes in the same branch,
re-run a failed test after a fix, research (reading and a report only — no secret files, no commits, installs, running project code
or services tied to the project), clarify a report (an answer only). Details and the forbidden list — the AUTO section
of AGENTS.md; in an open repository — of the project's rules file, `<workspace>/agents/<project-slug>-rules.md`: name its path in TASK. -->
