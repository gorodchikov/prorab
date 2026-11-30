# Prorab glossary

Short, with an analogy.

| Term | What it is | Analogy |
|---|---|---|
| **Branch** | A separate line of changes in the repository that doesn't touch main | A test copy of a config next to the production one |
| **main** | The main branch; the product is built from it | The production config |
| **Diff** | The line-by-line difference between a branch and main | `diff -u old.conf new.conf` |
| **Commit** | A saved step of changes with a description | A snapshot with a label |
| **Merge** | Bringing a branch's changes into main | Applying a tested config to production |
| **Rebase** | Replaying a branch's changes on top of a fresh main | Re-applying your patch to a new package version |
| **worktree** | A second working copy of the same repository in another folder | A second directory on the same git, with its own branch |
| **Review** | An independent check of a diff | A second admin looks at the changes before they're applied |
| **Round** | One ai-review run | One "check → fix" iteration |
| **Verdict** | The review result: `[APPROVED]` or `[REJECTED]` | "Safe to apply" / "not safe" |
| **Blocker** | A finding that must be fixed before merge | A rule that would lock everyone out of the system |
| **Note** | A non-blocking finding; goes to the report, and the coordinator carries it into the backlog | "Would be nice to rename" |
| **Pre-review** | A quick free check by a subagent before a round | Checking a config yourself before applying it |
| **Escalation** | Handing a stuck branch to the strong model | Calling the senior engineer |
| **STATE file** | The handoff file of a task between sessions | A shift log |
| **Signal** | A file in `agents/outbox` saying "task finished" | An exit code + a log message |
| **Dashboard** | A local page with cards, sessions and branches | A monitoring dashboard |
| **Card** | "Needed from the owner": a text for a session or a decision | A ticket for the owner |
| **NEEDS DECISION** | Stop and ask the owner | Escalation to the duty manager |
| **backlog** | The registry of changes and deferred notes | The task list for a maintenance window |
| **Regression test** | A test that failed before the fix and passes after | A check that an old incident won't repeat |
| **Weakened check** | A test "fixed" by fitting it to the actual result | Muting an alert instead of fixing the cause |
| **Suite** | A set of tests run as a whole | A batch of monitoring checks |
| **Test lock** | Protection against parallel runs on one machine | `flock` on a backup script |
| **Lab** | A disposable VM for testing on a clean system | A staging bench before rollout |
| **Idempotency** | Running it again breaks or duplicates nothing | `ensure present` in Ansible |
| **Reversibility** | What a deployment changes, a rollback restores | A snapshot before a change |
| **Designed code** | Code where a mechanism has to be invented, not a pattern repeated | A new network layout, not one more VLAN from a template |
| **Mechanics** | Work without semantic decisions: rebase, push, packs, cleanup | Routine operations by the runbook |
