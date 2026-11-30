# 12. Environments: which tools can fill the roles

**Checked against the products' documentation on 27 Nov 2026.** Nothing on this page was installed or run for the check: every ● below is "by the documentation". Products change faster than the method — in half a year one was renamed, one closed and one changed its pricing, so product names live on dated pages: this one, the author's setup ([10-reference-setup.md](10-reference-setup.md)) and Spec Kit ([13-spec-kit.md](13-spec-kit.md)); the rest of the method speaks in roles ([01-roles-and-models.md](01-roles-and-models.md)).

The short version: **Prorab hardly depends on the environment, because its interface is files.** The coordinator needs to read and write the workspace on your computer. The executor needs the repository, a command line, git and the right to write a signal into a folder outside the repository. If the coordinator fits and the executor fits, the pair fits.

Marks: ✓ works as is · ● needs setup · ✗ doesn't work.

## Role → minimum capabilities
| Role | Required | Nice to have |
|---|---|---|
| **Coordinator** | Reads and **creates files** in the workspace on the owner's computer without manual uploads (summaries, signals, reports, `.diff` → tasks, dashboard commands, messages, rules). A strong model with a long context. Standing instructions (a project, a rules file or a skill). Writes only to the workspace, not to the repository | Read-only git commands (then the coordinator compares the diff and the hub head itself; the `.diff` file and the `HUB:` line in the signal stay required). The `SKILL.md` skill format. The remaining limit is visible. Web search |
| **Executor** | Works where both the repository and the workspace are visible. Edits code, runs commands and tests, commits and pushes to the central copy (the hub: a local bare repository in a folder on a disk or a share; an external hosting service is the owner's). **Writes a file outside the repository** — signal, report, STATE. Reads `AGENTS.md` (by itself or through a pointer file). Runs a pass without confirming every command. Any end of a pass — a signal. Can run `python tools/ai-review.py` | Separate working copies (worktree), resuming a session, subtasks on a cheap model (pre-review), running without a window (AUTO mode), a cheap or unlimited model, a model from another family inside (second review) |
| **ai-review** | A CLI with a one-shot run without a dialogue. Text in (stdin or a file). Code **read-only**. A clean context: no personal settings, hooks or extensions of the owner. Known places with secrets denied. A choice of model. An answer the script can parse (the verdict) and a distinguishable "limit" error | JSON output with the model's name and the cost. Sign-in by subscription and by key. A model family other than the one that wrote the code |
| **Second review** | A model **from another family** than the code's author and ai-review. Reads one file (`pack.md`), changes nothing, doesn't see the other verdict. A chat with a file upload is enough | Read access to the repository. A known remaining quota |
| **Dashboard** | Python 3.8+, a browser. Quotas typed by hand work in any environment | A quota source a program can read |

## Environments as coordinator
| Environment | Workspace files | Commands | Instructions and skill | Rating | Sources |
|---|---|---|---|---|---|
| **Claude app for desktop** (a chat with an attached folder; Cowork in the documentation) | reads and writes attached folders; paid plans; macOS, Windows. By the author's experience: doesn't take a network path, takes a mapped drive letter | not on the owner's machine (they run in Anthropic's isolated environment) | project and folder instructions; skill — a ZIP via Customize → Skills | ✓ the author's combination | A1, A7 |
| **Claude Code** (terminal or the Code tab) | yes, plus `--add-dir` | yes | `CLAUDE.md` of the workspace; skills | ● its own session in the workspace | A2, A4 |
| **ChatGPT for desktop** (a local project; Codex inside) | reads and changes files in each attached folder; macOS, Windows, Linux. Not on the web or the phone | yes (permission modes) | a local project reads the folder's `AGENTS.md`; `SKILL.md` supported | ● | O1, O7, O8 |
| **Cursor** (an agent window on the workspace) | yes; the Ask and Plan modes are read-only — Agent mode is needed | yes | `.cursor/rules`, `AGENTS.md`; skills | ● | C2, C8, C11 |
| **Devin Desktop / CLI** | yes | yes | `.devin/rules`, `AGENTS.md`, skills | ● | D3, D10 |
| **Copilot** (VS Code, Copilot CLI) | yes, `--add-dir` | yes | `AGENTS.md`, `.github/skills/` | ● | H2, H3 |
| **Gemini app** | Mac — attached folders in task mode; Windows — not described; web — uploads only | no | Gems | ✗ Windows and web; Mac unchecked | G6, G7 |
| **Web chats** without the desktop app | no access to a folder | no | — | ✗ | A1, O8 |

## Environments as executor
| Environment | `AGENTS.md` | Writing outside the repository | Unattended · one-shot run | Another family inside | Rating | Sources |
|---|---|---|---|---|---|---|
| **Devin Local / Devin CLI** (Windsurf is called Devin Desktop since 2 Jun 2026) | by itself, root and nested | `/add-dir`, rules `Write(<path>/**)` | modes `accept-edits`, `smart`, `dangerous` · `devin -p` (output format not described) | yes: Claude, GPT, Gemini — from the quota | ✓ the author's combination | D1–D4, D8 |
| **Claude Code** | by itself since v2.1.277 if there's no `CLAUDE.md`; otherwise `CLAUDE.md` with the line `@AGENTS.md` (as in the template) | `--add-dir` | `--permission-mode auto` · `claude -p` | no | ✓ | A3, A4, A6, A8 |
| **Cursor**, agent and the `agent` CLI | by itself, root and nested | writing outside the project folder is closed by default (External-File Protection); in the CLI — rules `Write(<path>)` | Allowlist, Run Everything · `agent -p --output-format json` | yes: Anthropic, OpenAI, Google — paid separately | ● | C1–C4, C7, C10 |
| **Codex** (CLI, app) | by itself, from the root down; **at most 32 KiB** | `--add-dir`, `writable_roots` | `--ask-for-approval never` · `codex exec` (read-only by default), `--json`, `-o`; in `workspace-write` mode `.git` is write-protected and the network is off | no | ● | O2–O4, O9, O10 |
| **Copilot CLI**, VS Code agents | by itself | `--add-dir` | `--allow-tool`, `--deny-tool` · `copilot -p --output-format json` | yes: OpenAI, Anthropic, Google | ● | H2–H4, H6, H7 |
| **Antigravity** (`agy`) and **Gemini CLI** (since 18 Jun 2026 only with a paid key or a business licence) | Antigravity — by itself; Gemini CLI — via the `context.fileName` setting | `--add-dir`; `--include-directories` | `--mode auto`; `--approval-mode auto_edit` · `agy -p`; `gemini -p --output-format json` | Antigravity — yes (Claude) | ● | G1–G5, G9 |
| **Cline** (extension, CLI) | finds it by itself | "Edit all files" in auto-approve | the CLI with a prompt allows everything by default · `cline --json` | any — your own key | ● expensive and risky by default | X1–X3 |
| **Cloud agents**: Devin Cloud, Copilot cloud agent, Cursor Cloud Agents, Codex Cloud, Jules | yes (Devin Cloud — the first 16 KiB) | **no access to a folder on your computer** | — | — | ✗ as is | D5, D7, H1, C5, O6, G8 |
| **Aider** | doesn't read it by itself (`read: AGENTS.md`) | — | pair programming, not an agent; commits but doesn't push | any | ✗ as executor | X6–X8 |
| **Roo Code** | — | — | the extension closed, the repository archived since 15 May 2026 | — | ✗ | X5 |

The cloud agents' exceptions — when their "hands" run on the owner's machine (Devin's Local Hands, Cursor's My Machines) — are in effect a local executor; Prorab doesn't promise them. OpenCode and Kiro fit by the same signs (local, read `AGENTS.md`, a one-shot run) but weren't looked at in detail.

**Coordinator × executor.** A pair is rated by the worse of its two ratings: the two talk only through the workspace's files. The condition for any pair — both see one workspace (one machine or a share), and the executor's machine has what ai-review runs with. A web chat without a folder, the Gemini app on Windows and cloud agents don't work in any pair.

## All in one environment
An equal option, not a compromise. The roles are kept apart by four things, and none needs a second product:
1. **Session** — the coordinator and the executor are never in one chat; the reviewer is a separate one-shot run with a clean context.
2. **Folder** — the coordinator's session is opened on the workspace, the executor's — in its own copy of the repository (worktree).
3. **Rules file** — the workspace has its own (the coordinator's instructions), the repository its own (`AGENTS.md`, the executor's rules).
4. **Permissions** — the coordinator can't write to the repository; the executor can't write to `coord/`, the dashboard's inbox, or its own rules and environment settings: through the tool's permissions where it has them, otherwise as a rule in the task ([10-reference-setup.md](10-reference-setup.md), "Honestly").

The read-only modes (Ask, Plan) don't suit the coordinator: it has to write tasks and dashboard commands. Limit it by the folder, not by the mode.

The price of one environment: the code, ai-review and the coordinator may turn out to be one model family — the review's independence is then only the clean context. Keep the second review, by another family, for every branch with a high cost of error. And one shared limit covers every role — the budget rules matter more ([05-budgets.md](05-budgets.md)).

## Three reference combinations
**By the documentation, not checked by a run.** Trial passes on each are optional and come after the release; until then treat these as a map, not a guarantee. A mixed pair ("a chat of one family + an executor of another") needs no steps of its own: take the coordinator's steps from one combination and the executor's from another.

1. **One Claude subscription.** Coordinator — a Claude app chat with the workspace attached, or a Claude Code session in the workspace, on a strong model. Executor — Claude Code in a worktree on a cheaper model. ai-review — as is. Second review — any chat of another family with `pack.md` uploaded. Needs no package code.
2. **Cursor only.** Two windows: the workspace (coordinator, Agent mode, a strong model) and the repository (executor, a cheaper model). Steps: the coordinator's instructions in `.cursor/rules/` of the workspace; let the executor write to the signals folder (lift or work around the protection against writing outside the project; lifting it opens writes beyond that folder too, so where the tool can, allow only the signals folder); `.cursor/` among the protected files; second review — another family in a new Cursor chat. ai-review — the Claude CLI until there is an adapter.
3. **ChatGPT + Codex.** A local ChatGPT project on the workspace (coordinator) and Codex in the repository, Worktree mode (executor). Steps: the workspace's `AGENTS.md` holds the coordinator's instructions; the repository's `AGENTS.md` fits 32 KiB; allow writing to `.git` and the workspace (and the network, if the central copy is on a share) — writing to `.git` also opens `.git/hooks` and `.git/config`, the way around the hooks that `AGENTS.md` forbids; second review — a chat of another family. ai-review — the Claude CLI until there is an adapter.

## Is your environment fit for Prorab
Coordinator:
- [ ] The chat reads and creates files in a folder on your computer without manual uploads. No — the environment doesn't fit.
- [ ] A created file lands on the disk whole (try it: create a file, compare the size).
- [ ] Standing instructions can be set: a project, a rules file or a skill.
- [ ] A strong model; the remaining limit is visible.
- [ ] Nice to have: read-only git commands.

Executor:
- [ ] Works on a machine where both the repository and the workspace are visible. A cloud agent doesn't fit.
- [ ] Runs commands and tests, commits and pushes to your central copy.
- [ ] Writes a file outside the repository (try it: "create a file in the signals folder").
- [ ] Reads `AGENTS.md` by itself or through a pointer file, and the file fits the tool's limit.
- [ ] Runs a pass without asking about every command, but with a list of what's allowed — not "allow everything" on your work machine.
- [ ] Can't edit its own rules, settings and hooks (they are protected files).

Review and separation:
- [ ] ai-review runs on the executor's machine (for now — the Claude CLI).
- [ ] There is a model from another family for the second review — inside the environment or in a separate chat.
- [ ] The coordinator and the executor are different sessions, different folders, different rules files.

**A trial pass (15 minutes)** instead of trusting the checklist: the task "add a line to README in a new branch, run `ai-review.py --dry`, push the branch, drop a signal", then a task that can't be done — wait for a `STOPPED` signal. Passed — the environment fits.

## ai-review — through the Claude CLI for now
`tools/ai-review.py` in this release works only through the Claude CLI (`claude -p`, by subscription or API key) — with any executor. With an executor that isn't Claude that is even a plus: the code and its review come from different families. Without the Claude CLI, run another reviewer by hand with `REVIEWER_PROMPT.md`; the verdict format stays the same. Adapters for other CLIs are planned later.

The other places where the package still leans on the author's combination: the quota cards (the Claude Code status line; other environments — typed by hand on the dashboard) and the dashboard's session group and stage names (they are labels; `group=devin` means "executors").

## `AGENTS.md` size
Some tools read only the start of the file: **Codex reads at most 32 KiB (O4), the cloud Devin — the first 16 KiB (D7).** In `templates/repo/AGENTS.md` the section “A signal at the end of any task” stands above the divider line; review and the other rules of the process go below it. The section is a rule of the process all the same: in the usual mode the whole file, this section included, goes into the repository, and in `--public-repo` mode `new-project.py` does not leave the section in the repository draft: `take_signal_section` cuts it out of the part above the divider and writes it, together with the lower parts, into `<workspace>/agents/<project-slug>-rules.md`; the draft keeps only the engineering rules. Check the size of your copy (`wc -c AGENTS.md`) against your executor's limit — in the usual mode the whole template goes into the repository; if it doesn't fit, move the lower part into the workspace's rules file (the `--public-repo` mode of `new-project.py` already does so).

## Where the skill goes
The coordinator's skill is in the open Agent Skills format: a folder named like the skill — `prorab` — with `SKILL.md` inside. Take it from the package's `skill/prorab/` folder (`ru/skill/prorab/` for Russian) and put it into the workspace where the coordinator's environment looks for skills:

| Environment | Skill folder |
|---|---|
| Claude app | upload the folder as a ZIP: Customize → Skills |
| Claude Code | `.claude/skills/prorab/` |
| Codex, ChatGPT (Cursor reads this folder too) | `.agents/skills/prorab/` |
| Cursor | `.cursor/skills/prorab/` |
| Devin | `.devin/skills/prorab/` |
| Copilot | `.github/skills/prorab/` |

The folders are as the documentation named them on 27 Nov 2026; check your tool's page before relying on one.

Where to put the coordinator's instructions in each environment — the table at the top of `templates/texts/coordinator-instructions.md`.

## What couldn't be checked
- **Nothing was run.** Especially: whether Cursor's protection against writing outside the project can be lifted for one folder; Codex committing without confirmations while `.git` is protected; `devin -p` permission prompts and output format; pushing to a central copy by a disk path or a share from each agent.
- **A coordinator other than Claude on real work:** whether ChatGPT, Cursor or Devin can carry the coordinator's loop (summary → checking against the code → cards) is a question of model quality and chat length; the documentation doesn't answer it.
- **ChatGPT for desktop:** on which plans local folders are available and whether a plain chat writes files. **Gemini on Mac:** whether it creates new files.
- **Quota sources** for Cursor and Devin: only pages and an in-app line were found.
- **Exact flags:** some pages were read through a summarising tool; check a flag on the installed tool before a script relies on it.
- **Prices and plans** aren't on this page: they change faster than it does.

## Sources (accessed 27 Nov 2026)
- **A1** support.claude.com/en/articles/13345190-getting-started-with-cowork · **A2** code.claude.com/docs/en/desktop.md · **A3** code.claude.com/docs/en/headless.md · **A4** code.claude.com/docs/en/memory.md · **A6** code.claude.com/docs/en/permission-modes.md · **A7** support.claude.com/en/articles/12512180-using-skills-in-claude · **A8** code.claude.com/docs/en/model-config.md
- **O1** learn.chatgpt.com/docs/projects · **O2** learn.chatgpt.com/docs/non-interactive-mode · **O3** learn.chatgpt.com/docs/agent-approvals-security · **O4** learn.chatgpt.com/docs/agent-configuration/agents-md · **O6** learn.chatgpt.com/docs/cloud · **O7** learn.chatgpt.com/docs/build-skills · **O8** help.openai.com/en/articles/20001275-chatgpt-work-and-codex · **O9** learn.chatgpt.com/docs/config-file/config-reference · **O10** learn.chatgpt.com/docs/models
- **G1** geminicli.com/docs/ · **G2** geminicli.com/docs/cli/gemini-md/ · **G3** geminicli.com/docs/cli/headless/ · **G4** antigravity.google/docs/rules · **G5** antigravity.google/docs/cli/reference/ · **G6** support.google.com/gemini/answer/17208717 · **G7** gemini.google/desktop/ · **G8** jules.google/docs/ · **G9** antigravity.google/docs/models
- **C1** cursor.com/docs/agent/security/run-modes · **C2** cursor.com/docs/rules · **C3** cursor.com/docs/cli/reference/parameters · **C4** cursor.com/docs/cli/headless · **C5** cursor.com/docs/cloud-agent · **C7** cursor.com/docs/models-and-pricing · **C8** cursor.com/docs/skills · **C10** cursor.com/docs/cli/reference/permissions · **C11** cursor.com/help/ai-features/ask-mode
- **D1** docs.devin.ai/desktop/devin-desktop-faq · **D2** docs.devin.ai/cli/reference/commands · **D3** docs.devin.ai/cli/extensibility/rules · **D4** docs.devin.ai/cli/reference/permissions · **D5** docs.devin.ai/onboard-devin/environment · **D7** docs.devin.ai/onboard-devin/agents-md · **D8** docs.devin.ai/desktop/models · **D10** docs.devin.ai/desktop/devin-local/modes
- **H1** docs.github.com/en/copilot/concepts/agents/coding-agent/about-coding-agent · **H2** docs.github.com/en/copilot/reference/copilot-cli-reference/cli-programmatic-reference · **H3** docs.github.com/en/copilot/reference/custom-instructions-support · **H4** code.visualstudio.com/docs/agents/run/agent-harnesses · **H6** docs.github.com/en/copilot/reference/ai-models/supported-models · **H7** code.visualstudio.com/docs/agents/run/approvals
- **X1** docs.cline.bot/features/auto-approve.md · **X2** docs.cline.bot/cli/cli-reference.md · **X3** docs.cline.bot/customization/cline-rules.md · **X5** github.com/RooCodeInc/Roo-Code · **X6** aider.chat/docs/git.html · **X7** aider.chat/docs/scripting.html · **X8** api.github.com/repos/Aider-AI/aider/releases/latest
- Standards: **AGENTS.md** — agents.md (an open format stewarded by the Agentic AI Foundation, Linux Foundation) · **Agent Skills** — agentskills.io/specification.md (the folder name must match the skill's `name`)
