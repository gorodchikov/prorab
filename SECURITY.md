# Security policy

**English** · [Русский](ru/SECURITY.md)

## Reporting a vulnerability
Please don't open a public issue. Report it privately through GitHub: the repository's **Security** tab → **Report a vulnerability**. Only the maintainer sees the report.

Include what you can:
- what the problem is and where — the file, the command or the dashboard page, and the Prorab version (the Version line in the skill or the release tag);
- how to reproduce it;
- what an attacker gets.

Don't paste real secrets, keys or addresses. If one of your own secrets is involved, rotate it first.

## What counts
Prorab is a method plus local tools, so a vulnerability here is mostly one of these:
- the dashboard (a local web server) doing something for a page or a machine that shouldn't reach it — commands, files, data;
- a tool (`new-project.py`, `ai-review.py`, `install-hooks.py`, `check-internal-words.py`, the hooks) writing or reading outside what it says, or running something it shouldn't;
- a secret reaching a repository, a review prompt or a report despite the hooks and checks;
- the gitleaks download or its sha256 check being bypassed;
- ai-review breaking out of read-only, or the reviewer being steered by text inside the diff;
- a rule or template that would lead an agent to leak secrets, skip review or merge without the owner's word.

Not here: vulnerabilities of the AI products and agents themselves, of gitleaks or of git — report them to their makers.

## What happens next
- You get an answer within a week (reports are read at least every Friday).
- A confirmed problem is fixed in the next release or sooner; until then the report stays private.
- The fix's release notes credit you, if you want that.

## Supported versions
Only the latest release gets fixes.
