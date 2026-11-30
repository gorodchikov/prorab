# <Project> coordinator handoff — <YYYY-MM-DD HH:MM>

For the new coordinator chat (previous: <date> → <date>). Read first; the previous one — `<path>`.
**Folders for the new chat:** `<workspace>` (+ what else to attach). `<what not to attach — e.g. a repository root with .secrets>`.

## Role and way of working
- The coordinator reviews agent passes, writes tasks and "Coordinator, date — …" sections in STATE files, runs the dashboard and gives the owner ready texts as cards. Doesn't write code, doesn't run labs or builds.
- Loop: the owner writes "board" / "done" → the coordinator reads signals and reports → decisions → cards. No periodic polling.
- The owner's preferences: <links to files, visual status, "Needed from the owner" in plain words, the model on the card, one text at a time, "Session name: …">.

## Dashboard
- Where it is, how to read (`data/digest.md` — the board summary; `data/state.json` only when the summary isn't enough), how to write (`inbox/<YYYYMMDD-HHMMSS UTC>-<project>-<what>.json`). Last ids: card <..>, session <..>.

## Budget (as of the date)
- <subscription limits, quotas, credits, resets>.

## main = `<sha>`. Merged in the period
- <branch — §N — sha>.

## Sessions now
- <executor: session — task — state — what it waits for>.

## Waiting for the owner
- <cards and decisions>.

## Decisions of the period
- <decision — date — where recorded>.

## Queue
<A → B → C; what comes after the limits reset>.

## Facts the queue rests on
- <a fact about the environment or the owner's habits that the queue depends on — who said it, date>.
(The new chat's first turn lists these facts to the owner in one line — "still true?" — before proposing any order of work.)

## Feedback for Prorab
- Sent to the method's keeper: <files> / nothing new.

## Forbidden (in force)
- Projects led by other coordinators — read only; changes and findings go as a message in `coord/to-<sibling-project>/`.
- <the project's other prohibitions as a list>.
