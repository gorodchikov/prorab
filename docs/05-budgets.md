# 5. Budgets and limits

Models cost money and limits, and almost everything can be arranged so that the expensive part is spent only where it's needed. The project's lineup is in `agents/model-budget.md`. Every decision there carries a date, and so do spending snapshots.

## What is usually limited
| Resource | Who spends it | How it's limited |
|---|---|---|
| Subscription (e.g. Claude Max) | the coordinator, Claude Code sessions, ai-review via subscription, independent review | a 5-hour window + a week, shared by everyone |
| API credits | ai-review with a key | a monthly organization cap; when they run out — the subscription path |
| The executor's quota for paid models | the second review inside the executor | day + week |
| The executor on a free model | all pattern-based code | unlimited, but capped on concurrent sessions |

## Rules
1. **Mechanics — only the executor** on the free model.
2. **The strong model — only where thinking is needed:** designs, security, races and rollbacks, escalations.
3. **Review doesn't chase nits.** After `[APPROVED]` notes go to the report; the coordinator carries them into the backlog with the next task. A new round — only for a blocker. At most 3 rounds per coordinator text.
4. **Subagent pre-review** before every round: it's free and removes the obvious.
5. **Call review on a finished diff:** tests green at least once. Before the next round, fix all blockers and answer every note (fixed within the task, or a proposal in the report).
6. **At most 2–3 parallel strong-model sessions**: three of them burn a 5-hour window in about 4 hours.
7. **Before a second-review pass** the owner names the remaining quota and the coordinator compares it with the pack size. A pack over ~300 KB goes in parts, with a quota check between parts. A big pass that the remaining quota can't cover moves to next week instead of being cut off.
8. **Repeat second-review passes — only on the delta**, with a narrow focus in `pack.md`.
9. **Test runs:** intermediate — ×2, ×3 — only on the last commit before merge.
10. **Never buy extra limits.** Models that must not receive the project's code are listed in `model-budget.md`.

## Saving mode
**Quotas:** the Claude Max limits can fill in on the dashboard by themselves — if Claude Code passes them to its status line (`rate_limits` in its input; not every version and way of signing in does, so check once that `agents/quota/max.json` appears): `tools/statusline-quota.js` (the Claude Code status line) writes the 5-hour and week percentages into `agents/quota/max.json`, and the dashboard server copies them into `meta/quota-max`. They are fresh only while some Claude Code session is running; the page marks a window whose reset time has passed as stale, and the owner can type a number from Settings → Usage at any time (the later entry wins). The status line carries no separate weekly window of a single model (for example Fable), so that number stays manual, and so does the second-review quota: it has no readable source, the owner types it after each pass. The coordinator only reads the quotas (from `data/digest.md`) and never changes them.

The coordinator watches the subscription week:
| Week | What we do |
|---|---|
| normal pace | the rules above |
| ≥ ~75 % with several days left | new strong-model sessions wait for the reset; non-urgent work waits |
| ≥ ~85 % | running sessions finish the current step up to a commit and stop |
| ≥ ~97 % | what's left goes to the coordinator (its chat uses the same limit) |

Saving mode is switched on and off by a dated section in `model-budget.md`. The rules change during the week depending on how the limit is being spent.

## Calibration
Record what typical work costs: "a second-review pass on a ~1k-line delta — +4 % of the weekly quota"; "a full independent review of a ~4k-line branch — ~2 % of the week"; "a busy coordinator day + 2 sessions — ~12 % of the week". The week's queue is planned from these numbers.

## When something runs out
- **API credits ran out** → ai-review via subscription (`--backend sub`, without `--bare`). The round rules get stricter, because it's the same limit the coordinator uses.
- **Second-review quota ran out** → branches wait for the reset. For code outside the product the independent model can take the second reviewer's role.
- **The subscription week is running out** → saving mode (table above); the executor on the free model keeps doing mechanics.
