# 13. Spec Kit before Prorab: a specification for a big feature

**Preliminary, before a trial: by the Spec Kit 1.4.5 documentation as of 27 Nov 2026.** Spec Kit ([github.com/github/spec-kit](https://github.com/github/spec-kit)) releases every few days, so only the names of its commands and files are relied on here. One thing was run: a Spec Kit project in a subfolder of the workspace, with the code in another folder, was checked on 27 Nov 2026 — **it works, with two workarounds** (below). The spec folder has since moved next to the workspace (below); that layout and the rest of the path haven't been run yet. Spec Kit is optional: it needs Python 3.11+ and `uv`; Prorab doesn't install it.

## When it's worth it
Only for a task of complexity 3–4 or a feature spread over several branches: then the specification, the plan and the task list replace the "short design by the strong model" before the code. Complexity 1–2, a bug fix, UI polish by eye — as usual, without Spec Kit: one of its passes costs a strong-model session.

## The path
```
coordinator proposes, owner decides ─▶ spec session: constitution (once) ─▶ specify + clarify
   ─▶ plan + tasks ─▶ new session: analyze ─▶ coordinator's OK and recount into tasks
   ─▶ the usual Prorab flow: branches, ai-review, second review, lab, merge on the owner's word
   ─▶ new session: converge on a fresh main ─▶ the feature is closed
```
- **The spec session** — a strong-model session opened in its own folder next to the workspace, `<workspace>-speckit/` (the spec folder): not inside the workspace and not inside the repository, with no `CLAUDE.md` or `AGENTS.md` anywhere above it. The reason: some agents read the instruction files of parent folders and would take the coordinator's role. The code is added as a second folder; read-only is a rule of the session, checked after the pass in the code clone: `git status` is empty, and `git config --local -l` and the list of `.git/hooks` are as before the pass (`git status` doesn't see `.git/`). The owner starts it from the coordinator's text, like any session. Neither the coordinator nor the executor runs Spec Kit commands: they read the finished files.
- **`clarify` questions are answered by the owner right in the spec session's chat** — up to five, one at a time; the decisions are written into `spec.md`. The owner isn't at the screen — the session ends the pass with a NEEDS DECISION signal, and the questions go as one card.
- **Two gates.** `analyze` (read-only check of spec ↔ plan ↔ tasks) before the coordinator's OK: no CRITICAL or HIGH findings. `converge` after the last merge — what is missing, half done, contradicting or done without being asked; added tasks become a new Prorab task. Neither replaces ai-review, the second review or the lab.

## Recount: phase → task
- One phase of `tasks.md` (Setup, Foundational, one user story, Polish) = one Prorab task = one branch. Tasks marked `[P]` go to parallel branches only if their files don't overlap.
- The task links `specs/NNN-name/tasks.md T010–T017` and the sections of `spec.md` and `plan.md` by full path, without retelling them; it adds what Prorab adds to any task: base and branch, numbers, prohibitions, review and hand-in, the lab.
- After `plan.md` most tasks are complexity 2 ("by a ready plan"); one that touches secrets, permissions, data or the network stays 4.
- Nobody ticks `tasks.md` during the work: the state lives in `docs/backlog.md`, signals and the dashboard. One closing tick before `converge`, from the coordinator's list.

## Order of precedence
The owner's word → `AGENTS.md` and the process rules file → the task file → `spec.md` (what) → `plan.md` and its appendices (how) → `tasks.md` (order). The `constitution` isn't in this chain: only Spec Kit's commands read it. A task disagrees with the specification — the executor doesn't choose, it signals NEEDS DECISION.

## Where the specification lives
- **In the spec folder next to the workspace, `<workspace>-speckit/`** (under its own git, if you keep the history — workaround 2) — not in the workspace and not in the code repository. The repository doesn't change at all, an open repository publishes nothing, the coordinator reads the files from there (the folder is attached to its chat or added with `--add-dir`), and executors don't see Spec Kit's commands. Only the spec session writes there.
- **The path to the code goes into the `constitution`**: "the code — `<full path to the clone>`, read-only; the specification and the plan live in this folder". Spec Kit's templates assume the code is in the project's root; this line gives `plan` and `converge` a point to stand on.

**The two workarounds** found in the check:
1. **The session's shell must start in the spec folder.** The command texts call Spec Kit's scripts by a relative path; from another folder (in the check: the workspace's root and the code folder) the call fails. Alternatives: the full path to the script, or `SPECIFY_INIT_DIR=<workspace>-speckit` set before the agent starts (checked from a shell, not yet through an agent).
2. **Git for the spec folder.** In the check the folder lay inside the workspace, and the workspace's git saw it: the next `git add -A` would have committed it by accident. Next to the workspace this can't happen; decide once whether the spec folder gets its own `git init` as the history of specifications (the recommended default).

Setup by the owner (run in the check, then with the folder inside the workspace; the path below is the new layout): `uvx --from git+https://github.com/github/spec-kit.git@v1.4.5 specify init <workspace>-speckit --integration <your agent's key> --script py`. The tag is trusted as is; if you need immutability, pin the commit instead. `--script py` needs `python3` in PATH. Then check: no extensions (`specify extension list`), and nothing new in the code repository (`git status` is empty).

## What not to take
- `implement` — it writes code without a branch, review or the owner's word; the Prorab flow does this part.
- The extensions `git` (`NNN-name` branches, auto-commits), `agent-context` (writes into `AGENTS.md` and `CLAUDE.md`), `github` (tasks into issues), `bug` (a duplicate of the bug cards) — don't install them; in 1.4.5 the first three aren't installed by default.
- Community presets and extensions: someone else's code in the agent's environment, without review.
