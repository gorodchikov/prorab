# <YYYY-MM-DD> — <topic>

Session "<name>" (<session code>; <executor, model>). Task — `<path>`.

## Summary (5–7 lines — the only part the owner reads in full)
- What's done and in what state (branch, commit, review verdict).
- What isn't done and why.
- Risks (especially: losing access to a live system, a leaked secret).
- **Needed from the owner:** in plain words | nothing.
- **Read first:** <sections/files the coordinator should open first>.

## Details
<By task item. Facts with `path:line` links, measurements with numbers. Real addresses and keys — masked. Keep the main file short (target ~8 KB); long logs and tables — attachments, named here. If the pass stopped early: **where stopped** — exact step and next action.>

## Review
| Branch | Pre-review | ai-review | Second review |
|---|---|---|---|
| `<branch>` | N findings | r.1 REJECTED (2 blockers) → r.2 APPROVED <head sha> | <reviewer>: APPROVED, 0 blockers |

<Protective mechanism: table "event → expected → code path:line → test → checked on what (emulator / real system)". Rounds without ai-review: table "check change → mutant in the excluded window → caught how" and event counts by class.>

## Documents
- change registry §N — <status>; BUG-NNNN — <status>; spec updated: yes/no.

Model: <which>.
