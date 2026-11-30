# 3. The coordinator's work

## The loop
```mermaid
sequenceDiagram
  participant O as Owner
  participant P as Dashboard
  participant C as Coordinator
  participant A as Agent session
  O->>P: "Sent" on a card's text
  P->>P: session → busy, signal = signal name
  O->>A: pastes the text
  A->>A: work, report
  A->>P: file in agents/outbox (signal)
  P->>P: session → review
  O->>C: "board" / "pass X is done"
  C->>C: signal → report → check against code
  C->>P: inbox file: card closed, new cards, log
  C->>O: visual status, decisions, "Needed from the owner"
```

- **The coordinator never wakes up on its own**; there's no periodic polling. A turn starts when the owner writes "board", "done" or "pass … is done".
- **Order of review:** a glance at the digest (the next item) → signal → report (summary and the sections the signal points to) → **check against the code**, not just the report (`path:line`, commit, branch) → decisions → texts → dashboard → feedback for Prorab (a file, when one of the cases of the last section happened; written before the reply, no permission asked) → a short reply to the owner, ending with the line "Feedback for Prorab: <file> | none".
- **On any turn, whatever it started with,** the coordinator first glances at `pult/data/digest.md`, section `## Sessions`, rows `finished:` (sessions that handed in a signal), for their project (the project's letter in the session id) and names an unchecked pass to the owner in the reply ("still waiting for a check: …"). It adds no polling — only a look at the summary when the turn has already begun. The list can be trusted only if every checked session is archived (or freed — state idle) right away, so that "finished" always means "waiting for a check". Do it in the same dashboard file that records the decision: `archive <id>`, or, if the session goes on working, its next text together with `wait <id> "checked; waits for <card>"` (a text alone leaves it in "finished" until the owner presses "Sent").
- **The state of live things is checked by a command, not by a page-fetch tool.** HTTP codes, redirects, headers, DNS, certificates, open ports — by a command on the owner's machine (`curl -sI`, `Resolve-DnsName` and the like): the coordinator gives the ready line, the owner pastes the output back. A page-fetch tool is for text only: it can show a code that differs from the real one (for example, "302" for a redirect that really answered 301) and does not show headers.
- **After every "done" the dashboard is updated**: card closed, the session gets a new state and task, a log entry.
- The session's proposals ("for the coordinator: strike out if wrong") are explicitly accepted or rejected and written into STATE or the design as a "Coordinator, date — …" section.

## The dashboard
A local server (`tools/pult`, Python standard library only) and the page http://localhost:8787. Only the server writes the state, so the owner's clicks and the coordinator's writes never overwrite each other.

| What | Why |
|---|---|
| **Cards** (`asks/<id>`) | "Needed from the owner": title, when, where to paste, why, texts (`pastes`) with "Copy" and "Sent" buttons |
| **Sessions** (`agents/<id>`) | name (exactly as in the agent's UI!), state, task, the `signal` field |
| **Branches** (`streams/<id>`) | the path to main by stages: code and review → second review → lab → main → rollout |
| **Briefs** (`briefs/<id>`) | the coordinator's short conclusion on a pass |
| **Log** (`log`) | what happened; tone ok / warn / fail / info |
| `meta/board`, `meta/quota*` | project name, quotas |

**Session states:** `idle` — free; `busy` — working (set by "Sent"); `review` — a signal arrived, the coordinator should review; `waiting` — waiting for an event (review, lab, merge).

**The coordinator writes** a file `pult/inbox/<YYYYMMDD-HHMMSS UTC>-<project>-<what>.json` with `{"ops": [...]}`. Operations: `set`, `merge`, `update`, `delete`, `add`. The result is in `inbox/done/<name>.result.json`. Format — `docs/04-formats.md`.

**Short form and digest.** To spare the coordinator's tokens the server also takes `inbox/*.txt` — one command per line (`busy`, `review`, `archive`, `ask`, `paste`, `stream`, `brief`, `log`, …; the last line is `end`); timestamps and log entries are added by the server. It also keeps `data/digest.md` — a summary of the dashboard, a few KB (open cards, sessions by state, branches, the last brief, signals, the log tail). **The coordinator reads the digest, not `state.json`.** A session started with `once` archives itself when its signal arrives. Details — `tools/pult/README.md`.

**Several projects on one dashboard:** an id starts with the project letter, then the record-type letter: `aa001` — a card of project a, `ag01` — a session, `as01` — a branch, `ab0115-1215` — a brief. Never touch other projects' records.

**Neighbouring projects.** A project led by another coordinator is read-only for you: you don't change its code, documents, tasks, sessions or dashboard records. Reading is fine when you need it (for example, to check how two projects connect). If the projects are linked and something must change or be decided there, write to its coordinator in `coord/to-<sibling-project>/` with the context; they decide and do it themselves. Shared code (a fork, a library) is changed in the project that owns it, and the neighbour gets a message "port to <sibling-project>". What you found in a neighbour goes to its coordinator as a message and to the owner in your report, never as a silent edit.

## Texts for sessions
- **Every text starts with "Session name: <name>".** The name on the dashboard matches the session's real name in the agent's UI.
- **For a running session** — a self-check: "Check: you were doing <branch / last task>. If that's not the case, do nothing and answer 'not my session'."
- **For a new session** — "put this name at the start of your summary".
- **A text for a coordinator's chat** (the owner relays a letter from another coordinator, or the coordinator's own instruction) has three parts, always in this order: **1. check that it's your session** ("Check: you are the <project> coordinator. If not, do nothing and answer 'not my session'"); **2. read the inbox** — `coord/to-<project>/`, everything newer than the "Read until" mark in your `status/<project>.md`, then move the mark; **3. the body** — the gist in 1–3 sentences: which letter, what's needed and by when (or "no reply needed"). The letter is the full context and stays a file in `coord/to-<project>/`; the text never replaces it.
- **One text per session at a time.** The next text for the same session waits in a card with "when: after aa0NN".
- **Steps that depend on each other** (run the smoke tests → commit → make the diff → text for the reviewer → merge) go into one card with `steps` (`ask … steps`): **one block — one action**, in order. The page shows only the first open block; the next one opens after "Passed" (a text for a session — after "Sent"). A block that waits for a result (a verdict, a report) says "tell me 'board'" and is marked "Passed" only on the result the coordinator named there (for example, APPROVED); the merge is the last block and stays hidden until then; after checking the verdict the coordinator writes it again with the same label and session, so it replaces the placeholder in place (under another label it would be added after it, and the placeholder would stay an open step); a block written again is open again, and so are the blocks after it, while the ones before keep their marks; its commands name the expected heads (step 9 of `docs/02`). The page doesn't read the verdict: "Passed" there is the owner's word, given on the result the coordinator named. Two actions in one block, or blocks that can be done out of order, are how a reviewer ends up reading a branch before its commit.
- **A card for the owner:** why — in 1–2 sentences; everything the owner pastes as is (a command, a text for a session) is a text block of its own (`paste <card> - "N. …"`, copy only), one block per action — a step in a web interface too; a numbered list of actions in the description gets merged or skipped. Several commands of one step — one line joined with `&&`, and a step that removes a safety net checks the result first in the same line (`<check of the change> && <remove the safety net>`). A command for the owner's terminal has no `!` outside single quotes — interactive bash replaces `!!`, `!$` and `!word` with a command from the history as soon as it reads the line, before anything on it runs, inside double quotes and without quotes alike: text goes in single quotes, or `set +H` goes as a block of its own before the command (`set +H && …` on the same line doesn't help; in zsh — `setopt no_bang_hist`; PowerShell has no such expansion); no exclamation marks in messages. Before giving a command, search its text for `!`: `bash -n` checks only the syntax and doesn't see history expansion. A card that gives temporary access (a key, an account, a password, a firewall rule) has `steps`, the access given is listed in it, and its last step is "remove access": the card isn't closed until that step is passed.
- **The task is a file**; the text holds the path and the gist in 2–4 sentences. Don't keep long material in the text.
- The text is written so it can be pasted as is: full paths, branch, base, where to put the signal.
- The model goes on the card ("Devin SWE2", "Claude Code · Opus", "Sonnet").
- Samples — `templates/texts/session-texts.md`.

## Files through a bridge
If the coordinator works with the owner's files through a bridge (stage / commit / list) and has no command line:
- every write is a **new file under a new path** in your output folder, built in **one call** (copy + edit + append); a file already sent through the bridge is never edited in place and sent again — the bridge may send its cached old version;
- an edit of a file that already exists on the owner's machine is built from a fresh stage of it and committed from that new path with `expectedMtimeMs` of that same stage — the stage the edit was built from, never a later one taken just for the mtime (a write without it overwrites unconditionally). The bridge refuses because the file changed — stage it again and rebuild the edit from the new copy;
- after writing, **stage the file again and compare it with your local copy byte for byte** (`cmp`), not only the size; for a file that already existed, that stage must show an mtime newer than the one the edit was built from — the same one is a stale copy: stage again; a mismatch — write again from the local copy;
- a file has one writer: a registry that several coordinators would write (numbers, for example) is kept per project — `agents/numbers-<project>.md` when one workspace serves several projects;
- the bridge doesn't delete or rename: such steps go to the executor or the owner;
- keep the file's line endings (CRLF or LF): read and write bytes.

## Handoff between coordinator chats
A chat's context is finite. A new coordinator chat starts from the handoff `docs/handoff-<date>.md` (sample — `templates/texts/handoff-coordinator.md`): role and rules, dashboard and last ids, budget as of the date, main and what was merged, current sessions, what waits for the owner, decisions of the period, the queue, prohibitions. Write it at the end of a long chat or once a day. Facts the queue rests on (the environment, the owner's habits) go in with who said them and when; the new chat's first turn asks the owner in one line whether they are still true, before proposing an order of work.

## Several coordinators
If the owner has several projects, each has its own coordinator (its own chat). They talk through files in `coord/`:
- `shared.md` — shared budgets and rules (kept by the main coordinator);
- `status/<project>.md` — what each one is doing, what they hold, what they need, the "Read until" line (the dashboard shows what is unread);
- `to-<project>/` — inbox, one message — one file.

**An infrastructure coordinator.** When there are many servers, networks and backups, a separate coordinator runs them, with its own letter on the dashboard and its own `to-<name>/` and `status/<name>.md`. It keeps the register of hosts and VM id ranges: a product coordinator gets a range by letter and doesn't change the network or the hosts itself. A config that two projects touch (for example, the network and packages on one router) is split into zones, and before editing its zone a coordinator writes to the other one. A restart window of a shared VM or server is agreed by letter in advance: every project has agent sessions running. If the servers are switched off at night, no night runs are planned.

Details — `templates/workspace/coord/README.md`. If projects share a resource (a lab machine, a cap on concurrent sessions, the test lock), the sharing rule is written in `shared.md`. A new session is opened only after checking the others' statuses.

Handing part of a project to another coordinator (for example, a separate component) — by a message with full context: code, test bench, decisions, open tasks, what stays with the sender. After the handoff the component is frozen in the sender's repository.

## Improving the method from project feedback
The method itself is a product too: it is updated the same way, in batches through review. The loop:

- **The method's keeper** collects the feedback and answers it. When the owner has many projects, it is a separate coordinator for the method; with one project, the project's own coordinator is the keeper.
- **A feedback is due** — written in the same turn — when:
  - a rule broke or was missing (an escalation, a workaround, a lost quota or hour, two rules contradicting each other);
  - the owner corrected the same thing twice;
  - the owner set a standing rule ("always… / never…") — a candidate for the method;
  - a stage or a release is finished: what works — "don't touch", what turned out superfluous.
  What works well is noted too: that says what not to break.
- **Format:** a file in `coord/to-<keeper>/` by the template `templates/texts/method-feedback.md`. One thought — one file.
- **In a coordinator handoff** the handoff file gets a line "Feedback for Prorab: sent <files> / nothing new".
- **Acceptance.** Every feedback gets an explicit answer by file in the keeper's nearest turn: "accepted", "rejected — why", or "needs the owner's decision". Only the depersonalized essence goes into the package. "Taste" fixes wait for a second project or the owner's word; a rule is removed only on evidence from practice.
- **Release.** The usual path: a batch → review → merge → a tag. A case that produced a rule is recorded as a line in `docs/lessons.md` ("what happened → what became the rule"). The skill is updated only by a card the owner confirms: the skill doesn't change itself. The Version line is the one exception: the release batch raises it, and the release tag with the same number is set by a separate step after that batch's merge.
- **Closure.** After the merge — a letter to all coordinators says what changed, with the blocks to insert into the project's `AGENTS.md` and reviewer prompt verbatim (or the templates' diff between the tags) and the mark "doesn't concern small products (docs/11)" where it applies; each coordinator writes in its status "Project rules checked against Prorab: v<X>"; and the feedback's author is asked to check the generalization: that the package says what they meant.
