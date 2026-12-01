# Prorab

**English** · [Русский](README.ru.md)

**Prorab — a foreman for your AI coding crew.**

Build software with AI agents without losing control: you set the goal, agents write, test and review the code, and nothing is merged without your OK.

*Prorab* (Russian «прораб») is a construction site foreman. He doesn't lay bricks: he hands out work orders, accepts the finished job and answers to the client. That is the role this method gives to the coordinator — a chat with a strong model.

| Construction site | Prorab |
|---|---|
| client | the owner: decides and approves, doesn't have to write code |
| foreman | the coordinator, a chat with a strong model (the author's — Claude): tasks, checking results against the code, the dashboard |
| crew | the executor agent (the author's — Devin): pattern-based code, tests, labs |
| architect | a strong model in its own session (the author's — Claude Code): designs, hard code, escalations |
| site inspection | ai-review on every diff + a review by a model from another family |
| work log | STATE files, reports, completion signals — all plain files |
| acceptance | merge to main only after `[APPROVED]` and the owner's go-ahead |

It works for any software product: web, mobile and desktop apps, server systems, tools, games, data. It isn't tied to a particular machine, cloud or AI product: the roles can be filled by different tools ([docs/12-environments.md](docs/12-environments.md)), and the sections about live systems, labs and a shared workstation apply only if you have them.

## Why Prorab
- **Nothing reaches main without your word.** Every diff goes through ai-review with a clean context; branches with a high cost of error also get a model from another family. You see a verdict, not a promise.
- **You are on the team too — with the final say.** The coordinator brings decisions with a recommendation, so you can answer "accepted"; what to build and at what pace stays yours.
- **The dashboard shows what is needed from you now** — not a task board to keep up with, but the cards that wait for your answer.
- **Plain files, any tools.** Tasks, signals, reports and rules are files in a workspace next to your code. By the products' documentation, many coordinators and executors can fill the roles — or all of them in one environment ([docs/12-environments.md](docs/12-environments.md)).
- **It starts on your existing project with no writes to the repository** — see below.
- **Rules that get better with use** — see below.

## Where it loses
- **It is slower than one agent on a small job.** A pass has a task, review and a signal; for a one-off script that is overhead.
- **Reviews cost tokens.** Each diff is read again by a reviewer, the expensive branches twice.
- **It needs your attention in short bursts:** reading the status, answering cards, saying "merge". Fire-and-forget it is not.
- **Local, not cloud.** The executor works on a machine that sees your workspace; cloud agents and web chats without a folder don't fit as they are.
- **Some tools lean on the author's setup for now:** ai-review runs through the Claude CLI; the test lock and the dashboard scripts are PowerShell first (the dashboard itself runs anywhere on Python).
- **One owner, not a team.** Several projects and coordinators — yes; a team with its own pull-request flow — not yet.

## Who it's for
An owner who builds a product but doesn't write code — an engineer from another field, a founder, a domain expert — and a developer who wants agents to do the typing under a review they can trust. If you want a hosted service or an autonomous agent you never look at, take something else (see "Prorab and similar projects").

## Start with your existing project
**15 minutes to the first task, with no changes in your repository.**

1. Create a workspace next to your code, in the mode that leaves the repository alone (`--public-repo`; without it the script stops on a repository that already has commits and writes nothing: the usual mode is for a new repository):
   `python tools/new-project.py --name "My project" --workspace <new folder> --repo <your repository> --public-repo`

   Then the local hub the agents push to (they never push to your hosting): `git init --bare <folder>/<project>.git`, in your clone `git remote add hub <folder>/<project>.git` and `git push hub main` ([docs/09-bootstrap.md](docs/09-bootstrap.md), step 2).
2. Open the coordinator's chat on the workspace and give it the instructions from `<workspace>/templates/texts/coordinator-instructions.md` (where they go in your environment — the table at its top).
3. The first task is a look at the project — a step of the method that the coordinator writes as an ordinary task: the strong model, read-only, brings one page of facts, each with `path:line`. The second is a baseline: your tests run the way your CI runs them, twice, and a secrets check over the history. Nothing is installed without your word. How long these two take depends on your tests. A ready task template for the look comes in a later version.

Three promises:
- **What Prorab and its scripts write into your repository's history: nothing.** Rules, tasks, reports and the review log live in the workspace. Method files appear in the repository only after you accept the rewritten draft, as a separate commit ([docs/09-bootstrap.md](docs/09-bootstrap.md)). The git hooks, if you install them, live in `.git/hooks` of your clone — not in its history (if your clone sets `core.hooksPath` to another folder, the hook goes there and the installer prints its path — and if that folder is inside the repository, the hook file is a change in it).
- **What is read:** the look reads, in this order, the agent rules already in the project, CI and build files, README and CONTRIBUTING, git (branches, remotes, hooks), and code only where those don't answer. We recommend asking the executor to do the look in a fresh clone from git — then untracked files such as `.env` aren't there.
- **What leaves your machine:** your code is read by the models in your own sessions, on your own subscription. Prorab itself sends nothing anywhere. If you install the hooks on Windows and have no gitleaks, it asks before downloading that one program, and checks its sha256 against the checksums published with the same release (this guards the download in transit, not against a replaced release); on other systems the installer asks you to install gitleaks yourself.

**How to leave:** run `python <workspace>/tools/install-hooks.py --remove` in each clone where you installed the hooks, then delete the workspace. Nothing is left in the repository (git may keep empty `[prorab]` and `[internalwords]` section headers in `.git/config`). Outside it, remove what was installed or accepted separately: the `hub` remote in each clone (`git remote remove hub`) and the hub folder if you don't keep it, the verified gitleaks copy in the user cache, the dashboard autostart entry if you installed one, and the copy of the skill in the agent environment.

A new project instead: `python tools/new-project.py --name "…" --workspace <workspace folder> --repo <repository>` — see [docs/09-bootstrap.md](docs/09-bootstrap.md).

## Rules that get better with use
Every coordinator and the owner write down what went wrong and what helped; the maintainer turns that into rules. On 26 Nov 2026:
- the feedback registry, kept since 16 Nov 2026, held about 250 lines — from the owner and six project coordinators;
- the live rules between releases went from v1 (24 Nov) to v28 (26 Nov); each rule names its occasion — a concrete case — and keeps a "Was" line with the text it replaced;
- at a release the live rules move into the package, and the file starts over.

Honestly: some of these rules fix the maintainer's own mistakes. And rules aren't free — every coordinator reads them every session, so their growth costs tokens. What we do about it: at a release the rules are folded into the package in a compressed form; since 0.3.0 the coordinator reads review rounds as deltas, keeps its status under ~4 KB and finds the main points at the top of every report.

## Prorab and similar projects
Checked on 27 Nov 2026. No checkmark table: they solve different problems, and several combine well.
- **You want a specification before the code** — an idea turned into spec → plan → tasks by commands inside your agent: take [Spec Kit](https://github.com/github/spec-kit). It doesn't run reviews or merges, so it can come before Prorab for a big feature: [docs/13-spec-kit.md](docs/13-spec-kit.md).
- **You want an agile team of agent personas** — analyst, product manager, architect, scrum master — producing requirements and stories: take [BMAD Method](https://github.com/bmad-code-org/BMAD-METHOD).
- **You want many agents running in parallel and an eye on them:** take an agent orchestrator — [Claude Squad](https://github.com/smtg-ai/claude-squad) in the terminal, [Conductor](https://www.conductor.build/) on a Mac, or the open agent platform [OpenHands](https://github.com/OpenHands/OpenHands).
- **You want a process around the agents** — tasks as files, a review of every diff by a clean context and another model family, a signal at the end of every pass, a dashboard of what's needed from you, and no merge without your word: that is Prorab, and it works with the agents above.

## Price
The author's setup costs **$120 a month plus tax (depends on the country); for the author, with tax — $138.** What it consists of and a cheaper start on one subscription — [docs/10-reference-setup.md](docs/10-reference-setup.md), with the picture "An example of the author's workplace".

## Other languages
Documents, templates and the skill come in English and Russian. For any other language take the English templates: the coordinator speaks the owner's language anyway.

## Where to start
1. **[METHOD.md](METHOD.md)** — the whole method on one page: ten principles and the loop.
2. **[diagrams/prorab.html](diagrams/prorab.html)** — diagrams: roles and files, the branch path, the coordinator loop, several coordinators.
3. **[docs/](docs/)** — details by topic, from roles to lessons learned; which tools fit which role — [docs/12-environments.md](docs/12-environments.md).
4. The coordinator's skill — in [skill/prorab/](skill/prorab/) (`SKILL.md`, Agent Skills format): put it where your coordinator's environment reads skills ([docs/12-environments.md](docs/12-environments.md#where-the-skill-goes)), and a new chat works by the method on its own.

## What's inside
| Folder | What |
|---|---|
| `METHOD.md` | the method on one page |
| `docs/` | 01 roles and models · 02 branch path · 03 coordination and dashboard · 04 formats · 05 budgets · 06 hygiene and prohibitions · 07 tests and labs · 08 working with the owner · 09 bootstrap · 10 reference setup · 11 small products · 12 environments · 13 Spec Kit · lessons · glossary |
| `diagrams/` | diagrams (HTML, opens in a browser offline) |
| `skill/prorab/` | the coordinator's skill (`SKILL.md`, Agent Skills format) |
| `templates/repo/` | for the code repository: `AGENTS.md`, `CLAUDE.md`, `.gitignore`, PR template and backlog check (in `_github/`, becomes `.github/` on bootstrap), `docs/backlog.md`, bug card template, `PRODUCT_SPEC.md`, reviewer prompt; `AGENTS.md`, `CLAUDE.md` and the PR template have a divider line — for an open repository `new-project.py --public-repo` keeps what is below it out of the repository (the rules of the process go to the workspace) |
| `templates/workspace/` | for the workspace: README, `model-budget.md`, number registry, AUTO queue, internal-words list, `coord/`, roadmap |
| `templates/texts/` | samples: task, signal, STATE, report, review pack, verdict, coordinator message, session texts, AUTO task, coordinator handoff, feedback for Prorab, UI review, coordinator instructions |
| `tools/` | dashboard, `ai-review.py`, test lock, lock-share check, status line, AUTO inbox waiter, gitleaks hook, `new-project.py` |
| `ru/` | Russian version of all documents, templates and the skill |

## Requirements
- Python 3.8+ (dashboard, ai-review, bootstrap — standard library only).
- Claude Code CLI (`claude`) for ai-review, with any executor: via subscription or an API key.
- Windows PowerShell 5.1+ for the test lock and the dashboard `.cmd` scripts (elsewhere run the dashboard with `python server.py`).
- Node.js — only for the status line (optional).
- The tools and the dashboard UI are in English (`new-project.py` also answers in Russian, and the Russian tree has its own `ru/tools/tests-lock.ps1`).

## Feedback
Prorab grows from feedback, and yours counts. Something broke or didn't fit — open an issue with the "Feedback for Prorab" template; a question or an idea — GitHub Discussions; a vulnerability — privately, as [SECURITY.md](SECURITY.md) describes, not in a public issue. Feedback is read every Friday, and a release with what came of it goes out every two weeks — how it works: [CONTRIBUTING.md](CONTRIBUTING.md).

## Where it comes from
The method grew out of real projects: over a few weeks dozens of branches, several coordinators and parallel agent sessions went through it. Why each rule is the way it is — [docs/lessons.md](docs/lessons.md).

## License
MIT — see [LICENSE](LICENSE).
