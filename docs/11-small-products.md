# 11. A small product without a build

For a static site and similar small products (pages and assets, no server side, no labs) the full branch path costs more than the work itself. For them the method allows a lighter mode. The owner's decision: **"yes, but narrowly"** — only for products that meet all the conditions below. Everything else follows the full path.

## When the mode applies
All of these at once:
- static pages and assets; no build step that changes behaviour (stamping cache marks is not one); no server-side code, database, accounts or secrets in the product's files;
- a change is visible by opening the page, and a mistake is cheap: it is undone by redeploying the previous version;
- one coordinator works in the product's files (its folder or repository) — a shared workspace repository where other coordinators also write doesn't count against it, as long as the commits of this mode touch only the product's folder (before every commit `git status` shows nothing outside it — someone else's uncommitted work there is a stop: don't commit what's not yours; before the push `git pull --ff-only` and `git diff --name-only @{u}..HEAD` shows only the product's folder; if the pull doesn't go through (own commits while the remote branch moved) — check `git status` is clean, then `git rebase @{u}` (a conflict — `git rebase --abort`, then stop and ask the owner), then `git status` and `git diff --name-only @{u}..HEAD` again; never force-push; `@{u}` here is the hub, the local central copy — publishing to an external hosting service stays the owner's, like the deploy); there is no executor and no lab matrix.

If one condition stops being true (a form handler, a build pipeline, a back end), the product leaves the mode and follows the full path from that change on. Write the mode and the date in `AGENTS.md` ("Mode: small product, docs/11") — or, if the product has no `AGENTS.md` (no executor: only the coordinator reads its rules), in one fixed file outside the product's folder, such as the coordinator's status file `coord/status/<project>.md` (not in the README: a deploy may publish it with the pages, and the public text rules below can name what must not be named; a handoff only copies the line from there — it is rewritten every day); the switch itself is the owner's decision, and where there is an `AGENTS.md`, that one word is the "direct instruction" it requires for the protected files. If the product has an `AGENTS.md`, in the same edit replace the rules that contradict the mode with the mode's rules (small commits straight to main, the checks below instead of review):
- in `AGENTS.md`: "never push or commit to main on your own", "main only by the merge text" (in the hub sentence of the signal section: here the coordinator pushes main to the hub itself), "review is mandatory for every diff" and "the last step of every task — `git diff --name-only main...HEAD` must list `docs/backlog.md`" (always empty when committing to main);
- in `CLAUDE.md`: "before merging to main — a review of every diff" and the IMPORTANT note for a diff without a `docs/backlog.md` entry — both are scoped to reviewing a diff, which this mode does not have, so they contradict it (and the note would fire on every straight-to-main commit the moment a review did run).

The CI check of `docs/backlog.md` runs on pull requests only, so in this mode it never fires: keep it for the day the product leaves the mode (or drop it if the repository sees no pull requests at all).

## What changes
| Full path | In this mode |
|---|---|
| The coordinator writes no code | The coordinator edits the pages themselves: texts, markup, styles |
| Branch → ai-review → merge on the owner's word | Small commits straight to main, **after the checks below**. The gate before the world sees a change is the owner's deploy: nothing goes live without his word |
| Lab after review | A live check after the deploy |

What does **not** change: the hygiene and the prohibitions (docs/06) — gitleaks on commit (a coordinator that works through a bridge without a command line can't run it on the owner's machine: it runs gitleaks over the copy of the files in its own container before writing them back, and whoever commits must have the gitleaks hook installed — `tools/install-hooks.py`), no secrets, no real addresses of infrastructure in shared files, no internal words in public texts; the rules for live systems; the coordinator's duties (docs/03). The sections on tests, review, labs and merge (docs/02, docs/07 except its rule on other sessions' processes, the reviewer's prompt) don't apply to this mode; the release letter marks such items "doesn't concern small products (docs/11)".

## Checks instead of review
Before asking the owner to deploy:
1. **Edit the sources only** — the page generator and the stylesheet, if there are any; built files are not touched by hand.
2. **Texts by the rules** — see "Public texts" below.
3. **Rebuild with cache marks** — the version mark (`?v=<hash>`) is changed on every file that is cached for a long time — styles, scripts, icons, fonts — otherwise visitors keep seeing the old ones.
4. **A layout script** for a bilingual page — the project's own, the method ships none: in a headless browser it compares the width and height of each block of the page in the two languages and lists the blocks that differ; switching the language changes the size of no block, discrepancies 0.
5. **Layout screenshots** of the changed pages: light and dark theme, tablet, phone. Taken by whoever has a browser: the coordinator or the owner; then looked at with eyes. For a page that many people will see, an optional look from a model of another family (docs/07, "An independent UI review").
6. **Strict CSP still matches the page** — own files only; no inline script, no `style` attributes, no external fonts, images or counters. A new resource — the CSP is edited first, then the resource is added.
7. **The link preview image** is rebuilt if the title changed. Binary files are not re-uploaded without need.
8. **SEO basics are in place:** `canonical`, `hreflang`, `sitemap.xml`, `robots.txt` with a `Sitemap:` line.
9. **The deploy is started by the owner**, with his script; the hosting key lives only in environment variables.

After the deploy:
10. **The live page matches the sources:** the version marks on styles, scripts and icons are the same as in the sources, the texts are in place.
11. **Codes, redirects and DNS — by commands on the owner's machine** (`curl -sI`, `Resolve-DnsName`). That includes: every extra domain, and `www`, answers 301 to the main address. The coordinator gives the ready lines (docs/03).
12. **The hosting may insert its own scripts** into the page (for example, a mail-address protection). When checking "only our scripts", that is not our edit.
13. **Mail on the domains.** On a domain with mail forwarding, the SPF and DKIM records are set by the mail service; "records for a domain without mail" are not added there — a second SPF record breaks the check. DMARC is separate, by the owner's decision. A domain with no mail at all gets the records that forbid sending from it: TXT `@` `v=spf1 -all`, TXT `*._domainkey` `v=DKIM1; p=`, TXT `_dmarc` `v=DMARC1; p=reject; sp=reject; adkim=s; aspf=s`, and a null MX `MX 0 .` (RFC 7505), so that senders don't try to deliver to the A record. When forwarding is turned on later, this set is replaced by the mail service's records.

## Public texts
The main risk of such a product is not code but words. The project keeps a section "Public text rules" with four groups — in its `AGENTS.md`, or where the mode is written (an open repository keeps it in the project's rules file in the workspace, `agents/<project-slug>-rules.md`, never in the repository's `AGENTS.md`: the section may name the very things that must not be named):
- **Words** — which words about the product are forbidden, which claims can't be made;
- **Dates** — no promised dates or timelines;
- **Names and anonymity** — no personal information; who and what may be named;
- **The audience's country** — the legal risks of the countries where the readers live: what can't be said or offered there.

Any text change is checked against the section before the deploy. If a violation is found after publication, the fix goes first and the rule is added after. Internal words (the categories of docs/06) never get into public texts.

### A sample of the rules
A sample to adapt. Take what fits; every item is a decision of the project's owner, not a requirement of the method.

**Words**
- Every product has an approved public name; it is written exactly so, with its capitals and spaces.
- The owner keeps a list of words that are forbidden in public texts, each with the neutral wording to use instead. The list is the owner's, per product; it grows when a violation is found.
- Describe what the user gets, not what the product is up against: no text built around a threat or an adversary. A reliability feature is "keeps working when one part fails".
- Promise only what the first version will have. Platforms that are not in it are "planned". A component that is certainly not in 1.0 is not mentioned at all.
- The owner pins the headline feature of the product; it can't be dropped from the text.

**Dates**
- No dates, months or holidays ("by the New Year", "in December"). Only "Soon", "Closed test — soon", "Soon on <platform>".
- A badge "Soon on <platform>" becomes a link only on the signal that it is published.

**Names and anonymity**
- No personal data on the site. The owner acts under the project's name, the same one in the "©" line.
- One public mail address for contact; mail is forwarded to the owner. A second channel is a private messenger channel with entry by request.
- External services tied to the site (search-engine consoles and the like) — only through the project's accounts. The owner's personal account with a real name or phone is not tied to the site.
- No analytics or counters: it is a matter of both privacy and CSP. If the owner wants them, that is his separate decision.
- Indexing is open, since there is no personal data on the site. Whether to ask a web archive to exclude the site is the owner's decision.

**The audience's country**
- Before publication, check the laws and the platforms' rules on advertising that apply where the readers live. The coordinator gives the facts with links; the decision and the risk stay with the owner. Once decided, the topic is not raised again without a new reason.
- A bilingual site: the audience's language by default and a second one. The meaning of the texts is the same in both; edits go into both at once.

## The owner's part: external panels
DNS, mail, search-engine consoles, the hosting panel — only the owner can act there. The coordinator gives a card "Needed from you" with the ready values (record type, name, value, where to click), what should be seen afterwards and the command that checks it. These cards work well; keep them.
