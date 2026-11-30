# An independent UI review of a product with a window — texts (samples)

Three parts: **A** — the text for the reviewer's session; **B** — the task file; **C** — the list of states for screenshots, which goes into the executor's task **before** the review. Angle brackets — substitute. From practice: the review came after three rounds of the owner's live look, on screenshots of one build; one pass took about 14 % of the reviewer model's weekly limit. Where it fits in the path — `docs/07`, "A product with a window".

## A. The text for the reviewer's session
```
Session name: <reviewer session>

<For a new session:> Put this name at the start of your summary.
<For a running session:> Check: you were doing <this session's previous task>. If that's not the case, do nothing and answer "not my session".

New task — an independent UI review of <product> (build <build>) from screenshots. The task — <path to the task file> (read it in full). In short: go through every screen as a <target user> who sees the program for the first time and say what blocks the release of <version>, what is unclear, what could be better; texts — with translation in mind. Don't repeat the owner's decisions (the refinement lists); disagreement — a separate section, up to 3 points.

Read-only: run nothing, don't go on the network, don't read secrets or keys, don't edit files — except the report <path to the report> and the signal <path to the signal>. The report — no longer than ~2 pages, the format is in the task.
```

## B. The task file `agents/next/<reviewer>-<product>-ui-review.md`
```
# An independent UI review of <product> (build <build>)

- Session: <reviewer session>
- Signal: agents/outbox/<signal name>.md (overwrite)
- Report: reports/<date>-<product>-ui-review.md
- Start: on the owner's word, after build <build> is handed in
- Build: <branch> @ <commit>
- Forbidden: running the build or anything else, going on the network, reading secrets and keys, editing any files except your own report and signal.

## What it is and why
<Product> — <one or two lines: for whom, what it does, on which platform>. Release <version> is being prepared; <interface language> is the base for translations. The owner looked at the window live for <N> rounds and wants an independent opinion: what still blocks the release, what is unclear to a person, what could be better.

## What to read — in order of precedence
1. The owner's decisions and rules — the refinement lists agents/next/<...>-fixes-1.md … -N.md ("Rules" and "Owner's decisions" sections). The owner's decisions outrank the layout.
2. The layout — <path> (the owner's decisions on the layout are in its README).
3. The build's screenshots — reports/shots-<build>/ (all screens and states by the list); the owner's screenshots — reports/shots-owner-<build>/ (if any).

## What to do
- Go through every screen as a <target user> who sees the program for the first time: clarity, hierarchy, consistency, texts, states (empty, no data, error, no connection), dangerous actions (deletion, rollback, apply — is a person protected from a mistake), accessibility by the screenshot (contrast, size of targets, visible focus, state not by colour alone).
- Separately: does the window show "normal" when there is no data or it is stale.
- Don't repeat the items of the refinement lists — they are solved or in work. If an owner's decision, in your view, harms the user — a section "Object to the owner" with the argument, up to 3 points.
- Judge the texts with translation in mind too: the unclear, jargon, config field names in the interface, too long for a button or a column, strings with numbers without plural forms — with a suggested wording.
- What the screenshots don't show — don't judge, list it in the summary ("not assessed — no screenshots: …").

## The report (no longer than ~2 pages)
1. The first 5 lines — the summary for the owner: is the window ready for release by its look; the three main problems; what was not assessed.
2. A table of findings, heaviest first, at most 30: # | screen | what is wrong | why (owner's rule / principle / risk for the user) | how to improve | weight (blocks the release / worth doing / taste). Refer to screenshots by file name.
3. "Texts" — wording → variant.
4. "Object to the owner" — up to 3 points.
5. "What is good" — 3–5 lines (so as not to break it while editing).
6. At the bottom — "Model: …".

## The signal
TASK: UI review of <product>, build <build>
STATUS: DONE | NEEDS DECISION
NEXT: —
REPORT: <workspace>/reports/<date>-<product>-ui-review.md
READ: report — the first 5 lines and the findings table
BRANCH / COMMIT: none (no code was changed)
DIFF: none (no code)
HUB: no commits
TESTS: none — read-only review, nothing was run
REVIEW: none — this session is the review
AFTER [APPROVED]: —
SESSION: can continue | context almost exhausted | exhausted
FOR THE COORDINATOR: findings — blocks the release N · worth doing N · taste N; <what matters next>
NEEDED FROM THE OWNER: … | nothing
```

## C. States for screenshots — into the executor's task before the review
```
Screenshots in reports/shots-<build>/ — every screen and every state, a file per state, name = screen-state:
- all screens in each theme (light, dark and others, if any);
- empty (no objects at all), loading, "no data", data is stale;
- no connection / connection error; an error when applying changes;
- every confirmation dialog (deletion, rollback, dangerous actions);
- every mode of every switch and every tab;
- limit values (maximum of elements, the longest strings, pseudo-language +40 %);
- the tray icon menu, a system notification, if any;
- the window of minimum size.

All of them from a separate clean run of the demo mode, not after e2e; each file's theme and state match its name, and identical files for different states are checked one by one.
```

**How to tell it paid off:** the reviewer doesn't write "not assessed — no screenshots", and the coordinator doesn't keep a separate list of what was missing.
