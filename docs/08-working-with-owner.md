# 8. Working with the owner

The owner is the narrowest bottleneck. The goal: each turn takes them less than a minute.

## The coordinator's reply
- **A status block at the top of every reply that reports the state of the work**, right after the session name: a code block, one line per item — a short name (a branch, a batch, a round, a session) padded to a column, a mark and one short phrase in plain words; further lines of the same item are indented under the phrase. Marks: ✓ done or checked; ● going on or waiting — say for whom or what ("waiting for you (card xx000)"); ○ later, not started — with its condition ("after …"); ✗ didn't pass (REJECTED, fail); ! a risk or what the owner must know first. A line up to ~80 characters, hashes of 7 characters, no file paths (links go below the block). A reply without a state (a plain question, an explanation) has no block. Below it — details if needed and "Needed from the owner" as numbered decisions; a ● "waiting for you" line points to them. A longer comparison — a "what → decision" table.
- **File names as clickable links** (`computer:///D:/…` or whatever the client supports).
- **"Needed from the owner" — in plain words:** what to open, what to paste, where, what to click. If nothing is needed — say so.
- **Decisions come with a recommendation**, so the owner can answer with one word: "accepted". When there are many, number them, and the owner answers "1 yes 2 yes 3 explain".
- The model goes on the dashboard card. Texts for sessions go into cards; the reply only points to the card.
- Don't retell the work process and don't repeat what the owner already sees on the dashboard.
- If the owner corrected the coordinator, the correction goes where the mistake was (roadmap, report, a message to another coordinator), not just "noted" in the chat.
- **A diagram or a register from the owner's words** (a network map, ports, hosts): first one table of facts — what is known, from where, what is unknown — for the owner to confirm or complete as a whole; no guesses on the drawing, not even marked "?"; every corrected version goes to the owner right away.

## Explanations
- Through the owner's domain. For example, for a system administrator: processes, ports, permissions, services; for an accountant: ledgers and reconciliations — not classes and functions.
- A new term: term → what it is → an analogy → add to the glossary (without asking) and say in one line what was added.

## How a turn goes
- **No periodic polling.** The coordinator doesn't nudge the owner or wake itself up. A turn starts with "board", "done" or "pass … is done".
- **One text per session at a time.** New texts wait in cards with "when: after …".
- **Ideas the owner postpones go to a parking lot** (a roadmap section) with a condition for coming back.
- **Don't create extra documents.** Short replies. Ask for big files only when there's no way around it.

## What the owner decides
- What to work on, in what order and at what pace.
- Tasks, designs, plans, `NEEDS DECISION`, any exceptions to the rules.
- Starting sessions and picking the model.
- Merging to main.
- Live systems, infrastructure, backups, hardware, purchases (hosting, plans).
- Changes to protected files.

## The owner's situation vs. the product
Product decisions aren't tied to one owner's situation: the product will be used by different people with different networks and devices. If the owner answers "no" to "do you have X?", that removes the urgency, not the question itself for the product.
