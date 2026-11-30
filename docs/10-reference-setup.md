# 10. Reference setup: models, two VMs, two hosts, the workplace

This is one possible setup — the author's, as of 26 Nov 2026. It's an example, not a requirement: the roles from [01-roles-and-models.md](01-roles-and-models.md) can be filled by other tools ([12-environments.md](12-environments.md)). Model names and prices change. Everyone picks their own hardware — below is only what matters for the layout.

![An example of the author's workplace](10-workplace-example.svg)

## The author's environment at a glance
- **The coordinators** — Claude (Opus) chats in the Claude desktop app on the coordinator's VM, one chat per project; the dashboard runs there too.
- **The executor** — Devin; **the strong model** — Claude Code (Opus), each session in its own worktree; **ai-review** — `claude -p` on the subscription. All three work on the executors' VM, where the workspace and the central repository copies (`hub`) live.
- **The reviews** — ai-review on every diff; the second review — Gemini inside Devin; the independent one — Claude Fable. Models by role — the table below.
- **The server** — two Proxmox VE hosts; any VM moves between them live. Next to the two working VMs — the lab router VM (OpenWrt); the labs live in a separate VLAN.
- **The workplace** — the owner's Windows PC with two 4K screens, connected to both VMs by remote desktop (RDP); a MacBook goes straight to the second screen.

## Models and access
| Role | Model / product | Why this one | Access, who pays, limits |
|---|---|---|---|
| Coordinator | Claude Opus in a Claude app chat with the workspace attached | thinking, checking against the code, writing tasks, running the dashboard | Claude Max subscription; a 5-hour window and a weekly limit |
| Executor | Devin, SWE2 model | pattern-based code, tests, labs, review packs, merges; **runs labs on the host by itself** | Devin plan; SWE2 unlimited (at the time of writing) |
| Architect and escalations | Claude Code, Opus | mechanisms, security, races and rollbacks, the attempt after a REJECTED when the coordinator escalates | the same Max subscription and its limits |
| Exact edits | Claude Code, Sonnet | edits by instruction "file, place, what to change", a README from ready data | Max subscription |
| ai-review | `claude -p`, Opus, effort high | every diff, clean context, read only | Max subscription (or API credits, paid per token) |
| Second review | Gemini (inside Devin) | a model from another family catches different things | Devin's quota for paid models — a day and a week |
| **Critical review** | **Claude Fable** | branches where a mistake costs the most: security, money, data, irreversible operations, deployment. Works independently of Gemini and doesn't see its verdict | the shared weekly Max limit — burns it faster than other models, so only for what matters |

Claude's limits can reach the dashboard by themselves through the Claude Code status line, if the installed version passes them to it ([09-bootstrap.md](09-bootstrap.md), step 6); otherwise, and for Devin's quota, the owner types them in by hand.

**Price:** $120 a month plus tax (depends on the country); for the author, with tax — $138. That is Claude Max ($100) and Devin ($20).

**Spending reference points** — to plan the week:
- a busy day of the coordinator plus two Claude Code sessions — about 12 % of the Max week;
- three parallel Opus sessions burn a 5-hour window in about 4 hours;
- a Gemini pass on a ~1k-line delta — about 4 % of the weekly Devin quota;
- a full Fable pass on a ~4k-line branch — about 2 % of the week.

**Cheap start:** a Claude Pro subscription, the executor — Claude Code on Sonnet, ai-review via the subscription. The second review — any strong model from another family in its own chat, using the same `pack.md`. Same principles, it just costs more of the owner's time. The code and its ai-review are both Claude here, so their independence is only the clean context — keep the second review, from another family, for every branch with a high cost of error.

## Two VMs
- **The coordinator's VM** — the coordinators' chats (the Claude app) and the dashboard (`localhost:8787`). It sees the workspace over the network: the dashboard through a link to the share, the chats through a network drive mapped to a letter — the Claude app doesn't accept a network path or a link to one. Nothing else runs here: no code, no clones.
- **The executors' VM** — the workspace, the central repository copies (`hub`), the executor, Claude Code and ai-review. Project clones and worktrees are local to this VM; SSH keys lie only on the local disk of the VM that uses them. The test lock is local too: every session that runs tests is here.
- **Why this way:** the sessions that write and run code are kept apart from the owner's chats — isolated, and rolled back with a VM snapshot; the repositories are local clones, the exchange goes through `hub` and the signals folder, not through a shared code folder. The coordinator's VM can be off at night: the executors keep working.
- **The share** — from the executors' VM to the coordinator's VM only: the workspace for the dashboard and the chats. Access uses a separate non-admin account; the firewall of the executors' VM gets one rule: SMB only from the address of the coordinator's VM.
- **Honestly:** on one machine the folder layout doesn't forbid writing. An executor that sees the workspace can write into `coord/` or into the dashboard's inbox (a file there is a command); separate machines or OS accounts make it a wall, on one machine it stays a rule in the task ([06-safety.md](06-safety.md)). Moving the workspace to the executors' VM trades the share-as-a-wall for a task rule: the workspace with `coord/` and the dashboard's inbox lies next to the executors, who technically can write there. To get the wall back, run the executors under a separate OS account with no write right on `coord/` and the dashboard's inbox.
- **Who writes, who reads:** coordinators write tasks, messages and dashboard commands; executors write signals, reports and STATE and push branches to `hub`; the dashboard reads signals, quotas and the coordinators' output and runs the commands from its inbox.
- **A local central repository (`hub.git`)** — a bare git repository on the executors' VM, the `hub` remote for every working copy. The code stays on your own machines; GitHub isn't needed — the author pushes there only by hand, as the owner. Branches are pushed to `hub`, merges go into `hub/main`.
- **Guarding main of the central copy (optional, the owner's decision):** `python <prorab>/tools/hub-hook.py --install <hub.git>` writes a pre-receive hook into the bare repository and sets `receive.advertisePushOptions true` there (without it a push with `-o` is refused); `--print` shows the hook's text. Then `main` moves only forward and only with the push option `-o merge-tree=<the full sha of the tree of the branch head the merge text names>` — the commit pushed as `main` must have that tree — and is never deleted; other branches and tags pass — but the hook refuses a push as a whole: when `main` in it is refused, the other refs of the same push are not taken either. It guards against an accidental push, not against someone set on getting around it: the option proves nothing about a merge text — anyone can compute a tree's sha — and a central copy reached by a path or over SMB runs the hook on the machine that pushes, with that machine's git (Git for Windows brings its own sh), and that machine can skip it (`--receive-pack`, its own `core.hooksPath`, writing the ref directly); enforcement a pusher cannot skip needs the same bare repository served by its own git over ssh or http from the owner's machine (still the local hub, not an external hosting service). `--install` never overwrites someone else's `pre-receive` and refuses while `core.hooksPath` is set. Once the hook is in place, the merge text says so, and the executor pushes main with the option (docs/02, step 9).
- **Working copies:** each lane has its own — the executor in its own, each Claude Code session in its own worktree (`git worktree add`). Plus a permanent worktree on `hub/main` — that's where a fresh `ai-review.py` is run from, not a copy from an old branch.
- **If the tests run from two machines over a share** — one lock for everyone still holds, but check it: the `tests-lock.ps1` wrapper takes the directory atomically on a local disk; over SMB this depends on the server and the client's cache — check it once on your setup with `tools/check-lock-share.py --dir <a folder on the share made for the check>`: it races `mkdir` from several processes (and, run the same line on both machines with `--machines 2 --tag NAME --start-at HH:MM:SS` (UTC; the tag is the same on both), from two machines) and runs the real wrapper in parallel; exactly one winner each time means PASS. Only the two-machine run checks the real case — processes of one machine go through the same SMB client — and it needs the clocks of the machines in sync (NTP); each machine measures its clock against the share's own file times, and the check prints how many rounds were a real race and warns when there were few, when the clocks differ or when one machine won none of the rounds. Run it twice: both machines through the share (a UNC path), and the real mix — the machine that holds the share through its local path, the other one through SMB. Before the run sync the clocks on both machines (`w32tm /resync /force` as an administrator on Windows). If the share is open only to the share account, the owner's account on the machine that holds the share may be refused on its own UNC path: connect as that account for the run (`net use \\127.0.0.1\<share> /user:<host>\<account> *`) and disconnect after (`net use \\127.0.0.1\<share> /delete`). Take a daytime window with no executor sessions running: their tests distort the timings.

## Tokens and keys
- **The executor's hypervisor API token** — for the `labs` pool only (below); it doesn't see the working VMs.
- **SSH keys** — only on the local disk of the VM that uses them, never on the share and never in the workspace.
- **ai-review** — the Claude Code sign-in on the executors' VM (subscription) or an API key in `.secrets/`, outside every repository; documents hold only the path.
- **GitHub** — no agent has a token: publishing is the owner's step.

## Two hosts, moving VMs live
- **Two hypervisors** (Proxmox VE). Any VM — the coordinator's, the executors', the lab router — moves between them live, without stopping: one host can be serviced while the work goes on.
- **At night the executors' VM runs on the always-on host**, so the work goes on while the coordinator's VM is off.

## The workplace
- **The owner's computer** (Windows) connects by RDP to both VMs and shows them on two 4K screens. Each screen holds one RDP window split in half:
  - screen 1 (HDMI) — the coordinator's VM: the coordinator's chat and the dashboard;
  - screen 2 (DisplayPort) — the executors' VM: the executor and Claude Code.
- **A MacBook** (M-series) is connected straight to screen 2 (USB-C), not through RDP. The interfaces are the author's; any will do.
- Browser tabs — in a vertical side panel; a dark theme (the screens are OLED).

## A host for labs (example: Proxmox)
Why: the executor on a cheap model creates VMs, runs labs and cleans up after itself — without the owner. The agent's time is cheaper than the owner's.
- **A hypervisor on a separate machine** (here — Proxmox VE). One node is enough; the author has two, and the VMs move between them live (above).
- **Pools and permissions:** the working VMs (the coordinator's, the executors', the router) are separate; labs and templates live in the `labs` pool. The executor has an API token **for the `labs` pool only**: clone, start, snapshot, delete. The token doesn't see the working VMs — by design. Pin the hypervisor's certificate fingerprint on the agent's side; don't disable verification.
- **The lab network:** a separate bridge or VLAN, isolated from the home or office network. Between the labs and everything else — a **router VM** (for example OpenWrt): it lets only the two working VMs into the labs (an address list), controls internet access and can simulate a bad network.
- **Internet access:** package repositories, model APIs and git hosting must be reachable from the labs. If the network needs a gateway or a proxy for that, set it up on the lab router or a shared gateway, not on a working VM. Plus a separate lab with direct access for measurements from the local network.
- **Templates:** clean OSes — the oldest and the newest supported release of each platform; with the agent's key (cloud-init). The agent makes linked clones.
- **VM id ranges:** each executor session and each project has its own range (for example 200–209 and 210–219); check taken ids via the API (`/cluster/resources`) before creating; an id is taken — stop and ask the coordinator. If the hosts are run by an infrastructure coordinator (docs/01), the ranges come from its register, by letter. After the lab — power off or delete.
- **Nested virtualization** on the host is on — labs with emulators (Android etc.) use CPU type `host`.
- **Storage:** fast disks for labs and templates; space for the working VMs reserved separately so labs can't eat it. The agent checks free space itself via the API (`avail`); conclusions — from the numbers only.
- **Backups:** working VMs and templates — to external storage; labs are disposable and aren't backed up.
- **Read access to the host for the agent** (`Sys.Audit`) — so it can see memory and load before starting a big batch of labs.
- **A note for agents** in the workspace describes the lab host's role and use: pools, ranges, templates, what's allowed and what isn't, how to check resources. Update it with every host change.

## If the product isn't server-side
For the web, a "lab" is a staging environment and a browser matrix; for mobile — emulators on the same host (nested virtualization) and a couple of real devices; for desktop — clean VMs with different OSes. Same principle: disposable, isolated, the executor brings it up and tears it down by itself.
