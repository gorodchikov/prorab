#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Local dashboard (Prorab) — server. Standard library only, Python 3.8+.

data/state.json  — dashboard state; only this server writes it.
inbox/*.json     — coordinator writes {"ops": [...]}: applied in name order,
                   then moved to inbox/done/ together with <name>.result.json.
inbox/*.txt      — the same in short commands (see README): one line per command, the last line is "end".
data/digest.md   — a short summary of the board; the coordinator reads it instead of state.json.
POST /api/ops    — clicks on the page, same operation format.
../agents/outbox — agent signals (or --outbox / PULT_OUTBOX): a session in state busy with a signal field
                   (a file name or its prefix) goes to review when the file
                   appears or changes after its since.

Operations (like a cloud document store): set | merge | update | delete — with path
"collection/id"; add — with collection (the server assigns the id). An optional
ifVersion is checked against the document's _v field. A batch applies entirely or not at all.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import ipaddress
import json
import math
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
STATE_FILE = DATA / "state.json"
STATE_BAK = DATA / "state.json.bak"
ARCHIVE_FILE = DATA / "archive.jsonl"
INBOX = ROOT / "inbox"
DONE = INBOX / "done"
OUTBOX = Path(os.environ.get("PULT_OUTBOX") or (ROOT.parent / "agents" / "outbox"))
COORD = Path(os.environ.get("PULT_COORD") or (ROOT.parent / "coord"))
# workspace root: the page completes relative paths from card texts to full ones against it
WORKDIR = Path(os.environ.get("PULT_WORKDIR") or ROOT.parent)
LOG_FILE = ROOT / "server.log"
INDEX = ROOT / "index.html"
SELF = Path(__file__).resolve()   # server.py itself: newer than the running one — a "restart" tile on the page
DIGEST_FILE = DATA / "digest.md"
QUOTA_MAX_FILE = Path(os.environ.get("PULT_QUOTA_MAX") or (ROOT.parent / "agents" / "quota" / "max.json"))
QUOTA_OUT_ENV = os.environ.get("PULT_QUOTA_OUT")   # the quota file for agents; by default pult.json next to max.json

KEEP_LOG = 60            # journal entries in state.json
KEEP_BRIEFS = 10         # coordinator briefs
KEEP_DONE_ASKS = 15      # done cards; older ones go to data/archive.jsonl
DONE_RECENT_S = 24 * 3600   # in the summary — done within a day (id and time), so coordinators do not ask for what is done
DONE_RECENT_MAX = 12
DONE_ASKS_MIN_H = 48     # a done card younger than this does not go to the archive: the coordinator still writes checked and paste about it
DONE_ASKS_MAX = 200      # safety cap together with the 48 h rule: a peak day closes 50-60 cards, 48 h ≈ 120
SIGNAL_LOOKBACK_S = 24 * 3600   # the signal boundary reaches back at most a day before "Sent" (see _since_text)
KEEP_ARCHIVED_AGENTS = 40  # sessions with archived: true (free ones) on the page; older ones go to data/archive.jsonl
KEEP_INBOX_NAMES = 300   # names of processed inbox files (repeat protection)
DONE_TTL_DAYS = 14       # how long to keep inbox/done
SIGNAL_WINDOW_H = 48     # which outbox signals to show on the page
MAX_BODY = 1_000_000
QUOTA_MAX_BODY = 2048       # the report of the script from the limits page — a dozen short fields; bigger — not it

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
OPS = ("set", "merge", "update", "delete", "add")

lock = threading.RLock()     # RLock on purpose: apply_ops re-enters under lock from check_quota_file and apply_quota
state: dict = {}
_state_file_damaged = False   # state.json was unreadable at start: until it is rewritten it must not overwrite the good .bak
stop_event = threading.Event()


class Conflict(Exception):
    """ifVersion did not match."""


# ---------- time and journal ----------

def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def iso_from_ts(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_iso(value):
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def log(msg: str) -> None:
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1_000_000:
            os.replace(LOG_FILE, LOG_FILE.with_suffix(".log.1"))
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
    except OSError:
        pass


# ---------- state ----------

# JSON from external sources (page, inbox, files): NaN, Infinity and 1e999 are rejected — otherwise /api/state stops being JSON
def _no_const(name):
    raise ValueError(f"{name} is not allowed in JSON")


def _finite_float(text):
    v = float(text)
    if not math.isfinite(v):
        raise ValueError(f"number out of range: {text}")
    return v


def json_loads(text):
    return json.loads(text, parse_constant=_no_const, parse_float=_finite_float)


def _read_state_file(path) -> dict:
    with open(path, encoding="utf-8-sig") as f:
        s = json_loads(f.read())
    if not isinstance(s, dict):
        raise ValueError("the top level is not an object")
    return s


def load_state() -> dict:
    global _state_file_damaged
    s = {}
    if STATE_FILE.exists() or STATE_BAK.exists():
        try:
            s = _read_state_file(STATE_FILE)
        except (OSError, ValueError) as e:       # a damaged file (power loss, manual edit): start from the last copy
            log(f"load_state: {STATE_FILE.name} unreadable ({e})")
            try:
                s = _read_state_file(STATE_BAK)
            except (OSError, ValueError) as e2:
                msg = "state.json is corrupt (%s), and state.json.bak did not help (%s). Fix or remove the files in %s and start again." % (e, e2, DATA)
                log(msg)
                raise SystemExit(msg)
            try:
                shutil.copyfile(STATE_FILE, DATA / "state.json.damaged")
            except OSError:
                pass
            _state_file_damaged = True
            log("load_state: started from state.json.bak (the damaged file is kept as state.json.damaged)")
    s.setdefault("version", 0)
    s.setdefault("updated", None)
    s.setdefault("docs", {})
    if isinstance(s.get("docs"), dict):            # cards of an older state get their age key once, at load —
        for a in (s["docs"].get("asks") or {}).values():     # a later first write would move an old card behind new ones
            if isinstance(a, dict) and not a.get("created_at"):
                a["created_at"] = s.get("updated") or utc_now()
    s.setdefault("inbox_done", [])
    s.setdefault("inbox_last", None)
    return s


def save_state() -> None:
    global _state_file_damaged
    state["updated"] = utc_now()
    tmp = STATE_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    try:
        if STATE_FILE.exists() and not _state_file_damaged:   # the previous good file stays as the fallback copy (never a damaged one)
            bak_tmp = STATE_BAK.with_suffix(".tmp")
            shutil.copyfile(STATE_FILE, bak_tmp)
            os.replace(bak_tmp, STATE_BAK)
    except OSError as e:
        log(f"save_state: no backup copy: {e}")
    for _ in range(50):
        try:
            os.replace(tmp, STATE_FILE)
            _state_file_damaged = False
            return
        except PermissionError:   # the file is briefly busy with another process (sync bridge, antivirus)
            time.sleep(0.1)
    log("save_state: could not replace state.json")


_archived_asks = None      # lazy {id: summary} view of archive.jsonl — see archived_ask


def _ask_summary(doc) -> dict:
    """What a condition on an archived card reads (see after_state): done, checked_at and the last text with a signal."""
    doc = doc if isinstance(doc, dict) else {}
    sp = [p for p in (doc.get("pastes") if isinstance(doc.get("pastes"), list) else []) if isinstance(p, dict) and p.get("signal")][-1:]
    keep = ("signal", "sent_at", "sig_file", "sig_at", "sig_status", "sig_review")
    return {"done": bool(doc.get("done")), "checked_at": doc.get("checked_at"),
            "pastes": [{k: p[k] for k in keep if k in p} for p in sp]}


def archive(kind: str, doc_id: str, doc: dict) -> None:
    try:
        with open(ARCHIVE_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps({"at": utc_now(), "kind": kind, "id": doc_id, "doc": doc}, ensure_ascii=False) + "\n")
    except OSError as e:
        log(f"archive: {e}")
    if kind == "asks" and isinstance(_archived_asks, dict):
        _archived_asks[doc_id] = _ask_summary(doc)


def archived_ask(rid: str):
    """The summary of asks/<rid> in the archive (see _ask_summary), or None when the card is not archived. A condition
    card that left for the archive is judged by what it left with, and what it still waits for will never come — see
    after_state. The file is read once, under the lock (archive() appends under it too): the view is built in a local
    dict and published with one assignment."""
    global _archived_asks
    if _archived_asks is None:
        with lock:
            if _archived_asks is None:
                view = {}
                try:
                    for ln in ARCHIVE_FILE.read_text(encoding="utf-8").splitlines():
                        try:
                            e = json.loads(ln)
                        except ValueError:
                            continue
                        if isinstance(e, dict) and e.get("kind") == "asks" and e.get("id"):
                            view[e["id"]] = _ask_summary(e.get("doc"))
                except OSError:
                    pass
                _archived_asks = view
    return _archived_asks.get(rid)


def archived_doc(kind: str, doc_id: str):
    """The newest archived copy of a document, or None."""
    found = None
    try:
        with open(ARCHIVE_FILE, encoding="utf-8") as f:
            for line in f:
                if f'"id": "{doc_id}"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if rec.get("kind") == kind and rec.get("id") == doc_id and isinstance(rec.get("doc"), dict):
                    found = rec["doc"]
    except OSError:
        pass
    return found


def archived_refs(docs: dict) -> dict:
    """The archived cards the open cards' after= point to — /api/state hands them to the page, which judges them the
    same way (not the whole archive)."""
    asks = docs.get("asks", {})
    out = {}
    for a in asks.values():
        if isinstance(a, dict) and not a.get("done"):
            for rid, _ in after_list(a):
                if rid not in asks and rid not in out and archived_ask(rid) is not None:
                    out[rid] = archived_ask(rid)
    return out


def trim(docs: dict) -> None:
    lg = docs.get("log", {})
    if len(lg) > KEEP_LOG:
        for k in sorted(lg, key=lambda k: str(lg[k].get("ts", "")))[: len(lg) - KEEP_LOG]:
            lg.pop(k)
    br = docs.get("briefs", {})
    if len(br) > KEEP_BRIEFS:
        newest = {}                 # the page always shows the latest brief of each project — it is not cut even if another project writes more often
        for k, v in br.items():
            if k[:1] not in newest or str(v.get("ts", "")) > str(br[newest[k[:1]]].get("ts", "")):
                newest[k[:1]] = k
        keep, extra = set(newest.values()), len(br) - KEEP_BRIEFS
        for k in sorted(br, key=lambda k: str(br[k].get("ts", ""))):
            if extra <= 0:
                break
            if k not in keep:
                archive("briefs", k, br.pop(k))
                extra -= 1
    asks = docs.get("asks", {})
    done = sorted((k for k, v in asks.items() if v.get("done")), key=lambda k: str(asks[k].get("done_at") or ""), reverse=True)
    if len(done) > KEEP_DONE_ASKS:
        cutoff = time.time() - DONE_ASKS_MIN_H * 3600
        for i, k in enumerate(done[KEEP_DONE_ASKS:], KEEP_DONE_ASKS + 1):
            t = parse_iso(asks[k].get("done_at"))
            if t is not None and t >= cutoff and i <= DONE_ASKS_MAX:
                continue    # done less than DONE_ASKS_MIN_H ago — the coordinator still writes on the card
            archive("asks", k, asks.pop(k))
    agents = docs.get("agents", {})
    arch = [k for k, v in agents.items() if is_archived(v)]
    if len(arch) > KEEP_ARCHIVED_AGENTS:
        for k in sorted(arch, key=lambda k: str(agents[k].get("archived_at") or ""))[: len(arch) - KEEP_ARCHIVED_AGENTS]:
            archive("agents", k, agents.pop(k))


def split_path(path) -> tuple:
    parts = str(path or "").strip("/").split("/")
    if len(parts) != 2 or not all(NAME_RE.match(p) for p in parts):
        raise ValueError(f"bad path: {path!r}")
    return parts[0], parts[1]


def apply_ops(ops, source: str, before_save=None, defer_write=False) -> list:
    if not isinstance(ops, list) or not ops:
        raise ValueError("ops must be a non-empty list")
    with lock:
        work = copy.deepcopy(state["docs"])
        results = []
        page_sent: list = []    # "Sent" from the page: the server decides the session state after the whole batch
        pre_agents = copy.deepcopy(work.get("agents", {}))   # a snapshot before the batch: an op of an old page must not spoil since/task
        for op in ops:
            if not isinstance(op, dict):
                raise ValueError("an operation must be an object")
            kind = op.get("op")
            if kind not in OPS:
                raise ValueError(f"unknown operation: {kind!r}")
            if kind == "add":
                col = str(op.get("collection") or "")
                if not NAME_RE.match(col):
                    raise ValueError(f"bad collection: {col!r}")
                doc_id = f"{int(time.time() * 1000):x}{uuid.uuid4().hex[:4]}"
            else:
                col, doc_id = split_path(op.get("path"))
            path = f"{col}/{doc_id}"
            coll = work.setdefault(col, {})
            cur = coll.get(doc_id)
            cur_v = (cur or {}).get("_v", 0)
            if op.get("ifVersion") is not None and op["ifVersion"] != cur_v:
                raise Conflict(f"{path}: version {cur_v}, expected {op['ifVersion']}")
            if kind == "delete":
                coll.pop(doc_id, None)
                results.append({"path": path, "deleted": True})
                continue
            if kind == "update" and cur is None:
                raise ValueError(f"{path}: no such document")
            data = op.get("data") or {}
            if not isinstance(data, dict):
                raise ValueError(f"{path}: data must be an object")
            new = {} if kind in ("set", "add") else dict(cur or {})
            for k, v in data.items():
                if k == "_v":
                    continue
                if isinstance(v, dict) and v.get("__delete__") is True:
                    new.pop(k, None)
                else:
                    # quota marks from the manual form run on browser time — the future is cut down to the server,
                    # otherwise fast clocks would block the window for the script and max.json
                    if path in ("meta/quota", "meta/quota-max") and isinstance(v, str) \
                            and (k == "at" or k.endswith("_at")):
                        t = parse_iso(v)
                        if t is not None and t > time.time():
                            v = utc_now()
                    new[k] = v
            if col == "asks" and new.get("after") != (cur or {}).get("after"):
                try:
                    check_after(coll, doc_id, new.get("after"))     # only a changed after=: an old one never blocks a click
                except ValueError as e:
                    raise ValueError(f"{path}: {e}")
            if source == "page" and col == "asks" and cur is not None and not new.get("unlocked_at"):
                _guard_locked(work, doc_id, cur, new)     # a locked card: the page's "Sent" and "Did it" are refused
            if col == "asks" and cur is not None:
                olds = cur.get("pastes") if isinstance(cur.get("pastes"), list) else []
                news = new.get("pastes") if isinstance(new.get("pastes"), list) else []
                for i, p in enumerate(news):
                    if (i < len(olds) and isinstance(p, dict) and isinstance(olds[i], dict)
                            and olds[i].get("sent_at") and p.get("sent_at") != olds[i].get("sent_at")):
                        for sk in ("sig_file", "sig_at", "sig_status", "sig_review"):
                            p.pop(sk, None)             # a re-sent text starts a new signal round
            if col == "asks" and not new.get("created_at"):    # the card's age: the queue orders earlier cards by it
                new["created_at"] = (cur or {}).get("created_at") or utc_now()
            if col == "streams":                                # only the coordinator moves a branch: the edit time is visible on the page
                new["updated_at"] = utc_now()
            new["_v"] = cur_v + 1
            coll[doc_id] = new
            results.append({"path": path, "version": new["_v"]})
            if source == "page" and col == "asks":
                page_sent.append((doc_id, cur, new))
        for doc_id, cur, new in page_sent:            # after the whole batch: an old page could have sent
            _apply_page_sent(work, pre_agents, doc_id, cur, new, ops, results)   # its own agents/-op too — the server decision is last
        trim(work)
        state["docs"] = work
        state["version"] += 1
        if before_save is not None:
            before_save()           # an inbox file's mark rides along in this save: one file — one state.json.bak
        save_state()
        try:
            digest_job = prepare_digest_locked()
        except Exception:  # noqa: BLE001
            digest_job = None
    if not defer_write:
        write_digest(digest_job)
    return results


# ---------- dependent cards: after= and the queue of one session texts ----------
# asks/<id>.after — a list of conditions: "pa069" (the card is done), "pa069:signal" (the session placed a signal for the text
# of card pa069 after "Sent"), "pa069:approved" (the final REVIEW verdict in that signal is APPROVED),
# "pa069:checked" (the coordinator checked the pass on card pa069 — the checked command, field asks/pa069.checked_at).
# Until the condition is met the card is locked; a signal with another outcome — "condition not met" (rewrite the card).
# Queue: a session text is locked while the same card above or an earlier open card has
# an unsent text of the same session, and while the session itself is working (state busy) on the previous text. asks/<id>.unlocked_at — the owner opened the card out of turn.

AFTER_KINDS = ("", "signal", "approved", "checked")


def after_list(a: dict) -> list:
    v = a.get("after")
    if isinstance(v, str):
        v = [x for x in re.split(r"[,\s]+", v) if x]
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, str) and x.strip():
            rid, _, kind = x.strip().partition(":")
            kind = kind.strip().lower()
            out.append((rid.strip(), kind if kind in AFTER_KINDS else "?"))
    return out


def after_state(docs: dict, a: dict) -> tuple:
    """("ok" | "wait" | "fail", [reasons]) for the after conditions of card a. A condition card that left for the
    archive is judged by what it left with (archived_ask); what it still waits for will never come — "fail". The page
    gets the same summaries in /api/state (archived_refs) and judges the same way."""
    asks = docs.get("asks", {})
    worst, why = "ok", []
    for rid, kind in after_list(a):
        x = asks.get(rid)
        frozen = x is None and kind != "?" and archived_ask(rid) is not None
        if frozen:
            x = archived_ask(rid)
        st, txt = "ok", ""
        if kind == "?":
            st, txt = "wait", f"{rid}: an unknown condition"
        elif x is None:
            st, txt = "fail", f"{rid} is not on the board — condition not met"
        elif not kind:
            if not x.get("done"):
                st, txt = "wait", f"{rid} is not done"
        elif kind == "checked":
            if not x.get("checked_at"):
                st, txt = "wait", f"the pass on {rid} is not checked by the coordinator yet"
        else:
            sp = [p for p in x.get("pastes") or [] if isinstance(p, dict) and p.get("signal")][-1:]   # only the last text with a signal: a new round on the same card
            if not sp:
                st, txt = "wait", f"{rid} has no text with a signal"
            elif any(not p.get("sent_at") for p in sp):
                st, txt = "wait", f"{rid} is not sent"
            elif any(not p.get("sig_at") for p in sp):
                st, txt = "wait", f"no signal of {rid}"
            elif kind == "approved":
                b = sp[0]
                bad = b.get("sig_status") in BAD_STATUSES
                if b.get("sig_review") != "APPROVED" or bad:
                    st, txt = "fail", f"{rid} → " + (("status not recognized" if b["sig_status"] == "?" else b["sig_status"]) if bad
                                                    else b.get("sig_review")
                                                    or (f"no verdict in REVIEW (status {b['sig_status']})" if b.get("sig_status")
                                                        else "no verdict in REVIEW"))
        if frozen and st == "wait":
            st, txt = "fail", f"{rid} is in the archive — condition not met ({txt})"
        if st != "ok":
            why.append(txt)
            worst = "fail" if "fail" in (worst, st) else "wait"
    return worst, why


def _after_loop(docs: dict, aid: str, targets: list) -> list:
    """The loop back to aid if the new after= conditions create one ([aid, …, aid]), else [] — two cards waiting on
    each other would lock both forever, so the write is refused."""
    nxt = {i: [r for r, _ in after_list(x)] for i, x in docs.get("asks", {}).items()}
    nxt[aid] = list(targets)
    stack, seen = [(aid, iter(nxt[aid]))], {aid}
    while stack:
        node, it = stack[-1]
        nxt_node = None
        for nb in it:
            if nb == aid:
                return [n for n, _ in stack] + [aid]
            if nb in nxt and nb not in seen:
                nxt_node = nb
                break
        if nxt_node is None:
            stack.pop()
        else:
            seen.add(nxt_node)
            stack.append((nxt_node, iter(nxt[nxt_node])))
    return []


def check_after(asks: dict, aid: str, after) -> None:
    """A new after= of card aid, on every write path (short commands, JSON inbox files, POST /api/ops): the kinds are
    known, every card id it newly names exists on the board (a condition on an id the card already names is not
    re-checked when that card is still around — open or archived: it may keep the condition and change its kind,
    ac1 → ac1:checked, but a card that left for the archive cannot be named anew), the card does not wait for
    itself, no loop. ValueError otherwise."""
    items = after_list({"after": after})
    old = asks.get(aid)
    have = {r for r, _ in after_list(old)} if isinstance(old, dict) else set()
    for rid, kind in items:
        if kind == "?":
            raise ValueError(f"after: unknown condition in {rid!r} — use <card>, <card>:signal, <card>:approved or <card>:checked")
        if rid == aid:
            raise ValueError("after: a card can't wait for itself")
        if not isinstance(asks.get(rid), dict) and not (rid in have and archived_ask(rid)):
            raise ValueError(f"after: no such card in after= {rid!r}")
    loop = _after_loop({"asks": asks}, aid, [r for r, _ in items])
    if loop:
        raise ValueError("after: a dependency loop " + " → ".join(loop))


def _ask_key(aid: str, a: dict) -> tuple:
    try:
        order = float(a.get("order") or 0)
    except (TypeError, ValueError):
        order = 0.0
    return (str(a.get("created_at") or ""), order, aid)


def is_archived(a: dict) -> bool:
    """A session in the archive: archived and free — the page's isArchived is the same rule."""
    return bool(a.get("archived")) and (a.get("state") or "idle") == "idle"


def queue_view(docs: dict) -> list:
    """The open cards that can send first, in queue order: [(key, id, card)] — sorted once per pass and handed to
    queue_block for every text. A card locked by its own after= is left out: it cannot send first anyway."""
    return sorted((_ask_key(bid, b), bid, b) for bid, b in docs.get("asks", {}).items()
                  if isinstance(b, dict) and not b.get("done")
                  and not (after_list(b) and not b.get("unlocked_at") and after_state(docs, b)[0] != "ok"))


def queue_block(docs: dict, aid: str, idx: int, view=None) -> str:
    """'' — the paste idx of card aid is free; otherwise — which text of the same session goes first.
    view — queue_view(docs), when the caller asks for many texts in one pass."""
    asks = docs.get("asks", {})
    a = asks.get(aid) or {}
    pastes = a.get("pastes") or []
    if idx >= len(pastes) or not isinstance(pastes[idx], dict):
        return ""
    ag = pastes[idx].get("agent")
    if not ag or pastes[idx].get("sent_at"):
        return ""
    for q in pastes[:idx]:                                    # an unsent text of the same session above in this card
        if isinstance(q, dict) and q.get("agent") == ag and not q.get("sent_at"):
            return f"{aid} «{q.get('label') or ''}»"
    k0 = _ask_key(aid, a)
    for k, bid, b in (queue_view(docs) if view is None else view):
        if k >= k0:
            break
        if bid == aid:
            continue
        for q in b.get("pastes") or []:                       # an unsent text of the same session in an earlier open card
            if isinstance(q, dict) and q.get("agent") == ag and not q.get("sent_at"):
                return f"{bid} «{q.get('label') or ''}»"
    sess = docs.get("agents", {}).get(ag) or {}               # one session — one text at a time: while it works, the next is locked
    if ((sess.get("state") or "idle") == "busy" and not is_archived(sess)
            and not (pastes[idx].get("followup") or pastes[idx].get("amend"))):
        return f"session «{sess.get('name') or ag}» finishes its current text (working now)"
    return ""


def agent_lock(docs: dict, gid: str, a: dict) -> tuple:
    """A dependent session "awaits the next step": (kind, reason); kind — "lock" | "fail" | "met" | "".
    blocked= and after= are set by the coordinator with the wait command; without them — a lock if all unsent texts of the session
    on the dashboard are locked (card condition or queue): the session awaits the same as its next text."""
    if (a.get("state") or "idle") != "waiting" or a.get("archived"):
        return "", ""
    if a.get("blocked"):
        return "lock", str(a["blocked"])
    if after_list(a):
        st, why = after_state(docs, a)
        return ("met", "") if st == "ok" else ("fail" if st == "fail" else "lock", "; ".join(why))
    why = []
    for aid, k in sorted(docs.get("asks", {}).items(), key=lambda kv: _ask_key(*kv)):
        if k.get("done"):
            continue
        for i, p in enumerate(k.get("pastes") or []):
            if not isinstance(p, dict) or p.get("agent") != gid or p.get("sent_at") or p.get("ok_at"):
                continue
            if k.get("unlocked_at"):
                return "", ""
            st, w = after_state(docs, k)
            if st != "ok":
                why.append(f"{aid}: " + "; ".join(w))
                continue
            q = queue_block(docs, aid, i)
            if not q:
                return "", ""                       # there is a free text — "text ready", not a lock
            why.append("first " + q)
    return ("lock", why[0]) if why else ("", "")


def claude_limit(docs: dict, now_ts: float):
    """(reset time, window) — the 5 h or week Claude window at 100 % with the reset ahead, otherwise None. Claude Code
    sessions are stopped then, ai-review Devin waits for the reset: "working" without a signal is not "stuck". Until the reset the window usage does not fall,
    so the old figure is true too."""
    m = (docs.get("meta") or {}).get("quota-max") or {}
    best = None
    for key, rkey, name in (("daily", "daily_resets", "5 h"), ("weekly", "weekly_resets", "week")):
        v, t = m.get(key), parse_iso(m.get(rkey))
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 100 and t and t > now_ts \
                and (best is None or t > best[0]):
            best = (t, name)
    return best


def _guard_locked(docs: dict, aid: str, cur: dict, new: dict) -> None:
    olds = cur.get("pastes") if isinstance(cur.get("pastes"), list) else []
    news = new.get("pastes") if isinstance(new.get("pastes"), list) else []
    fresh_sent = [i for i, p in enumerate(news)
                  if i < len(olds) and isinstance(p, dict) and isinstance(olds[i], dict)
                  and p.get("sent_at") and not olds[i].get("sent_at")]
    fresh_ok = [i for i, p in enumerate(news)
                if i < len(olds) and isinstance(p, dict) and isinstance(olds[i], dict)
                and p.get("ok_at") and not olds[i].get("ok_at")]
    closing = bool(new.get("done")) and not cur.get("done")
    if not (fresh_sent or fresh_ok or closing):
        return
    st, why = after_state(docs, cur)
    if st != "ok":
        raise ValueError(f"card {aid} is locked: " + "; ".join(why) + '. If the order is wrong — "Open out of turn"')
    for i in fresh_sent:
        b = queue_block(docs, aid, i)
        if b:
            raise ValueError(f"first {b}: one session's texts go in order. If the order is wrong — \"Open out of turn\"")


def _signals_overlap(x, y) -> bool:
    """Signals overlap if one name is the start of another or they are equal (signal_match compares by start):
    the signal file of one text must not count for another."""
    xs = x if isinstance(x, list) else [x]
    ys = y if isinstance(y, list) else [y]
    return any(isinstance(a, str) and isinstance(b, str) and a and b
               and (a.startswith(b) or b.startswith(a)) for a in xs for b in ys)


def _page_log(work: dict, text: str, tone: str = "info") -> None:
    lid = f"{int(time.time() * 1000):x}{uuid.uuid4().hex[:4]}"
    work.setdefault("log", {})[lid] = {"ts": utc_now(), "text": text, "tone": tone, "_v": 1}


def _apply_page_sent(work: dict, pre_agents: dict, aid: str, cur: dict, new: dict, ops: list, results: list) -> None:
    """"Sent" from the page: the session state is decided by the server from its own data — the page writes only the card
    (its copy could be stale: the session is already "done" while the follow-up form is still shown). The decision is taken
    from the session snapshot before the batch (pre_agents): an op of an old page written in the same batch does not hinder the decision.
    A follow-up text of a working session → the session awaits the signal from this text, start and task the same,
    journal "Sent as a follow-up". An amendment of a working session → state, start and signal unchanged
    (task — from the amendment if given), journal "Sent as an amendment". The session is not working → the usual
    start (an amendment without signal= keeps the session signal). A refusal — the whole batch is not applied."""
    olds = (cur or {}).get("pastes") if isinstance((cur or {}).get("pastes"), list) else []
    # the journal entry "Sent…" is also added by an old-version page itself — do not duplicate
    page_logs = any(o.get("op") == "add" and o.get("collection") == "log"
                    and str((o.get("data") or {}).get("text") or "").startswith(("Sent", "Отправлено")) for o in ops)
    agents = work.setdefault("agents", {})
    news = new.get("pastes") if isinstance(new.get("pastes"), list) else []
    for i, p in enumerate(news):
        if (i >= len(olds) or not isinstance(p, dict) or not isinstance(olds[i], dict)
                or not p.get("agent") or not p.get("sent_at") or olds[i].get("sent_at")):
            continue
        ag = p["agent"]
        a = pre_agents.get(ag) or agents.get(ag)        # the session could have been created in the same batch
        if not a:
            raise ValueError(f"Sent click {aid}: there is no session {ag} on the dashboard")
        busy = (a.get("state") or "idle") == "busy" and not a.get("archived")
        task = p.get("task") or p.get("label") or new.get("title") or ""
        patch = dict(a)
        if p.get("followup") and busy:
            if not p.get("signal"):
                log(f"Sent click {aid}: a follow-up without signal= — refused")   # cannot write to the journal — the batch is atomic
                raise ValueError("follow-up %r has no signal= of its own — the coordinator must fix the card" % (p.get("label") or aid))
            if _signals_overlap(a.get("signal"), p["signal"]):
                log(f"Sent click {aid}: follow-up signal {_sigtxt(p['signal'])!r} overlaps {_sigtxt(a.get('signal'))!r} — refused")
                raise ValueError("the follow-up signal %r overlaps the session's expected %r or one is a prefix of the other — the coordinator must fix the card" % (_sigtxt(p["signal"]), _sigtxt(a.get("signal"))))
            patch["signal"] = p["signal"]        # the session awaits the signal of this text; start and task unchanged
            if p.get("expect_h"):
                patch["expect_h"] = p["expect_h"]
            action, lg_text = "followup", L["m_sent_followup"].format(name=a.get("name") or ag, task=task)
        elif p.get("amend") and busy:
            if p.get("signal") and not _signals_overlap(a.get("signal"), p["signal"]):
                log(f"Sent click {aid}: amendment signal {_sigtxt(p['signal'])!r} differs from {_sigtxt(a.get('signal'))!r} — refused")
                raise ValueError("the amendment signal %r differs from the session's expected %r — a correction waits for the same signal" % (_sigtxt(p["signal"]), _sigtxt(a.get("signal"))))
            if p.get("task"):
                patch["task"] = p["task"]        # "line 3 removed" — visible on the session card; start and signal the same
            action, lg_text = "amend", L["m_sent_amend"].format(name=a.get("name") or ag, task=task)
        else:
            patch.update(state="busy", task=task, since=p["sent_at"])
            for k in ("done_at", "signal_file", "signal_status", "archived", "archived_at", "after", "blocked"):
                patch.pop(k, None)
            if p.get("signal"):
                patch["signal"] = p["signal"]
            elif not p.get("amend"):             # an amendment without signal= awaits the signal of the task it belongs to
                patch.pop("signal", None)
            if p.get("once"):
                patch["autoarchive"] = True
            else:
                patch.pop("autoarchive", None)
            if p.get("expect_h"):
                patch["expect_h"] = p["expect_h"]
            elif not p.get("amend"):
                patch.pop("expect_h", None)
            action, lg_text = "sent", L["m_sent"].format(name=a.get("name") or ag, task=task)
        if action != "amend":
            patch["busy_text"] = _text_id(aid, p)      # the exact text whose signal the session now waits for
        # an amendment waits for the same signal as the text it corrects: ownership stays with that text
        patch["_v"] = max(a.get("_v", 0), (agents.get(ag) or {}).get("_v", 0)) + 1
        agents[ag] = patch
        results.append({"path": f"agents/{ag}", "version": patch["_v"], "action": action})
        if not page_logs:
            _page_log(work, lg_text)


# ---------- texts the server writes itself (journal, summary) ----------

L = {
    'm_busy': 'Working: {name} — {task}',
    'm_review': 'Done: {name}',
    'm_archive': 'Archived: {name}',
    'm_restore': 'Restored: {name}',
    'm_done': 'Done: {title}',
    'm_sent': 'Sent: {name} — {task}',
    'm_sent_followup': 'Sent as a follow-up: {name} — {task}',
    'm_sent_amend': 'Sent as an amendment: {name} — {task}',
    'm_signal': 'Signal: {name} — {file}',
    'm_signal_kept': 'Signal: {name} — {file} (one-shot session kept: status is not DONE)',
    'd_inbox': 'Last inbox file',
    'm_signal_auto': 'Signal: {name} — {file} (archived by itself)',
    'd_head': 'Pult digest',
    'd_quotas': 'Quotas',
    'd_gem': 'Devin',
    'd_max': 'Claude',
    'd_day': 'day',
    'd_week': 'week',
    'd_5h': '5 h',
    'd_auto': 'status line',
    'd_page': 'auto from the page',
    'd_manual': 'typed',
    'd_resets': 'resets',
    'd_login': 'not signed in',
    'd_parse': 'could not parse',
    'd_stale': 'window reset at {t} — the number is stale',
    'd_asks': 'Needed from the owner',
    'd_none': '—',
    'd_copy': 'copy only',
    'd_sent': 'sent',
    'd_unsent': 'not sent',
    'd_stale_asks': '! a "now" text unsent for over a day',
    'd_unsent_days': 'not sent {n} d.',
    'd_ok': 'done',
    'd_done_cards': 'done cards',
    'd_card': 'card',
    'd_amend': 'amendment',
    'd_amends': 'amendments',
    'd_done_recent': 'in 24 h — done; do not ask again',
    'd_sessions': 'Sessions',
    'd_review': 'finished',
    'd_busy': 'working',
    'd_nosig': 'no signal for {h} h — look into the chat',
    'd_claude_limit': 'Claude limit ({w}) until {t} — may be waiting for the reset',
    'd_waiting': 'waiting for a text',
    'd_sess_locked': 'waits: {why}',
    'd_sess_met': 'condition met — the next text is needed',
    'd_free': 'free',
    'd_waits': 'waits for',
    'd_once': 'one-shot',
    'd_archived': 'archived',
    'd_finished': 'Finished and archived (24 h)',
    'd_branches': 'Branches',
    'd_now': 'now',
    'd_parked': 'merged or parked',
    'd_brief': 'Last brief',
    'd_next': 'Next',
    'd_signals': 'Signals (outbox, 48 h, latest 8)',
    'd_paused': 'Paused: {names} — their cards, sessions, branches, briefs and mail are hidden in the digest (button on the page)',
    'd_log': 'Log',
    'd_mail': 'Coordinator inbox — unread',
    'd_rules': 'Rules (coord/rules.md): v{v}',
    'd_rules_behind': ' — not read by: {who}',
    'd_rules_bad': ' — unreadable mark: {who} (a line "Rules: vN" is needed)',
    'd_rules_ok': ' — read by all',
    'd_mail_ok': 'Coordinator inbox: all read',
    'd_mail_mark': 'read until',
    'd_mail_nomark': 'files: {n}; no line "Read until: YYYYMMDD-HHMM" in status/{p}.md',
    'd_locked': 'locked',
    'd_cond_fail': 'condition not met',
    'd_cond_fails': '! condition not met',
    'd_rewrite': 'the coordinator is to rewrite the card',
    'd_unlocked': 'opened out of turn',
    'd_queued': 'locked: first',
    'm_cond_ok': 'Opened: {id} — {title} ({why})',
    'm_checked': 'Pass checked by the coordinator: {id} — {title}',
    'm_checked_arch': 'Pass checked by the coordinator: {id} — {title} (the card is already archived)',
    'm_cond_fail': 'Condition not met: {id} — {title} ({why}); the coordinator is to rewrite the card',
}


# ---------- short commands (inbox/*.txt) ----------
# One command per line; "#" is a comment; "<<<" at the end of a line opens a text block ended by a line ">>>";
# the file must end with the line "end" (an unfinished file is not applied). The server expands
# commands into ordinary operations and sets times and journal entries itself. See README.

STAGE_KEYS = ("dev", "fable", "gemini", "lab", "merge", "rollout")
STAGE_STATES = ("done", "run", "owner", "fail", "wait", "skip", "blocked")
STREAM_STATUS = ("run", "owner", "wait", "blocked", "done")
TONES = ("ok", "warn", "fail", "info")
DEL = {"__delete__": True}

USAGE = {
    "agent": 'agent <id> "Name" [group=devin|code] [order=N] [task="..."]',
    "busy": 'busy <id> "task" [signal=prefix[,prefix]] [once] [expect=hours]',
    "idle": 'idle <id> ["task"] [archive]',
    "wait": 'wait <id> ["task"] [after=<card>[:signal|:approved|:checked][,...]] [blocked="what it waits for"]   (a dependent session: 🔒 on the pult until after= is met; blocked= — until the next wait, busy or sent text)',
    "review": 'review <id> ["task"]',
    "expect": "expect <id> <hours|->   (a working session only: how long its task normally takes — the pult flags «no signal» after it; the expected signal and the start stay; - removes)",
    "archive": "archive <id> [<id> ...]",
    "restore": "restore <id> [<id> ...]",
    "ask": 'ask <id> ["title"] [when=...] [where=...] [why=...] [order=N] [steps] [after=<card>[:signal|:approved|:checked][,...]]   (a "<<<" block = why; steps = the card\'s texts open one by one; after=- removes the condition)',
    "paste": 'paste <ask-id> <agent-id|-> "label" [task="..."] [signal=...] [once] [followup|amend] [expect=hours] <<<  text  >>>   (expect = how long the task normally takes; the pult flags «no signal» only after it, default 3 h; followup = a new task to a working session, its own signal=; amend = a correction to the current text, same signal, session state untouched)',
    "done": "done <ask-id> [<ask-id> ...]",
    "checked": "checked <ask-id> [<ask-id> ...]   (the coordinator checked the pass the card's text started; opens after=<ask-id>:checked)",
    "stream": 'stream <id> ["name"] [status=run|owner|wait|blocked|done] [now="..."] [branch=...] [order=N] [parked=1|0] [dev=done:"text"] [fable=..] [gemini=..] [lab=..] [merge=..] [rollout=..]',
    "brief": 'brief <id|project-letter> "title" [verdict=...] [tone=ok|warn|fail|info] [next=...] [ask=...] <<<  one point per line  >>>',
    "log": 'log "text" [tone=ok|warn|fail|info]',
    "del": "del <collection/id> [<collection/id> ...]",
    "raw": "raw <one operation as JSON, or a list>",
}
OPTS = {
    "agent": {"group", "order", "task"}, "busy": {"signal", "expect"}, "idle": set(), "wait": {"after", "blocked"}, "review": set(), "expect": set(),
    "archive": set(), "restore": set(), "ask": {"when", "where", "why", "order", "steps", "after"}, "paste": {"task", "signal", "expect"},
    "done": set(), "checked": set(), "stream": {"status", "now", "branch", "order", "parked"} | set(STAGE_KEYS),
    "brief": {"verdict", "tone", "next", "ask"}, "log": {"tone"}, "del": set(),
}
FLAGS = {"busy": {"once"}, "idle": {"archive"}, "paste": {"once", "followup", "amend"}, "ask": {"steps"}}


class CompactError(ValueError):
    """The short-command file cannot be understood."""


class Incomplete(CompactError):
    """The file lacks the final end line (it may still be written)."""


class _Tok(str):
    """A word of a command line; quoted — it had quotes (then it is not a flag)."""
    quoted = False


def _tokens(line: str) -> list:
    """Words like shlex in posix mode without escaping (the backslash stays: Windows paths); remembers where the quotes were."""
    out, cur, inq, started, had_q = [], [], None, False, False
    for ch in line:
        if inq:
            if ch == inq:
                inq = None
            else:
                cur.append(ch)
            continue
        if ch in "\"'":
            inq, started, had_q = ch, True, True
            continue
        if ch in " \t\r\n":
            if started:
                t = _Tok("".join(cur))
                t.quoted = had_q
                out.append(t)
                cur, started, had_q = [], False, False
            continue
        cur.append(ch)
        started = True
    if inq:
        raise ValueError("No closing quotation")
    if started:
        t = _Tok("".join(cur))
        t.quoted = had_q
        out.append(t)
    return out


def _split(cmd: str, args: list) -> tuple:
    pos, kw = [], {}
    for a in args:
        if not getattr(a, "quoted", False) and a.lower() in FLAGS.get(cmd, ()):    # "Steps" in quotes — a heading, not a flag
            kw[a.lower()] = True
            continue
        k, sep, v = a.partition("=")
        if sep and re.fullmatch(r"[a-z_][a-z0-9_]*", k):
            if k not in OPTS.get(cmd, set()):
                raise CompactError(f"unknown option {k!r} for {cmd}; usage: {USAGE[cmd]}")
            kw[k] = v
        else:
            pos.append(a)
    return pos, kw


def _sig(value):
    parts = [s for s in str(value).split(",") if s]
    return parts[0] if len(parts) == 1 else parts


def _num(value, what):
    try:
        v = float(value)
    except ValueError:
        raise CompactError(f"{what} must be a number, got {value!r}")
    if not math.isfinite(v):
        raise CompactError(f"{what} must be a finite number, got {value!r}")
    return v


def _expect_h(value):
    """Expected task duration in hours (expect=5, expect=1.5): 0.25-72; otherwise a command error."""
    try:
        v = float(str(value).replace(",", "."))
    except ValueError:
        raise CompactError(f"expect: hours as a number (expect=5), got {value!r}")
    if not 0.25 <= v <= 72:
        raise CompactError(f"expect: 0.25..72 hours, got {value!r}")
    return round(v, 2)


def _ident(value, what="id"):
    if not NAME_RE.match(str(value)):
        raise CompactError(f"bad {what}: {value!r}")
    return str(value)


def compact_to_ops(text: str, docs: dict) -> list:
    """Expand a short-command file into ordinary operations (docs are only read)."""
    lines = text.replace("\r\n", "\n").split("\n")
    last = next((ln.strip() for ln in reversed(lines) if ln.strip()), "")
    if last != "end":
        raise Incomplete("the file must end with the line: end")
    now = utc_now()
    base_ts = time.time()
    tick = [0]
    ops, ov = [], {}

    def stamp():                      # distinct growing timestamps keep the journal order inside the batch
        tick[0] += 1
        return iso_from_ts(base_ts + tick[0] / 1000)

    def cur(col, i):
        d = ov[(col, i)] if (col, i) in ov else docs.get(col, {}).get(i)   # None in ov — deleted in this file
        return copy.deepcopy(d) if d is not None else None

    def next_order(col):
        vals = []
        for v in docs.get(col, {}).values():
            try:
                vals.append(float(v.get("order") or 0))
            except (TypeError, ValueError):
                pass
        vals += [float(v.get("order") or 0) for (c, _), v in ov.items() if c == col and isinstance(v, dict) and isinstance(v.get("order"), (int, float))]
        return (max(vals) if vals else 0) + 1

    def name_of(aid):
        return (cur("agents", aid) or {}).get("name") or aid

    def need(col, i, what):
        if cur(col, i) is None:
            raise CompactError(f"no such {what} {i!r}")
        return cur(col, i)

    def parse_after(v, self_id=""):
        """after=<card>[:signal|:approved|:checked][,...] → a list of conditions; "-", "no" and empty — remove (DEL)."""
        v = (v or "").strip()
        if v.lower() in ("", "-", "0", "no", "none", "нет"):
            return DEL
        items = []
        for x in [x for x in re.split(r"[,\s]+", v) if x]:
            rid, _, kind = x.partition(":")
            rid, kind = _ident(rid, "after: card id"), kind.lower()
            if kind not in AFTER_KINDS:
                raise CompactError(f"after: unknown condition {kind!r} — use <card>, <card>:signal, <card>:approved or <card>:checked")
            if self_id and rid == self_id:
                raise CompactError("after: a card can't wait for itself")
            need("asks", rid, "card in after=")
            items.append(rid + (":" + kind if kind else ""))
        return items

    def patch(col, i, data, replace=False):
        """merge (or set) of one document; overlay lets the following commands of the file see this change."""
        new = {} if replace else (cur(col, i) or {})
        for k, v in data.items():
            if isinstance(v, dict) and v.get("__delete__") is True:
                new.pop(k, None)
            else:
                new[k] = copy.deepcopy(v)
        ops.append({"op": "set" if replace else "merge", "path": f"{col}/{i}", "data": copy.deepcopy(data)})
        ov[(col, i)] = new

    def logop(text_, tone="info"):
        ops.append({"op": "add", "collection": "log", "data": {"ts": stamp(), "text": text_, "tone": tone}})

    def tone_of(kw):
        t = kw.get("tone", "info")
        if t not in TONES:
            raise CompactError(f"tone must be one of {', '.join(TONES)}")
        return t

    def _run(cmd, pos, kw, block):
        if cmd == "agent":
            aid = _ident(pos[0], "session id")
            old = cur("agents", aid)
            if old is None and len(pos) < 2:
                raise CompactError(f"a new session needs a name; usage: {USAGE['agent']}")
            data = {}
            if len(pos) > 1:
                data["name"] = pos[1]
            if "group" in kw:
                if kw["group"] not in ("devin", "code"):
                    raise CompactError("group must be devin or code")
                data["group"] = kw["group"]
            if "task" in kw:
                data["task"] = kw["task"]
            if "order" in kw:
                data["order"] = _num(kw["order"], "order")
            if old is None:
                data.setdefault("state", "idle")
                data.setdefault("order", next_order("agents"))
            patch("agents", aid, data)
        elif cmd == "busy":
            aid = _ident(pos[0], "session id")
            need("agents", aid, "session")
            task = pos[1]
            data = {"state": "busy", "task": task, "since": now, "done_at": DEL, "signal_file": DEL, "signal_status": DEL,
                    "archived": DEL, "archived_at": DEL, "busy_text": DEL,
                    "signal": _sig(kw["signal"]) if kw.get("signal") else DEL,
                    "autoarchive": True if kw.get("once") else DEL,
                    "expect_h": _expect_h(kw["expect"]) if kw.get("expect") else DEL,
                    "after": DEL, "blocked": DEL}           # working — not waiting for anything anymore
            patch("agents", aid, data)
            logop(L["m_busy"].format(name=name_of(aid), task=task))
        elif cmd in ("idle", "wait"):
            aid = _ident(pos[0], "session id")
            need("agents", aid, "session")
            data = {"state": "idle" if cmd == "idle" else "waiting", "signal": DEL, "signal_file": DEL, "signal_status": DEL,
                    "autoarchive": DEL, "since": DEL, "after": DEL, "blocked": DEL, "busy_text": DEL}
            if cmd == "wait":                       # dependent session: every wait writes the condition anew (without it — removed)
                if kw.get("after"):
                    data["after"] = parse_after(kw["after"])
                b = " ".join(str(kw.get("blocked") or "").split())
                if b:
                    data["blocked"] = b[:160]
            if len(pos) > 1:
                data["task"] = pos[1]
            if kw.get("archive"):           # archived by hand: done_at goes, or the digest lists it among the finished one-shots
                data.update(archived=True, archived_at=now, done_at=DEL)
            patch("agents", aid, data)
            if kw.get("archive"):
                logop(L["m_archive"].format(name=name_of(aid)))
        elif cmd == "expect":                       # only the deadline of a working session: busy would remove the signal and reset the start
            aid = _ident(pos[0], "session id")
            a = need("agents", aid, "session")
            if (a.get("state") or "idle") != "busy" or a.get("archived"):
                raise CompactError(f"expect: session {aid} is not working — put expect= on its text (paste … expect=N)")
            v = str(pos[1]).strip().lower()
            patch("agents", aid, {"expect_h": DEL if v == "-" else _expect_h(v)})
        elif cmd == "review":
            aid = _ident(pos[0], "session id")
            need("agents", aid, "session")
            data = {"state": "review", "done_at": now}
            if len(pos) > 1:
                data["task"] = pos[1]
            patch("agents", aid, data)
            a = cur("agents", aid)
            logop(L["m_review"].format(name=name_of(aid)) + (" — " + a["task"] if a.get("task") else ""), "ok")
        elif cmd in ("archive", "restore"):
            if not pos:
                raise IndexError
            for aid in pos:
                aid = _ident(aid, "session id")
                need("agents", aid, "session")
                if cmd == "archive":        # done_at goes: "Finished and archived (24 h)" is for one-shots archived by a signal
                    patch("agents", aid, {"state": "idle", "signal": DEL, "signal_file": DEL, "signal_status": DEL,
                                          "autoarchive": DEL, "since": DEL, "archived": True, "archived_at": now, "done_at": DEL, "busy_text": DEL})
                    logop(L["m_archive"].format(name=name_of(aid)))
                else:
                    patch("agents", aid, {"archived": DEL, "archived_at": DEL})
                    logop(L["m_restore"].format(name=name_of(aid)))
        elif cmd == "ask":
            aid = _ident(pos[0], "card id")
            old = cur("asks", aid)
            title = pos[1] if len(pos) > 1 else None
            if old is None and not title:
                raise CompactError(f"a new card needs a title; usage: {USAGE['ask']}")
            data = {}
            if title:
                data["title"] = title
            for k in ("when", "where", "why"):
                if k in kw:
                    data[k] = kw[k]
            if block is not None:
                data["why"] = block
            if "order" in kw:
                data["order"] = _num(kw["order"], "order")
            if kw.get("steps") is not None:
                v = str(kw["steps"]).lower()
                if v in ("", "0", "no", "false", "off"):    # steps=0/false/no/off takes the mode off
                    data["steps"] = {"__delete__": True}
                else:                  # the card's texts open one by one: the next after "Passed" on the previous
                    data["steps"] = True
            if "after" in kw:                      # the card is locked until the conditions are met (see after_state)
                v = (kw["after"] or "").strip()
                if v.lower() in ("", "-", "0", "no", "none"):
                    data["after"] = DEL
                else:
                    items = []
                    for x in [x for x in re.split(r"[,\s]+", v) if x]:
                        rid, _, kind = x.partition(":")
                        items.append(_ident(rid, "after: card id") + (":" + kind.lower() if kind else ""))
                    merged = dict(docs.get("asks", {}))           # cards written earlier in this same file count too
                    for (col_name, doc_id), doc_val in ov.items():
                        if col_name == "asks":
                            if doc_val is None:
                                merged.pop(doc_id, None)
                            else:
                                merged[doc_id] = doc_val
                    check_after(merged, aid, items)       # apply_ops checks again — for every write path
                    data["after"] = items
                data["unlocked_at"] = DEL          # a new condition — back in the queue
            if old is None:
                data.setdefault("when", "")
                data["done"] = False
                data.setdefault("order", next_order("asks"))
            patch("asks", aid, data)
        elif cmd == "paste":
            aid, agent, label = _ident(pos[0], "card id"), pos[1], pos[2]
            ask = need("asks", aid, "card")
            if block is None:
                raise CompactError("paste needs a text block: end the line with <<< and close it with >>>")
            p = {"label": label, "text": block, "added_at": now}
            if agent != "-":
                p["agent"] = _ident(agent, "session id")
                need("agents", p["agent"], "session")
            if kw.get("task"):
                p["task"] = kw["task"]
            if kw.get("signal"):
                p["signal"] = _sig(kw["signal"])
            if kw.get("once"):
                p["once"] = True
            if kw.get("expect"):
                p["expect_h"] = _expect_h(kw["expect"])   # "without a signal" on the dashboard — only after this time
            if kw.get("followup") and kw.get("amend"):
                raise CompactError("followup and amend together: followup — new task with its own signal, amend — correction to the current text")
            if kw.get("followup"):       # a follow-up to a working session: not locked by its current work
                p["followup"] = True
            if kw.get("amend"):          # an amendment to the text the session is working on: not locked, same signal
                p["amend"] = True
                agdoc = cur("agents", p.get("agent") or "")
                if p.get("signal") and agdoc and (agdoc.get("state") or "idle") == "busy" and not agdoc.get("archived") \
                        and not _signals_overlap(agdoc.get("signal"), p["signal"]):
                    raise CompactError(f"amend signal {_sigtxt(p['signal'])!r} differs from the session's expected "
                                       f"{_sigtxt(agdoc.get('signal'))!r} — a correction waits for the same signal "
                                       "(omit signal=, or use followup for a new task)")
            if p.get("followup"):
                if not p.get("signal"):     # a follow-up text has a signal name of its own — otherwise session and text await one file
                    raise CompactError("followup needs its own signal=<name> — a follow-up must have its own signal")
                agdoc = cur("agents", p.get("agent") or "")
                if agdoc and (agdoc.get("state") or "idle") == "busy" and not agdoc.get("archived") \
                        and _signals_overlap(agdoc.get("signal"), p["signal"]):
                    raise CompactError(f"followup signal {_sigtxt(p['signal'])!r} overlaps the session's expected "
                                       f"{_sigtxt(agdoc.get('signal'))!r} or one is a prefix of the other")
            lst = list(ask.get("pastes") or [])
            for j, x in enumerate(lst):          # the same text for the same session is replaced in place
                if isinstance(x, dict) and x.get("label") == label and x.get("agent") == p.get("agent"):
                    lst[j] = p
                    if ask.get("steps"):                 # a step written anew: the steps after it have to be passed again too
                        lst[j + 1:] = [y if not isinstance(y, dict) else {k: v for k, v in y.items()
                                        if k not in ("ok_at", "sent_at", "sig_file", "sig_at", "sig_status", "sig_review")}
                                       for y in lst[j + 1:]]
                    break
            else:
                lst.append(p)
            data = {"pastes": lst}                          # a new pass — the coordinator's check has to be done again
            if p.get("agent"):                              # an owner's note ("-") keeps the checked mark
                data["checked_at"] = DEL
                data["unlocked_at"] = DEL                   # a new session text queues again — "Open out of turn" anew
            if ask.get("done"):                  # a card with a new text is open again
                data.update(done=False, done_at=DEL)
            patch("asks", aid, data)
        elif cmd == "checked":
            if not pos:
                raise IndexError
            for aid in pos:
                aid = _ident(aid, "card id")
                ask = cur("asks", aid)
                if ask is None:
                    # the card has already gone to data/archive.jsonl (done > KEEP_DONE_ASKS): the mark becomes a journal line,
                    # not an error of the whole file (a mistyped id once applied half a file); an unknown id is still an error (a typo)
                    old = archived_doc("asks", aid)
                    if old is None:
                        raise CompactError(f"no such card {aid!r}")
                    logop(L["m_checked_arch"].format(id=aid, title=old.get("title") or aid), "ok")
                    continue
                patch("asks", aid, {"checked_at": now})
                logop(L["m_checked"].format(id=aid, title=ask.get("title") or aid), "ok")
        elif cmd == "done":
            if not pos:
                raise IndexError
            for aid in pos:
                aid = _ident(aid, "card id")
                ask = need("asks", aid, "card")
                patch("asks", aid, {"done": True, "done_at": now})
                logop(L["m_done"].format(title=ask.get("title") or aid))
        elif cmd == "stream":
            sid = _ident(pos[0], "branch id")
            old = cur("streams", sid)
            name = pos[1] if len(pos) > 1 else None
            if old is None and not name:
                raise CompactError(f"a new branch needs a name; usage: {USAGE['stream']}")
            data = {}
            if name:
                data["name"] = name
            if "status" in kw:
                if kw["status"] not in STREAM_STATUS:
                    raise CompactError(f"status must be one of {', '.join(STREAM_STATUS)}")
                data["status"] = kw["status"]
            for k in ("now", "branch"):
                if k in kw:
                    data[k] = kw[k]
            if "order" in kw:
                data["order"] = _num(kw["order"], "order")
            if "parked" in kw:
                data["parked"] = True if kw["parked"].lower() not in ("0", "false", "no", "") else DEL
            stages = copy.deepcopy((old or {}).get("stages") or {})
            touched = False
            for k in STAGE_KEYS:
                if k in kw:
                    touched = True
                    s, _, t = kw[k].partition(":")
                    if not s:
                        stages.pop(k, None)
                        continue
                    if s not in STAGE_STATES:
                        raise CompactError(f"{k}: state must be one of {', '.join(STAGE_STATES)}")
                    stages[k] = {"s": s, "t": t} if t else {"s": s}
            if touched:
                data["stages"] = stages
            if old is None:
                data.setdefault("status", "wait")
                data.setdefault("order", next_order("streams"))
            patch("streams", sid, data)
        elif cmd == "brief":
            bid, title = pos[0], pos[1]
            if re.fullmatch(r"[a-z]", bid):      # a project letter: the id is built from the date
                base = f"{bid}b{now[5:7]}{now[8:10]}-{now[11:13]}{now[14:16]}"
                # two briefs in one minute (in one file or in a row) do not overwrite each other: …-1129, …-1129b, …-1129c
                bid, k = base, 0
                while cur("briefs", bid) is not None:
                    k += 1
                    if k > 25:
                        raise CompactError(f"too many briefs in one minute for {base!r} — give an explicit id")
                    bid = base + "bcdefghijklmnopqrstuvwxyz"[k - 1]
            _ident(bid, "brief id")
            data = {"title": title, "ts": stamp()}
            for k in ("verdict", "next", "ask"):
                if k in kw:
                    data[k] = kw[k]
            if "tone" in kw:
                data["tone"] = tone_of(kw)
            if block is not None:
                data["points"] = [re.sub(r"^\s*[-*•]\s*", "", ln).strip() for ln in block.split("\n") if ln.strip()]
            patch("briefs", bid, data, replace=True)
        elif cmd == "log":
            logop(pos[0], tone_of(kw))
        elif cmd == "del":
            if not pos:
                raise IndexError
            for path in pos:
                col, i = split_path(path)
                ops.append({"op": "delete", "path": f"{col}/{i}"})
                ov[(col, i)] = None

    i, n = 0, len(lines)
    while i < n:
        lineno = i + 1
        ln = lines[i].strip()
        i += 1
        if not ln or ln.startswith("#"):
            continue
        if ln == "end":
            break
        block = None
        if ln.endswith("<<<"):
            ln = ln[:-3].strip()
            buf = []
            while i < n and lines[i].strip() != ">>>":
                buf.append(lines[i])
                i += 1
            if i >= n:
                raise CompactError(f"line {lineno}: a '<<<' block has no closing '>>>'")
            i += 1
            block = "\n".join(buf).strip("\n")
        try:
            if ln == "raw" or ln.startswith("raw "):
                payload = json_loads(ln[3:].strip() or "null")
                ops.extend(payload if isinstance(payload, list) else [payload])
                continue
            toks = _tokens(ln)
            cmd, args = toks[0].lower(), toks[1:]
            if cmd not in USAGE:
                raise CompactError(f"unknown command {cmd!r}; known: {', '.join(USAGE)}")
            pos, kw = _split(cmd, args)
            try:
                _run(cmd, pos, kw, block)
            except IndexError:
                raise CompactError(f"not enough arguments; usage: {USAGE[cmd]}")
        except (CompactError, ValueError) as e:       # json.JSONDecodeError is a ValueError
            msg = str(e)
            raise CompactError(msg if msg.startswith("line ") else f"line {lineno}: {msg}")

    if not ops:
        raise CompactError("no commands in the file")
    return ops


# ---------- summary: a short retelling of the dashboard for the coordinator ----------
# data/digest.md is rewritten after every change. Reading costs a couple of KB instead of the whole state.json.

SYM = {"done": "✓", "run": "●", "owner": "◐", "fail": "✗", "wait": "○", "blocked": "!"}
PENDING = ("run", "owner", "fail", "blocked")
TONE_MARK = {"ok": "+", "warn": "~", "fail": "!", "info": " "}


def _cut(s, n=150) -> str:
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _tm(iso, now_ts) -> str:
    ts = parse_iso(iso)
    if ts is None:
        return "?"
    d = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
    n = dt.datetime.fromtimestamp(now_ts, dt.timezone.utc)
    return d.strftime("%H:%MZ") if d.date() == n.date() else d.strftime("%m-%d %H:%MZ")


def _pct(v) -> str:
    return "—" if not isinstance(v, (int, float)) else f"{int(v + 0.5)} %"


def _qflag(doc) -> str:
    # the "no login"/"parse failed" mark is fresh if there was no entry with figures after it (at newer than the flag)
    if not isinstance(doc, dict):
        return ""
    at = parse_iso(doc.get("at")) or 0
    if doc.get("login") is False and not at > (parse_iso(doc.get("login_at")) or 0):
        return f" · {L['d_login']}: {_cut(doc.get('login_reason'), 60)}"
    if doc.get("parse") is False and not at > (parse_iso(doc.get("parse_at")) or 0):
        return f" · {L['d_parse']}: {_cut(doc.get('parse_reason'), 60)}"
    return ""


def _byorder(coll: dict) -> list:
    def key(kv):
        try:
            return float(kv[1].get("order") or 0)
        except (TypeError, ValueError):
            return 0.0
    return sorted(coll.items(), key=key)


def _sigtxt(sig) -> str:
    return ",".join(sig) if isinstance(sig, list) else str(sig or "")


def agent_ask(docs: dict, aid: str, a: dict):
    """The card the session works on: the last text sent to it with its signal
    (expected or arrived), otherwise the last text sent to it at all; None — not found.
    The second value — the cards of amendments (`amend`) of this session sent later, if they are in other cards."""
    want = [x for x in (a.get("signal") if isinstance(a.get("signal"), list) else [a.get("signal")]) if isinstance(x, str) and x]
    got = a.get("signal_file") or ""
    best, any_ = (None, ""), (None, "")
    for kid, k in (docs.get("asks") or {}).items():
        for pz in k.get("pastes") or []:
            if not isinstance(pz, dict) or pz.get("agent") != aid or not pz.get("sent_at"):
                continue
            at = str(pz.get("sent_at"))
            sigs = [x for x in (pz.get("signal") if isinstance(pz.get("signal"), list) else [pz.get("signal")])
                    if isinstance(x, str) and x]
            if at > any_[1]:
                any_ = (kid, at)
            if any(x in want or (got and got.startswith(x)) for x in sigs) and at > best[1]:
                best = (kid, at)
    main, main_at = best if best[0] else any_
    amends = {}
    if main:
        for kid, k in (docs.get("asks") or {}).items():
            for pz in k.get("pastes") or []:
                at = str(pz.get("sent_at") or "") if isinstance(pz, dict) else ""
                if kid != main and isinstance(pz, dict) and pz.get("agent") == aid and pz.get("amend") and at > main_at and at > amends.get(kid, ""):
                    amends[kid] = at
    return main, sorted(amends, key=lambda k: amends[k])       # by send time: the last one at the end


def _cardtxt(card) -> str:
    main, amends = card
    if not main:
        return ""
    return f"{L['d_card']} {main}" + (f" + {L['d_amend']} {amends[-1]}" + (f" ({L['d_amends']}: {len(amends)})" if len(amends) > 1 else "") if amends else "")


def _reset(label, pct, resets, now_ts, at=None) -> str:
    if not isinstance(pct, (int, float)):
        return ""
    rs = parse_iso(resets)
    t_at = parse_iso(at)
    if rs is not None and rs < now_ts:
        if t_at is None or t_at < rs:       # the figure was written before the window reset — stale
            return f"{label} {_pct(pct)} ({L['d_stale'].format(t=_tm(resets, now_ts))})"
        return f"{label} {_pct(pct)}"       # the window is already reset, the figure newer: the past reset time is not shown
    return f"{label} {_pct(pct)}" + (f" ({L['d_resets']} {_tm(resets, now_ts)})" if rs is not None else "")


def _unsent_days(a: dict, now_ts: float) -> int:
    """Full days the oldest unfinished text of a "now" card has been waiting (0 — none, or under a day)."""
    if not re.match(r"(?i)(сейчас|now)", a.get("when") or ""):
        return 0
    waiting = [p for p in a.get("pastes") or [] if isinstance(p, dict) and not (p.get("sent_at") if p.get("agent") else p.get("ok_at"))]
    since = [parse_iso(p.get("added_at")) for p in waiting]   # a text without added_at is not counted — created_at may be a backfill
    since = [s for s in since if s is not None]
    return max(0, int((now_ts - min(since)) // 86400)) if since else 0


def build_digest(docs: dict, version: int, signals: list, now_ts: float, inbox_last=None, coord=None) -> str:
    meta = docs.get("meta", {})
    agents = docs.get("agents", {})
    out = [f"# {L['d_head']} · v{version} · {_tm(iso_from_ts(now_ts), now_ts)}"]
    full = docs                      # for after= conditions — all entries, even of paused projects
    paused = _paused(meta)
    if paused:                       # a paused project: its entries and mail are not shown in the summary
        docs = dict(docs)
        for col in ("asks", "agents", "streams", "briefs"):
            docs[col] = {k: v for k, v in (full.get(col) or {}).items() if _proj_of(k) not in paused}
        agents = docs.get("agents", {})
        hidden = {_project_info(meta, p).get("coord") for p in paused}
        hidden.discard("")
        if coord:
            coord = [c for c in coord if c.get("project") not in hidden]
        out.append(L["d_paused"].format(names=", ".join(_project_info(meta, p)["name"] for p in sorted(paused))))

    q = meta.get("quota") or {}
    qm = meta.get("quota-max") or {}
    parts = []
    def src_nm(s):
        return L["d_auto"] if s == "statusline" else (L["d_page"] if s == "userscript" else L["d_manual"])

    def wins_tail(doc, wins, labs):
        # windows may have different sources/marks — then source and age are listed by window;
        # with one we take the window mark, not the common one: a "same figures" refresh updates window marks, they must not diverge
        mix = {(doc.get(k + "_src") or doc.get("src"), doc.get(k + "_at") or doc.get("at"))
               for k in wins if doc.get(k) is not None}
        if not mix:
            return ""
        if len(mix) > 1:
            return " [" + ", ".join(f"{labs[k]}: {src_nm(doc.get(k + '_src') or doc.get('src'))} "
                                   f"{_tm(doc.get(k + '_at') or doc.get('at'), now_ts)}"
                                   for k in wins if doc.get(k) is not None) + "]"
        s, a = next(iter(mix))                                   # one source for all windows
        return f" [{src_nm(s)} {_tm(a, now_ts)}]"

    if q.get("daily") is not None or q.get("weekly") is not None or _qflag(q):
        tail = wins_tail(q, ("daily", "weekly"), {"daily": L["d_day"], "weekly": L["d_week"]})
        if not tail and q.get("at"):                             # no windows, only a mark — the common mark
            tail = f" ({src_nm(q.get('src'))} {_tm(q.get('at'), now_ts)})"
        parts.append(f"{L['d_gem']}: {L['d_day']} {_pct(q.get('daily'))} · {L['d_week']} {_pct(q.get('weekly'))}{_qflag(q)}{tail}")
    mx = [s for s in (_reset(L["d_5h"], qm.get("daily"), qm.get("daily_resets"), now_ts, qm.get("daily_at") or qm.get("at")),
                      _reset(L["d_week"], qm.get("weekly"), qm.get("weekly_resets"), now_ts, qm.get("weekly_at") or qm.get("at")),
                      f"Fable {L['d_week']} {_pct(qm.get('fable_weekly'))}" if qm.get("fable_weekly") is not None else "") if s]
    if mx or _qflag(qm):
        tail = wins_tail(qm, ("daily", "weekly", "fable_weekly"),
                         {"daily": L["d_5h"], "weekly": L["d_week"], "fable_weekly": "Fable"}) if mx else ""
        if not tail and qm.get("at"):                            # no windows, only a mark — the common mark
            tail = f" ({src_nm(qm.get('src'))} {_tm(qm.get('at'), now_ts)})"
        parts.append(f"{L['d_max']}: " + " · ".join(mx) + _qflag(qm) + tail)
    if parts:
        out.append(f"{L['d_quotas']}: " + " | ".join(parts))

    il = inbox_last or {}
    if il.get("file"):
        out.append(f"{L['d_inbox']}: {il['file']} — " + ("ok" if il.get("ok") else f"ERROR: {_cut(il.get('error'), 100)}")
                   + f" ({_tm(il.get('at'), now_ts)})")

    if coord:
        marked = [c for c in coord if c["mark"]]
        loose = [c for c in coord if not c["mark"] and c["files"]]
        total = sum(c["count"] for c in marked)
        if total or loose:
            out.append(f"\n## {L['d_mail']} ({total})")
            for c in marked:
                if c["count"]:
                    out.append(f"- {c['project']}: {c['count']} [{L['d_mail_mark']} {c['mark']}]: " + ", ".join(c["unread"][-6:])
                               + (" …" if c["count"] > 6 else ""))
            for c in loose:
                out.append(f"- {c['project']}: " + L["d_mail_nomark"].format(n=c["files"], p=c["project"]))
        else:
            out.append(L["d_mail_ok"])
        rv = next((c.get("rules_ver") for c in coord if c.get("rules_ver")), None)
        if rv:
            late = [c for c in coord if (c.get("rules") or 0) < rv or c.get("rules_bad")]
            behind = [c["project"] for c in late if not c.get("rules_bad")]
            bad = [c["project"] for c in late if c.get("rules_bad")]
            out.append(L["d_rules"].format(v=rv)
                       + (L["d_rules_behind"].format(who=", ".join(behind)) if behind else "")
                       + (L["d_rules_bad"].format(who=", ".join(bad)) if bad else "")
                       + ("" if late else L["d_rules_ok"]))

    asks = _byorder(docs.get("asks", {}))
    open_asks = [(i, a) for i, a in asks if not a.get("done")]
    stale = {i: d for i, a in open_asks for d in [_unsent_days(a, now_ts)] if d}
    locks = {i: after_state(full, a) for i, a in open_asks if a.get("after") and not a.get("unlocked_at")}
    fails = [i for i, (st, _) in locks.items() if st == "fail"]
    out.append(f"\n## {L['d_asks']} ({len(open_asks)}" + (f"; {L['d_stale_asks']}: {len(stale)}" if stale else "")
               + (f"; {L['d_cond_fails']}: {', '.join(fails)}" if fails else "") + ")")
    if not open_asks:
        out.append(L["d_none"])
    view = queue_view(docs)                 # sorted once for every text below
    for i, a in open_asks:                  # every open card: a cut would hide the newest ones (they go last by order)
        lk = ""
        if i in locks and locks[i][0] != "ok":
            lk = (f" ! {L['d_cond_fail']}: {'; '.join(locks[i][1])} — {L['d_rewrite']}" if locks[i][0] == "fail"
                  else f" [{L['d_locked']}: {'; '.join(locks[i][1])}]")
        elif a.get("unlocked_at"):
            lk = f" [{L['d_unlocked']} {_tm(a.get('unlocked_at'), now_ts)}]"
        out.append(f"- {i} [{_cut(a.get('when') or '—', 40)}] {_cut(a.get('title'), 100)}"
                   + (f" ! {L['d_unsent_days'].format(n=stale[i])}" if i in stale else "") + lk)
        for j, p in enumerate(a.get("pastes") or []):
            if not isinstance(p, dict):
                out.append(f"    · malformed entry [{L['d_unsent']}]")
                continue
            who = (agents.get(p.get("agent")) or {}).get("name") or p.get("agent") or L["d_copy"]
            st = (f"{L['d_sent']} {_tm(p.get('sent_at'), now_ts)}" if p.get("sent_at") else
                  f"{L['d_ok']} {_tm(p.get('ok_at'), now_ts)}" if p.get("ok_at") else L["d_unsent"])
            qb = "" if a.get("unlocked_at") else queue_block(docs, i, j, view)
            if qb:
                st += f"; {L['d_queued']} {qb}"
            if p.get("sig_file"):
                st += f"; {p['sig_file']}" + "".join(f" [{v}]" for v in (p.get("sig_status"), p.get("sig_review")) if v)
            out.append(f"    · «{_cut(p.get('label'), 40)}» → {who} [{st}]")
    n_done = sum(1 for _, a in asks if a.get("done"))
    if n_done:
        # done within a day — by id and time (coordinators may ask to send what was done long ago)
        recent = sorted(((parse_iso(a.get("done_at")) or 0, i, a.get("done_at")) for i, a in asks if a.get("done")), reverse=True)
        recent = [(i, at) for t, i, at in recent if t and now_ts - t <= DONE_RECENT_S][:DONE_RECENT_MAX]
        out.append(f"({L['d_done_cards']}: {n_done}"
                   + (f"; {L['d_done_recent']}: " + ", ".join(f"{i} {_tm(at, now_ts)}" for i, at in recent) if recent else "")
                   + ")")

    live = [(i, a) for i, a in _byorder(agents) if not is_archived(a)]
    out.append(f"\n## {L['d_sessions']}")
    groups = (("review", L["d_review"]), ("busy", L["d_busy"]), ("waiting", L["d_waiting"]))
    climit = claude_limit(docs, now_ts)
    for key, label in groups:
        rows = [(i, a) for i, a in live if (a.get("state") or "idle") == key]
        for i, a in rows:
            extra = ""
            if key == "busy":
                since_ts = parse_iso(a.get("since"))
                lim = (a.get("expect_h") if isinstance(a.get("expect_h"), (int, float)) and not isinstance(a.get("expect_h"), bool) and a.get("expect_h") > 0 else 3) * 3600          # the expected task time of its own, otherwise 3 h
                stale = since_ts is not None and now_ts - since_ts >= lim and not climit   # working longer than usual and no signal — stuck? (with an exhausted limit — waiting for the reset)
                card = _cardtxt(agent_ask(docs, i, a))
                extra = f" (since {_tm(a.get('since'), now_ts)}" + (f"; {card}" if card else "") + (f"; {L['d_waits']} {_sigtxt(a['signal'])}" if a.get("signal") else "") \
                        + (f"; {L['d_once']}" if a.get("autoarchive") else "") + ")" \
                        + (f" ⚠ {L['d_nosig'].format(h=int((now_ts - since_ts) // 3600))}" if stale else "") \
                        + (f" ⏸ {L['d_claude_limit'].format(w=climit[1], t=_tm(iso_from_ts(climit[0]), now_ts))}" if climit else "")
            elif key == "waiting":
                kind, why = agent_lock(full, i, a)      # pause is display-only: lock logic sees all records
                extra = f" 🔒 {L['d_sess_locked'].format(why=_cut(why, 100))}" if kind in ("lock", "fail") else f" ✓ {L['d_sess_met']}" if kind == "met" else ""
            elif key == "review" and a.get("done_at"):
                card = _cardtxt(agent_ask(docs, i, a))
                extra = f" ({_tm(a.get('done_at'), now_ts)}" + (f"; {card}" if card else "") + (f"; {a['signal_file']}" if a.get("signal_file") else "") + (f" [{a['signal_status']}]" if a.get("signal_status") else "") + ")"
            out.append(f"- {label}: {i} {a.get('name') or ''}" + (f" — {_cut(a.get('task'), 80)}" if a.get("task") else "") + extra)
    free = [(i, a) for i, a in live if (a.get("state") or "idle") not in ("review", "busy", "waiting")]
    if free:
        out.append(f"- {L['d_free']}: " + ", ".join(f"{i} {a.get('name') or ''}" for i, a in free))
    n_arch = sum(1 for a in agents.values() if is_archived(a))
    if n_arch:
        out.append(f"({L['d_archived']}: {n_arch})")
    fin = [(i, a) for i, a in agents.items()    # archived by a signal (or "Done" on a one-shot): archive clears done_at
           if is_archived(a) and (parse_iso(a.get("done_at")) or 0) > now_ts - 86400]
    if fin:
        out.append(f"{L['d_finished']}:")
        for i, a in sorted(fin, key=lambda kv: str(kv[1].get("done_at") or ""), reverse=True)[:8]:
            out.append(f"  · {i} {a.get('name') or ''} — {a.get('signal_file') or '—'} ({_tm(a.get('done_at'), now_ts)})")

    streams = _byorder(docs.get("streams", {}))
    act = [(i, s) for i, s in streams
           if not (s.get("parked") or (s.get("status") == "done"
                                       and not any((g or {}).get("s") in PENDING for g in (s.get("stages") or {}).values())))]
    out.append(f"\n## {L['d_branches']} ({len(act)})")
    if not act:
        out.append(L["d_none"])
    for i, s in act:      # all active branches: with [:15] some branches did not get into the summary (21.11)
        chain = " ".join(f"{k}{SYM.get(g.get('s'), '○')}" for k in STAGE_KEYS
                         for g in [(s.get("stages") or {}).get(k)] if g and g.get("s") != "skip")
        out.append(f"- {i} {s.get('name') or ''} [{s.get('status') or '—'}] {chain}" + (f" | {_cut(s['branch'], 40)}" if s.get("branch") else ""))
        if s.get("now"):
            out.append(f"    {L['d_now']}: {_cut(s['now'], 110)}")
    n_park = len(streams) - len(act)
    if n_park:
        out.append(f"({L['d_parked']}: {n_park})")

    briefs = sorted(docs.get("briefs", {}).items(), key=lambda kv: str(kv[1].get("ts") or ""), reverse=True)
    if briefs:
        bid, b = briefs[0]
        who = _project_info(meta, bid[:1])["name"]   # whose brief — the project coordinator by the id letter
        out.append(f"\n## {L['d_brief']} ({who}): {bid} — {_cut(b.get('title'), 80)}" + (f" [{b['verdict']}]" if b.get("verdict") else ""))
        for p in (b.get("points") or [])[:5]:
            out.append(f"- {_cut(p, 110)}")
        if b.get("next"):
            out.append(f"{L['d_next']}: {_cut(b['next'], 110)}")
        if b.get("ask"):
            out.append(_cut(b["ask"], 110))

    if signals:
        out.append(f"\n## {L['d_signals']}")
        for s in signals[:8]:
            who = next((i for i, a in agents.items() if a.get("signal") and signal_match(s["name"], a["signal"])), None)
            out.append(f"- {s['name']} {_tm(s['at'], now_ts)}" + (f" [{s['status']}]" if s.get("status") else "") + (f" → {who}" if who else ""))

    lg = sorted(docs.get("log", {}).values(), key=lambda v: str(v.get("ts") or ""), reverse=True)[:6]
    if lg:
        out.append(f"\n## {L['d_log']}")
        for e in lg:
            out.append(f"{_tm(e.get('ts'), now_ts)} {TONE_MARK.get(e.get('tone'), ' ')} {_cut(e.get('text'), 110)}")
    return "\n".join(out) + "\n"


_digest_last = [""]
_digest_written = [0]


digest_lock = threading.Lock()


def _write_digest_file(text: str) -> None:
    tmp = DIGEST_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:    # Path.write_text(newline=) exists only in Python 3.10+
        f.write(text)
    for _ in range(50):
        try:
            os.replace(tmp, DIGEST_FILE)
            return
        except PermissionError:
            time.sleep(0.1)


# ---------- quotas for agents: <agents>/quota/pult.json ----------
# An agent (Devin on its VM) does not open the dashboard — neither the page nor the API: they are on this machine only. It sees the agents folder
# (where it also places signals), so the server writes a small file there: window percentages, reset time and measurement time —
# nothing about cards, sessions and other projects. Before ai-review the agent checks whether a window is at 100 %.

QUOTA_OUT_ABOUT = ("Pult quota for agents, read-only. A window is at its limit when pct >= 100 and resets is later than now. "
                   "resets in the past: the window has reset, pct is old. at older than 10 min, or no window: unknown — run as usual.")
_QUOTA_OUT_MAP = (
    ("claude", "meta", "quota-max", (("five_hour", "daily", "daily_resets"), ("week", "weekly", "weekly_resets"),
                                     ("fable_week", "fable_weekly", "weekly_resets"))),   # the Fable reset is weekly
    ("devin", "meta", "quota", (("day", "daily", "daily_reset"), ("week", "weekly", "weekly_reset"))),
)
_quota_out_last = [None]
_quota_out_err = [None]
_quota_out_written = [0]
_out_seq = [0]
quota_out_lock = threading.Lock()


def quota_out_file() -> Path:
    return Path(QUOTA_OUT_ENV) if QUOTA_OUT_ENV else QUOTA_MAX_FILE.parent / "pult.json"


def build_quota_out(docs: dict) -> dict:
    """Only numbers and times from meta/quota-max and meta/quota — a whitelist of fields."""
    def s(v):
        return v if isinstance(v, str) and len(v) <= 40 else None
    out = {"about": QUOTA_OUT_ABOUT}
    for who, col, did, wins in _QUOTA_OUT_MAP:
        q = (docs.get(col) or {}).get(did) or {}
        group = {}
        for name, key, rkey in wins:
            v = q.get(key)
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                continue
            w = {"pct": v, "at": s(q.get(key + "_at")) or s(q.get("at")), "src": s(q.get(key + "_src")) or s(q.get("src")),
                 "resets": s(q.get(rkey))}
            if q.get(rkey + "_approx") is True:
                w["resets_approx"] = True
            if key == "fable_weekly":
                w["resets_with"] = "week"
            group[name] = w
        out[who] = group
    return out


def prepare_quota_out(docs: dict):
    """Quota-out snapshot collected under the state lock; the network file write happens after the lock."""
    _out_seq[0] += 1
    seq = _out_seq[0]
    f = quota_out_file()
    data = build_quota_out(docs)
    body = json.dumps(data, ensure_ascii=False, sort_keys=True)
    return f, data, body, seq


def write_quota_out(prepared=None) -> None:
    """Rewrite <agents>/quota/pult.json if the figures changed. Does not raise; a failure is one line in server.log."""
    try:
        if prepared is None:
            with lock:
                prepared = prepare_quota_out(state.get("docs") or {})
        f, data, body, seq = prepared
        with quota_out_lock:
            if seq < _quota_out_written[0]:
                return
            if body == _quota_out_last[0] and f.exists():
                _quota_out_written[0] = seq
                return
            f.parent.mkdir(exist_ok=True)                 # only the last folder: without the agents folder an error line goes to server.log
            tmp = f.with_name(f.name + ".tmp")
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                json.dump(dict(data, written=utc_now()), fh, ensure_ascii=False, indent=1)
                fh.write("\n")
            for _ in range(50):
                try:
                    os.replace(tmp, f)
                    break
                except PermissionError:                   # the file is being read over the network right now — wait
                    time.sleep(0.1)
            else:
                raise PermissionError(f"{f} is busy")
            _quota_out_last[0] = body
            _quota_out_written[0] = seq
            _quota_out_err[0] = None
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        if msg != _quota_out_err[0]:
            _quota_out_err[0] = msg
            log(f"quota for agents ({f}): {msg}")


def prepare_digest_locked():
    """Digest and quota snapshots while the state lock is held; file writes are done after it."""
    quota_job = prepare_quota_out(state.get("docs") or {})
    now_ts = time.time()
    text = build_digest(state["docs"], state["version"], signals_list(), now_ts, state.get("inbox_last"), _mail["cur"][0])
    return quota_job, text, quota_job[3]


def write_digest(prepared=None) -> None:
    """Rewrite data/digest.md if the text changed. Does not raise; on failure the file keeps an error line instead of silently stale text."""
    try:
        if prepared is None:
            with lock:
                prepared = prepare_digest_locked()
        quota_job, text, seq = prepared
        write_quota_out(quota_job)
        body = text.split("\n", 1)[1]
        with digest_lock:
            if seq < _digest_written[0]:
                return
            if body == _digest_last[0] and DIGEST_FILE.exists():
                _digest_written[0] = seq
                return
            _write_digest_file(text)
            _digest_last[0] = body
            _digest_written[0] = seq
    except Exception as e:  # noqa: BLE001
        log(f"write_digest:\n{traceback.format_exc()}")
        try:
            with digest_lock:
                _digest_last[0] = ""
                _write_digest_file(f"# {L['d_head']}: ERROR\n{type(e).__name__}: {e}\n(server.log)\n")
        except Exception:  # noqa: BLE001
            pass


# ---------- Claude limits from the status-line script ----------
# tools/statusline-quota.js writes agents/quota/max.json while a Claude Code session runs; the server copies
# the numbers into meta/quota-max (an entry typed on the page later than the file stays in place; only a window
# whose numbers changed in the file since its previous version is written — a window the script left alone keeps
# the value typed by hand).

_quota_seen = [None]
_quota_prev = [None]   # previous file content: only a changed window gets onto the board


def _check_quota_file() -> None:
    try:
        st = QUOTA_MAX_FILE.stat()
    except OSError:
        return
    key = (st.st_mtime_ns, st.st_size)
    if key == _quota_seen[0]:
        return
    _quota_seen[0] = key
    try:
        rec = json_loads(QUOTA_MAX_FILE.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return
    if not isinstance(rec, dict):
        return
    now_win = {}
    for field, window in (("daily", "five_hour"), ("weekly", "seven_day")):
        w = rec.get(window)
        if isinstance(w, dict) and isinstance(w.get("pct"), (int, float)) and 0 <= w["pct"] <= 100:
            now_win[field] = (int(w["pct"] + 0.5), w.get("resets_at") or None)
    prev = _quota_prev[0]
    data = {}
    at = rec.get("at") if parse_iso(rec.get("at")) is not None else iso_from_ts(st.st_mtime)
    at_ts = parse_iso(at)
    clamped = at_ts > time.time()
    if clamped:
        at = utc_now()                          # the writer clock is ahead — count by the server, as in /api/quota
        at_ts = time.time()
    for field, (pct, resets) in now_win.items():
        # into parsing — changed windows and those whose mark is due for a refresh (prev keeps the file-reading mark:
        # a live status line does not "age" — like a repeat of the same figures from the page in apply_quota).
        # A clamped mark does not count as a new observation — otherwise the writer fast clock would every 10 minutes
        # refresh _at of long-unchanged windows (like not clamped in apply_quota)
        p = (prev or {}).get(field)
        if p is None or p[0] != (pct, resets) or (not clamped and at_ts - p[1] >= QUOTA_REFRESH_S):
            data[field] = (pct, resets)
    if not data:
        return
    with lock:      # freshness by window and write in one block: no page report can wedge in;
                    # (apply_ops under lock also writes to disk — HTTP threads wait for the file read; this is a deliberate price
                    #  for integrity: without the common block check and write would race)
        # (lock — RLock: apply_ops below takes the same one for writing)
        curdoc = state["docs"].get("meta", {}).get("quota-max") or {}
        cur_at = parse_iso(curdoc.get("at")) or 0
        out = {}
        for field, (pct, resets) in data.items():
            win_at = _win_at(curdoc, cur_at, field)
            if win_at > at_ts:
                continue                            # the window is newer anyway — skip it, the base is written regardless
            if curdoc.get(field) == pct:
                manual = curdoc.get(field + "_src") == "manual"
                # a manual window _at is when the owner entered it, we do not refresh it: otherwise the card would lie
                # "manual · just now" without input. The reset from the file is honest data, we write it to the manual one too
                if (manual or win_at > at_ts - QUOTA_REFRESH_S) and curdoc.get(field + "_resets") == resets:
                    continue                            # nothing to do — number, reset and mark in place
                if not manual:
                    out[field + "_at"] = at                # the number confirmed — the mark of a live observation
                    out[field + "_src"] = "statusline"
                if curdoc.get(field + "_resets") != resets:
                    out[field + "_resets"] = resets or DEL   # the reset is honest data, we write it to the manual window too
            else:
                # a manual window yields only to a real change of the number in the file, not to a refresh of the same
                # number mark — otherwise the owner entry would live only until the next QUOTA_REFRESH_S.
                # q is None — the first read after start: we take the file number as the base but do not touch the manual one —
                # otherwise every dashboard restart would overwrite the entry with the old number from max.json
                q = (prev or {}).get(field)
                if curdoc.get(field + "_src") == "manual" and (q is None or q[0][0] == pct):
                    continue
                out[field] = pct
                out[field + "_at"] = at
                out[field + "_src"] = "statusline"
                out[field + "_resets"] = resets or DEL
            out[field + "_resets_approx"] = DEL              # the status line entry is exact, we do not keep another "≈"
        # everything read counts as the base — both written and skipped by mark/manual: otherwise a window
        # judged "newer" would not get into prev, and the next number change would again come with q is None
        new_prev = dict(prev or {})
        for f in data:
            new_prev[f] = (now_win[f], at_ts)
        if not out:
            _quota_prev[0] = new_prev
            return
        if at_ts > cur_at:
            out["at"], out["src"] = at, "statusline"
            _pin_orphans(curdoc, ("daily", "weekly"), "claude", out, at)
        try:
            apply_ops([{"op": "merge", "path": "meta/quota-max", "data": out}], "quota file", defer_write=True)
        except Exception:
            if _quota_seen[0] == key:       # not to swallow the only attempt: the next pass repeats the same file
                _quota_seen[0] = None
            raise
        _quota_prev[0] = new_prev             # "read" — only after a successful write: an exception
        # above would have left the windows marked, and they would not repeat until the file changes
    shown = {k: ("DEL" if v is DEL else v) for k, v in out.items()}
    log(f"quota-max from {QUOTA_MAX_FILE.name}: {shown}")


def check_quota_file() -> None:
    with lock:
        before = state.get("version")
    _check_quota_file()
    with lock:
        changed = state.get("version") != before
    if changed:
        write_digest()


# ---------- limits from pages: POST /api/quota from the userscript ----------
# The same checks as /api/ops (Host + X-Pult). Origin is not checked separately: GM_xmlhttpRequest sends it
# inconsistently (page origin, extension origin or none at all — depends on the manager and its settings),
# and a foreign page cannot set the X-Pult header without an OPTIONS preflight anyway.
QUOTA_DOC = {"claude": "quota-max", "devin": "quota"}            # source → document meta/<id>
_QUOTA_WINS = ("daily", "weekly")                                # figure windows — the same for both sources
# the script does not send fable_weekly (the limits page has no percentage for it — "Fable reset" is a reset
# offer): it is not in the schema — the Fable window is manual only, as the card and the summary read it
QUOTA_TS = {"claude": ("daily_resets", "weekly_resets"), "devin": ("daily_reset", "weekly_reset")}
# reset time fields: Claude — *_resets (what max.json/the form writes), Devin — *_reset (what the card reads)
_QUOTA_APPROX = {"claude": ("daily_resets_approx", "weekly_resets_approx"),
                 "devin": ("daily_reset_approx", "weekly_reset_approx")}   # "≈" — a reset from a rough "in N"
QUOTA_REQ = {"devin": ("daily", "weekly")}                       # required report windows: Devin — both figures at once
BUSY_NOSIG_S = 3 * 3600        # "working" longer than 3 h (or its own expect=) without a signal — the "look into the chat" mark (e.g. the agent stopped right after the text)
QUOTA_REFRESH_S = 60           # a repeat of the same figures with a newer mark refreshes the window mark at most once a minute (the script updates the limits page once a minute, the age on the card is the age of the check)
QUOTA_KEYS = {"source", "at", "login", "parse"}
_QUOTA_FLAG_REASON = {"login": "sign-in page — not signed in",
                      "parse": "could not parse the limits page"}


def _win_of(k: str) -> str:
    """Window name by the reset field or its "≈": daily_resets_approx → daily."""
    return re.sub(r"_resets?(_approx)?$", "", k)


def _win_at(doc, doc_at, field):
    """Effective window mark: its own <window>_at; no mark — the common document mark (a window with a figure) or 0 (writing is fine)."""
    win_at = parse_iso(doc.get(field + "_at"))
    if win_at is None:
        return doc_at if doc.get(field) is not None else 0
    return win_at


def _pin_orphans(cur, nums, src, out, at_iso):
    """A window with a value but without its own <window>_at/<window>_src would receive the new common at/src as its own —
    a manually entered week-old fable_weekly would look like "auto from the page · just now".
    We pin the old common marks to such a window — the manual form does the same (pin). The source is
    the common src of the document, not the name of the new writer: without src the window counts as "manual" by qsrc."""
    for w in tuple(nums) + (("fable_weekly",) if src == "claude" else ()):
        if cur.get(w) is not None and cur.get(w + "_at") is None and w + "_at" not in out:
            out[w + "_at"] = cur.get("at") or at_iso
            out[w + "_src"] = cur.get(w + "_src") or cur.get("src") or "manual"


def _apply_quota(payload) -> dict:
    """A userscript report from the limits page → merge into meta/quota*.
    "No login" → login:false, "parse failed" → parse:false — in both the figures are untouched.
    A field with a null value removes the entry (the window exists, no data); a missing field does not touch the entry.
    Every figure has its own time and source (<field>_at, <field>_src): a report without a window does not take over its marks."""
    if not isinstance(payload, dict):
        raise ValueError("an object is required")
    src = payload.get("source")
    if src not in QUOTA_DOC:
        raise ValueError(f"source must be claude|devin, got {src!r}")
    nums, tss, aps = _QUOTA_WINS, QUOTA_TS[src], _QUOTA_APPROX[src]
    extra = set(payload) - (QUOTA_KEYS | set(nums) | set(tss) | set(aps))
    if extra:
        raise ValueError(f"extra fields: {sorted(extra)}")
    at = parse_iso(payload.get("at"))
    if at is None:
        raise ValueError("at must be an ISO time")
    clamped = at > time.time()                                  # the tab clock is fast — the mark is no proof of a new epoch
    at_iso = utc_now() if clamped else iso_from_ts(at)          # the tab clock is ahead — count by the server
    path = "meta/" + QUOTA_DOC[src]
    flag = "login" if payload.get("login") is False else "parse" if payload.get("parse") is False else ""
    if flag or "login" in payload or "parse" in payload:
        if not flag or "login" in payload and "parse" in payload or any(k in payload for k in nums + tss + aps):
            raise ValueError('"no data" is only login/parse: false')
        # the mark text is a fixed server set, not a client string: reason goes into the summary,
        # which coordinators read — free text from outside is not let in there
        other = "parse" if flag == "login" else "login"          # the flags are mutually exclusive: a fresh one removes the old
        data = {flag: False, flag + "_reason": _QUOTA_FLAG_REASON[flag], flag + "_at": at_iso,
                other: DEL, other + "_reason": DEL, other + "_at": DEL}
    else:
        data = {}
        for k in nums:
            if k not in payload:
                continue
            v = payload[k]
            if v is None:
                data[k] = DEL
            elif isinstance(v, bool) or not isinstance(v, (int, float)) or not (0 <= v <= 100):
                raise ValueError(f"{k} must be a number 0-100")
            else:
                data[k] = int(v + 0.5)
        for k in nums:
            if data.get(k) is DEL:                       # the window is removed — its reset goes with it
                for t in tss + aps:                      # (including when the report sent a reset with a null window)
                    if _win_of(t) == k:
                        data[t] = DEL
        dropped = set()                                   # resets beyond the horizon — their "≈" is skipped too
        for k in tss:
            if k not in payload:
                continue
            # the reset time belongs to its window: a reset is bound only to the NUMBER of a window from the same
            # report (otherwise the reset would hang on a figure of another source — or be orphaned with a null window)
            win = _win_of(k)
            if not isinstance(data.get(win), int):
                raise ValueError(f"{k} is only accepted together with the number {win}")
            v = payload[k]
            if v is None:
                data[k] = DEL
            elif isinstance(v, str) and parse_iso(v) is not None:
                rts = parse_iso(v)
                # normalized ISO; the horizon is a month, this is protection against garbage like "year 9999",
                # not an exact border: an honest "in 1 week" + the rough upper bound of the script gives ~14 days.
                # Beyond the horizon the reset is simply dropped, the report not rejected — a 400 would kill
                # the percentages together with the reset (deadKey until the text changes)
                if rts <= time.time() + 31 * 86400:
                    data[k] = iso_from_ts(rts)
                else:
                    dropped.add(k)
                    log(f"/api/quota {src}: {k} beyond the one-month horizon — the reset is dropped")
            else:
                raise ValueError(f"{k} must be an ISO time")
        for k in aps:
            if k not in payload:
                continue
            # the "≈" annotates a reset from the same report — without a reset (let alone without the window number)
            # the mark has nowhere to hang, so it is accepted only together with its time
            rk = re.sub(r"_approx$", "", k)
            if rk in dropped:
                continue                                   # the reset itself was not written — the mark is not hung either
            if not isinstance(data.get(rk), str):
                raise ValueError(f"{k} is only accepted together with {rk}")
            if not isinstance(payload[k], bool):
                raise ValueError(f"{k} must be boolean")
            data[k] = payload[k]
        if not any(isinstance(data.get(k), int) for k in nums):
            raise ValueError('no quota number — send login/parse: false for "no data"')
        for k in QUOTA_REQ.get(src, ()):
            if not isinstance(data.get(k), int):
                raise ValueError(f"{k} is required for source={src}")
        # marks/source/flag removal are not put into data — out collects them by the freshness results below
    with lock:      # the freshness check by window and the write — in one block: no max.json read can wedge in
        # (lock — RLock: apply_ops below takes the same one for writing)
        cur = state["docs"].get("meta", {}).get(QUOTA_DOC[src]) or {}
        cur_at = parse_iso(cur.get("at")) or 0
        at_ts = parse_iso(at_iso) or at
        if flag:
            # the "no data" mark competes with a fresh figure entry and with an equally fresh flag
            base = max(cur_at, parse_iso(cur.get("login_at")) or 0, parse_iso(cur.get("parse_at")) or 0)
            if base > at_ts:
                log(f"/api/quota {src}: {flag} skipped — in {path} the record is newer")
                return {"path": path, "skipped": "a newer record exists"}
            same = all(cur.get(k) == (None if v is DEL else v) for k, v in data.items() if not k.endswith("_at"))
            if same:
                # the same flag is refreshed only when it is hidden by a newer entry — otherwise "no login" cannot be brought back
                flag_at = parse_iso(cur.get(flag + "_at")) or 0
                if cur_at > flag_at:
                    apply_ops([{"op": "merge", "path": path, "data": {flag + "_at": at_iso}}], "quota", defer_write=True)
                    return {"path": path}            # there was a write — not "unchanged" (the script logs the skip)
                return {"path": path, "skipped": "unchanged"}
            apply_ops([{"op": "merge", "path": path, "data": data}], "quota", defer_write=True)
            return {"path": path}
        # a report with figures is by itself proof that parsing works: at is the epoch mark
        # (the time the figures changed), not the observation time, so "parse failed" is removed
        # without comparing marks — otherwise a report with an old epoch would never remove it
        flag_cleared = parse_iso(cur.get("parse_at")) is not None    # there will be a write — do not answer "unchanged" later
        # the removal goes into the same write as the figures (below) — otherwise two versions and an intermediate state
        flag_data = {"parse": DEL, "parse_reason": DEL, "parse_at": DEL} if flag_cleared else {}
        # figures: freshness is decided by each window separately — a window has its own <window>_at mark; windows without a value —
        # zero (writing is fine). A report of an aged window is dropped, the rest is written.
        kept = {}
        for k, v in data.items():                                  # in data — only the fields of windows and their resets
            win = _win_of(k)                                       # *_resets/_reset and their "≈" follow their window
            if _win_at(cur, cur_at, win) > at_ts:
                continue                                           # this window is newer anyway — the field is skipped
            kept[k] = v
        if not kept:
            if flag_data:
                apply_ops([{"op": "merge", "path": path, "data": flag_data}], "quota", defer_write=True)
            log(f"/api/quota {src}: skipped — in {path} all windows are newer")
            return {"path": path} if flag_cleared else {"path": path, "skipped": "a newer record exists"}
        out = {}
        for k, v in kept.items():
            out[k] = v
            if k in nums:
                out[k + "_at"] = DEL if v is DEL else at_iso       # the window has its own mark and source
                out[k + "_src"] = DEL if v is DEL else "userscript"
                if v is not DEL:
                    rk = next((t for t in tss if _win_of(t) == k), None)
                    # a report without a reset: another reset is removed only when the window figure is really new —
                    # the same figure seen again keeps the other reset time (it is about this same window)
                    if rk is not None and rk not in kept and cur.get(k) != v:
                        out[rk] = out[rk + "_approx"] = DEL         # the other reset is removed together with its "≈"
        for t in tss:
            # the reset and its "≈" are written and removed together: a new time (exact or reset removal)
            # without a mark of its own removes the other "≈", otherwise the card keeps the mark of another source
            if t in kept and t + "_approx" not in kept:
                out[t + "_approx"] = DEL
        # "no login" is removed only for a report not older than the mark: figures after the login come with a new epoch,
        # and an old report (epoch before the failure) must not pretend to be a login. "parse" is removed above — accepting a report
        # with figures is a successful parse.
        if parse_iso(cur.get("login_at")) is not None and at_ts >= parse_iso(cur.get("login_at")):
            out["login"] = out["login_reason"] = out["login_at"] = DEL
        if at_ts > cur_at:                                         # the common document mark belongs to the freshest writer
            out["at"], out["src"] = at_iso, "userscript"
        same = all(cur.get(k) == (None if v is DEL else v) for k, v in out.items()
                   if k != "at" and not k.endswith("_at"))
        if same:
            # the same figures with a noticeably newer epoch (the tab reloaded and saw them again) —
            # refresh the window marks once per QUOTA_REFRESH_S: the age on the card is the age of the observation,
            # otherwise a fresh max.json would win against a fresh observation. Repeats inside the epoch do not get here:
            # they have the same at mark
            upd = {k + "_at": at_iso for k, v in kept.items()
                   if k in nums and v is not DEL                          # a mark without a figure is an orphan, not written
                   and cur.get(k + "_src") != "manual"                    # a manual _at is the moment of entry
                   and at_ts - _win_at(cur, cur_at, k) >= QUOTA_REFRESH_S
                   and not clamped}         # a clamped mark is not a new epoch: otherwise a tab with
                                            # a fast clock would eternally "refresh" old figures
            if not upd:
                if flag_data:
                    apply_ops([{"op": "merge", "path": path, "data": flag_data}], "quota", defer_write=True)
                return {"path": path} if flag_cleared else {"path": path, "skipped": "unchanged"}
            if at_ts > cur_at:
                upd["at"], upd["src"] = at_iso, "userscript"   # the common mark is refreshed by this writer — and the source is theirs too
                _pin_orphans(cur, nums, src, upd, at_iso)
            upd.update(flag_data)
            apply_ops([{"op": "merge", "path": path, "data": upd}], "quota", defer_write=True)
            return {"path": path}
        if at_ts > cur_at:
            _pin_orphans(cur, nums, src, out, at_iso)
        out.update(flag_data)
        apply_ops([{"op": "merge", "path": path, "data": out}], "quota", defer_write=True)  # a repeat with the same mark is idempotent
    return {"path": path}


def apply_quota(payload) -> dict:
    with lock:
        before = state.get("version")
    result = _apply_quota(payload)
    with lock:
        changed = state.get("version") != before
    if changed:
        write_digest()
    return result


# ---------- coordinator mail: unread messages in coord/to-<project>/ ----------
# A message is a file coord/to-<project>/<YYYYMMDD-HHMM UTC>-<from>-<subject>.md. The project coordinator marks what is read
# with one line in coord/status/<project>.md: "Read until: YYYYMMDD-HHMM" (the mark of the last read message;
# messages of the same minute count as read if the file is not newer than the status itself). The server only reads these files.

MAIL_NAME = re.compile(r"^(\d{8}-\d{4})-.+\.md$")
MAIL_MARK = re.compile(r"^[ \t>*+-]*(?:read until|прочитано до)[ \t]*:[ \t]*`?(\d{8}-\d{4})`?[ \t]*$", re.I | re.M)
MAIL_EVERY = 10.0     # seconds between scans (a folder listing and a few small reads)
MAIL_KEEP = 12        # newest unread names per project

# Live rules between releases: coord/rules.md, "Version: N" in the header; the coordinator marks what is read with a
# "Rules: vN" line in their status. In the summary — who has not read the latest version yet (instead of mailing everyone about every rule).
RULES_VER = re.compile(r"^[ \t>*+-]*(?:версия|version)[ \t]*:[ \t]*v?(\d{1,4})\b", re.I | re.M)
# A note after the number is allowed: "Rules: v1 (read 25.11 01:30)", "Rules: v1 — …";
# the tail — only after a bracket, dash, comma or semicolon: "Rules: 12 items" is not a mark.
RULES_MARK = re.compile(r"^[ \t>*+-]*(?:правила|rules)[ \t]*:[ \t]*`?v?(\d{1,4})`?(?=[ \t]*(?:$|[(\[—–,;-]))", re.I | re.M)
RULES_LINE = re.compile(r"^[ \t>*+-]*(?:правила|rules)[ \t]*:.*$", re.I | re.M)   # any "Rules: …" line — for "not recognized"

MAIL_STATUS_MAX = 1 << 20   # how many bytes of the status file are read (from the end: the last mark line wins anyway)

# (list, revision) are replaced as one tuple: a reader never sees the list of one scan with the revision of another
_mail = {"at": 0.0, "cur": (None, "")}


def _read_tail(path: Path, cap: int = MAIL_STATUS_MAX):
    """The text of the status file and its modification time (both from one open file: no edit between them); a file bigger than cap is read from the end."""
    with open(path, "rb") as f:
        st = os.fstat(f.fileno())
        size = st.st_size
        cut = size > cap
        if cut:
            f.seek(size - cap)
        data = f.read(cap)
    if cut:
        data = data.split(b"\n", 1)[-1]       # the first line is most likely cut in the middle
    return data.decode("utf-8-sig", "replace").replace("\r\n", "\n").replace("\r", "\n"), st.st_mtime      # a status file saved on Windows has CRLF


def scan_coord():
    """[{project, files, mark, count, unread: [latest names]}] or None if there is no coord folder."""
    try:
        dirs = sorted(p for p in COORD.iterdir() if p.name.startswith("to-") and len(p.name) > 3 and p.is_dir() and not p.is_symlink())
    except OSError:
        return None
    out = []
    try:
        with open(COORD / "rules.md", "rb") as f:     # the number is in the file header: read the beginning (not the tail — otherwise the header of a big file would be lost)
            head = f.read(4096).decode("utf-8-sig", "replace")
        m = RULES_VER.search(head)
        rules_ver = int(m.group(1)) if m else None
    except OSError:
        rules_ver = None
    for d in dirs:
        proj = d.name[3:]
        try:
            names = sorted(n for n in os.listdir(d) if MAIL_NAME.match(n))
        except OSError:
            continue
        status = COORD / "status" / (proj + ".md")
        mark, smtime, rmark, rbad = None, None, None, False
        try:
            text, smtime = _read_tail(status)
            text = text.replace("\r\n", "\n").replace("\r", "\n")   # Windows CRLF does not break the rules mark
            found = MAIL_MARK.findall(text)
            if found:
                mark = found[-1]
            rf = RULES_MARK.findall(text)
            if rf:
                rmark = int(rf[-1])
            rl = RULES_LINE.findall(text)
            rbad = bool(rl) and not RULES_MARK.match((rl[-1] or "").rstrip(chr(13)))    # the last "Rules: …" line not in the form — "not recognized", not "not read"
        except OSError:
            pass
        unread = []
        if mark:
            for n in names:
                stamp = MAIL_NAME.match(n).group(1)
                if stamp > mark:
                    unread.append(n)
                elif stamp == mark and smtime is not None:      # same minute: a file counts as unread only if it arrived after the last status write
                    try:
                        if (d / n).stat().st_mtime > smtime:
                            unread.append(n)
                    except OSError:
                        pass
        out.append({"project": proj, "files": len(names), "mark": mark, "count": len(unread), "unread": unread[-MAIL_KEEP:],
                    "rules": rmark, "rules_bad": rbad, "rules_ver": rules_ver})
    return out


def check_coord() -> None:
    now = time.time()
    if now - _mail["at"] < MAIL_EVERY:
        return
    _mail["at"] = now
    lst = scan_coord()
    rev = "" if lst is None else hashlib.sha256(json.dumps(lst, sort_keys=True).encode("utf-8")).hexdigest()[:8]    # the same across runs
    _mail["cur"] = (lst, rev)


# ---------- coordinator inbox ----------

_stuck: dict = {}    # failed files that could not be moved: name -> mtime (so one error is not repeated every second)
_first_seen: dict = {}   # an inbox file's name → (mtime, size, first sight) for a file time in the future (the
                         # writer's clock ahead): it does not hold the queue — the age counts from the first sight of
                         # this version, and a rewrite (another mtime or size) starts the sight over


def _inbox_mark(info: dict) -> None:
    """inbox_last and inbox_done for a finished file; the caller holds the state lock and saves after this — alone, or with
    the apply of the same file, so state.json.bak stays the state from before that file, not a half-written mark."""
    info["state_version"] = state["version"]
    state["inbox_last"] = dict(info)
    if info["ok"]:
        names = state["inbox_done"]
        names.append(info["file"])
        del names[:-KEEP_INBOX_NAMES]


def finish_inbox(p: Path, ok: bool, err, res, info=None) -> None:
    if info is None:            # no save happened for this file yet (a refusal): the mark and the save are made here
        info = {"file": p.name, "ok": ok, "error": err, "at": utc_now()}
        with lock:
            _inbox_mark(info)
            if not ok:          # an error is visible on the page at once: it rereads state on the version change
                state["version"] += 1
            save_state()
    info["results"] = res
    try:
        # the result first: if the move fails (the file is busy), the next pass only has to move it
        (DONE / (p.stem + ".result.json")).write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(p, DONE / p.name)
    except OSError as e:
        log(f"inbox: could not remove {p.name}: {e}")
        if not ok:
            try:
                _stuck[p.name] = p.stat().st_mtime
            except OSError:
                pass
    log(f"inbox {p.name}: {'ok' if ok else 'ERROR ' + str(err)}")


INBOX_READY_S = 30     # a file still unreadable, half-written or not parsed at this age is closed with an error
_inbox_hold = {"name": None, "since": 0.0, "logged": False}    # the file the pass waits on, since when


def _inbox_one(p: Path) -> bool:
    """One inbox file; an unexpected error closes this file only, the others still go on. False — the file is not
    ready yet (younger than a second; half-written, unreadable or not parsed while younger than INBOX_READY_S): the
    pass stops at it and the later files wait for the next tick, so none of them applies out of name order. A file
    closed with an error holds nothing."""
    with lock:
        seen = p.name in state["inbox_done"]
    if seen:   # already applied but not removed (the file was busy) — only remove
        try:
            os.replace(p, DONE / p.name)
        except OSError:
            pass
        return True
    try:
        st = p.stat()
        mtime, size = st.st_mtime, st.st_size
    except OSError:
        return True                 # the file is already gone
    now = time.time()
    rec = _first_seen.get(p.name)
    if not rec or rec[0] != mtime or rec[1] != size:     # a new file or it was rewritten — look anew
        rec = _first_seen[p.name] = (mtime, size, now)
    age = (now - rec[2]) if mtime > now + 1 else (now - mtime)   # the file time ahead of the server clock — age since the first look
    if _stuck.get(p.name) == mtime:     # already closed with an error but not removed — only remove
        try:
            os.replace(p, DONE / p.name)
            _stuck.pop(p.name, None)
        except OSError:
            pass
        return True
    if age < 1.0:
        return False
    if size > MAX_BODY:                 # like the POST /api/ops body: a file this big is not a card or an ops file
        finish_inbox(p, False, "the file is too big: %s bytes, the limit is %s (as for POST /api/ops)" % (size, MAX_BODY), None)
        return True

    def not_ready(err) -> bool:         # the file may still be being written (or a multi-byte character is cut)
        if age < INBOX_READY_S:
            return False
        finish_inbox(p, False, err, None)
        return True

    NOT_UTF8 = "the file is not UTF-8 (in Notepad: Save as → Encoding: UTF-8)"
    if p.suffix.lower() == ".txt":
        try:
            text = p.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            return not_ready(NOT_UTF8)
        except OSError as e:
            return not_ready(f"the file could not be read: {e}")
        try:
            info = {"file": p.name, "ok": True, "error": None, "at": utc_now()}
            with lock:
                ops = compact_to_ops(text, state["docs"])
                res = apply_ops(ops, "inbox " + p.name, before_save=lambda: _inbox_mark(info), defer_write=True)
            write_digest()
            finish_inbox(p, True, None, res, info)
        except Incomplete as e:
            return not_ready(str(e))
        except Exception as e:  # noqa: BLE001
            _inbox_failed(p, e, info)
        return True
    try:
        with open(p, encoding="utf-8-sig") as f:
            payload = json_loads(f.read())
    except UnicodeDecodeError:
        return not_ready(NOT_UTF8)
    except ValueError as e:
        return not_ready(f"JSON: {e}")
    except OSError as e:
        return not_ready(f"the file could not be read: {e}")
    ops = payload.get("ops") if isinstance(payload, dict) else payload
    try:
        info = {"file": p.name, "ok": True, "error": None, "at": utc_now()}
        res = apply_ops(ops, "inbox " + p.name, before_save=lambda: _inbox_mark(info))
        finish_inbox(p, True, None, res, info)
    except Exception as e:  # noqa: BLE001
        _inbox_failed(p, e, info)
    return True


def _inbox_waits(name: str) -> None:
    """The pass stopped at a file that is not ready: one server.log line once the wait passes INBOX_READY_S (a file
    that stays unreadable — kept open, or rewritten all the time — holds the files after it)."""
    now = time.time()
    if _inbox_hold["name"] != name:
        _inbox_hold.update(name=name, since=now, logged=False)
    elif not _inbox_hold["logged"] and now - _inbox_hold["since"] > INBOX_READY_S:
        _inbox_hold["logged"] = True
        log(f"inbox: {name} is not ready for over {INBOX_READY_S} s — the files after it wait")


def _inbox_failed(p: Path, e: Exception, info: dict) -> None:
    """A failure inside apply_ops. If the mark already ran (the ops applied and only the save or the digest write failed),
    the file is already counted as applied — the result must agree, or a corrected same-name file would never apply
    while the result calls this one refused."""
    if p.name in state["inbox_done"]:
        log(f"inbox {p.name}: applied, but the save or the digest failed ({type(e).__name__}: {e})")
        finish_inbox(p, True, None, None, info)
    else:
        finish_inbox(p, False, f"{type(e).__name__}: {e}", None)
    return True


def process_inbox() -> None:
    """The inbox strictly in name order: the first file that is not ready stops the pass (see _inbox_one)."""
    for p in sorted(list(INBOX.glob("*.json")) + list(INBOX.glob("*.txt"))):
        try:
            ready = _inbox_one(p)
        except Exception as e:  # noqa: BLE001  # one bad file must not block the rest
            log(f"inbox {p.name}: unexpected error:\n{traceback.format_exc()}")
            try:
                finish_inbox(p, False, f"internal error: {type(e).__name__}: {e}", None)
            except Exception:  # noqa: BLE001
                log(f"inbox {p.name}: could not close the file")
            ready = True
        if not ready:
            _inbox_waits(p.name)
            break               # the files after it wait for the next tick — the first-sight cleanup still runs
    else:
        _inbox_hold["name"] = None
    for n in [n for n in _first_seen if not (INBOX / n).exists()]:
        _first_seen.pop(n, None)    # a file that left does not keep its first sight


def prune_done() -> None:
    cutoff = time.time() - DONE_TTL_DAYS * 86400
    try:
        for p in DONE.iterdir():
            if p.is_file() and p.stat().st_mtime < cutoff:
                p.unlink()
    except OSError:
        pass


# ---------- agent signals in outbox ----------

def outbox_files() -> list:
    try:
        return [(p.name, p.stat().st_mtime) for p in OUTBOX.iterdir()
                if p.is_file() and p.suffix.lower() == ".md"]
    except OSError:
        return []


# A signal may be older than the session's since / the text's sent_at: the executor can finish before "Sent" is pressed,
# and since comes from the owner's browser clock while the file time comes from the share. So a signal counts
# from SIGNAL_SLACK_S seconds before that moment (a signal 0.5 s after "Sent" was once missed with a "+1 s" boundary).
SIGNAL_SLACK_S = 120
SIG_SEEN_KEEP = 50       # how many counted signal files a session remembers (agents/<id>.sig_seen) — a long session too


def _sig_key(name: str, mtime: float) -> str:
    return f"{name}|{mtime:.3f}"


def _seen(a: dict) -> list:
    """Signal files the session has already counted: [{"k": "<name>|<mtime>", "at": "<when counted>", "t": "<text>"}],
    one registry for both paths — the session's own signal (check_outbox) and the signal on a card's text
    (check_paste_signals). "t" is the text the file was counted for (_text_id). "Sent" and the busy/idle/wait commands
    do not touch the field: a file counted once is never counted for another text (a queued text with the same signal
    name would otherwise go "done" on the earlier text's file)."""
    v = a.get("sig_seen")
    return [e for e in v if isinstance(e, dict)] if isinstance(v, list) else []


def _text_id(rid: str, p: dict) -> str:
    """A sent text: its card and the moment of its "Sent" — a re-sent text is a new one."""
    return f"{rid}|{p.get('sent_at') or ''}"


def _counted(asks: dict, a: dict, aid: str, me: str, before: float, texts: bool = True) -> tuple:
    """What session aid already counted for something other than `me`: (registry keys, {(file, sig_at)}). For a text
    (texts=True): an entry counted for another text; an entry of a busy command or from before the field "t" when it
    was counted before `before`; the sig_file of the session's other texts on the board. For a busy command
    (texts=False): only what was counted before it started (`before` — its since): a file a card text got after the
    command still counts for the session."""
    keys = set()
    for e in _seen(a):
        t = e.get("t")
        if t == me:
            continue
        if (texts and isinstance(t, str) and not t.startswith("-|")) or (parse_iso(e.get("at")) or 0) < before:
            keys.add(e.get("k"))
    pairs = {(p.get("sig_file"), p.get("sig_at"))
             for rid, b in asks.items() if isinstance(b, dict) and isinstance(b.get("pastes"), list)
             for p in b["pastes"] if isinstance(p, dict) and p.get("agent") == aid and p.get("sig_file")
             and _text_id(rid, p) != me} if texts else set()
    return keys, pairs


def _busy_scope(asks: dict, aid: str, a: dict):
    """A busy session's signal: (the lower bound of its file time, what it counts for, made busy by a card text?), or
    None. A card text: "Sent" may have been pressed after the signal, and its time is the browser's — the slack; the
    busy command: the time is the server's own — a file strictly newer counts."""
    lo = parse_iso(a.get("since"))
    if lo is None:
        return None
    rid, p = _busy_text(asks, aid, a.get("since"), a.get("busy_text"))
    if p is None:
        return lo, "-|" + str(a.get("since")), False
    t = _since_text(p)
    return (t if t is not None else lo) - SIGNAL_SLACK_S, _text_id(rid, p), True


def _remember(a: dict, entries: list) -> list:
    """The session's registry with new entries (a key already there is not added twice), the last SIG_SEEN_KEEP."""
    seen = _seen(a)
    have = {e.get("k") for e in seen}
    return (seen + [e for e in entries if e["k"] not in have])[-SIG_SEEN_KEEP:]


def _exact_first(hits: list, sig) -> list:
    """A file with the exact signal name outweighs a file whose name merely starts with it (…-12b and …-12b-r2)."""
    sigs = sig if isinstance(sig, list) else [sig]
    exact = {f"{s}.md".lower() for s in sigs if isinstance(s, str) and s}
    ex = [h for h in hits if h[0].lower() in exact]
    return ex or hits

# The project letter in entry ids → its entry in meta/board.projects. Name, coord/to-<…> folder and color — only from this entry;
# the short form is a name string, the full one an object {"name": ..., "coord": ..., "color": ...}. No entry — the letter itself.
def _project_info(meta: dict, letter: str) -> dict:
    rec = ((meta.get("board") or {}).get("projects") or {}).get(letter) if isinstance(meta, dict) else None
    if isinstance(rec, str):
        rec = {"name": rec}
    if not isinstance(rec, dict):
        rec = {}
    name = str(rec.get("name") or (letter or "?").upper())
    return {"name": name, "coord": str(rec.get("coord") or ""), "color": str(rec.get("color") or "")}


_PROJ_RE = re.compile(r"^([a-z])[gasb]\d")


def _proj_of(doc_id: str) -> str:
    """The project letter by entry id (like projOf on the page): "xa110" → x."""
    m = _PROJ_RE.match(doc_id or "")
    return m.group(1) if m else ""

def _paused(meta: dict) -> dict:
    """Projects on pause: meta/board.paused = {letter: when}; set and removed by the button on the page. Display only."""
    p = (meta.get("board") or {}).get("paused")
    return p if isinstance(p, dict) else {}


def signal_match(name: str, sig) -> bool:
    sigs = sig if isinstance(sig, list) else [sig]
    return any(isinstance(s, str) and s and name.startswith(s) for s in sigs)


EXACT_MATCH = 1 << 20


def _match_len(name: str, sig) -> int:
    """How closely a file name answers a signal=: 0 — not at all; the length of the longest signal it starts with;
    EXACT_MATCH — the name is the signal exactly (…-12a.md for …-12a beats …-12 and …-12a-r2.md)."""
    out = 0
    for s in (sig if isinstance(sig, list) else [sig]):
        if isinstance(s, str) and s and name.startswith(s):
            out = max(out, EXACT_MATCH if name.lower() == f"{s}.md".lower() else len(s))
    return out


def _named_by_other(asks: dict, aid: str, me: str, sig, name: str, mtime: float) -> bool:
    """Another sent text of the session, still without its file, names this file exactly while `sig` does not: the
    file is that text's, and the session's busy work does not finish on it."""
    if _match_len(name, sig) >= EXACT_MATCH:
        return False
    for rid, b in asks.items():
        for p in (b.get("pastes") if isinstance(b, dict) and isinstance(b.get("pastes"), list) else []):
            if (isinstance(p, dict) and p.get("agent") == aid and p.get("signal") and not p.get("sig_file")
                    and _text_id(rid, p) != me and _since_text(p) is not None
                    and mtime > _since_text(p) - SIGNAL_SLACK_S and _match_len(name, p["signal"]) >= EXACT_MATCH):
                return True
    return False


SIGNAL_STATUSES = ("DONE", "STOPPED", "NEEDS DECISION", "FAILED", "READY-FOR-CHECK")   # as in the signal template
SIGNAL_HEAD_BYTES = 8192
# :approved does not open on these, even with REVIEW: APPROVED; "?" — the STATUS line is there, but the status is not
# recognized (the unfilled template with "|", an unknown word): an unclear signal keeps the gate closed
BAD_STATUSES = ("STOPPED", "NEEDS DECISION", "FAILED", "?")
STATUS_TONE = {"DONE": "ok", "READY-FOR-CHECK": "ok", "NEEDS DECISION": "warn", "STOPPED": "warn", "FAILED": "fail"}
# a dash or a table bar after the word counts as the colon (a table row keeps its bars — "?", the gate stays closed)
_STATUS_LINE = re.compile(r"^[ \t>*_#•|-]*(?:STATUS|СТАТУС)[ \t*_]*[:—–|-][ \t*_]*(.*)$", re.I | re.M)
# the result of signal_status is the worst of all the status lines in the file's head, not the first one — a prose
# line that only looks like STATUS ("- Status-bar fixed") then gives "?", not silence, and a bad status below a
# lucky DONE still counts: a stray red mark is better than an open gate
_STATUS_RANK = {"DONE": 0, "READY-FOR-CHECK": 1, "?": 2, "STOPPED": 3, "NEEDS DECISION": 4, "FAILED": 5}
_STATUS_WORD = re.compile(r"(%s)\b" % "|".join(x.replace("-", " ") for x in SIGNAL_STATUSES))
_status_cache: dict = {}


def signal_status(name: str, mtime: float) -> str:
    # the STATUS line of a signal file: '' — no such line; '?' — the line is there, but the status is not recognized
    # (the unfilled template with '|', an unknown word); quotes `…`, brackets […] (…) and * _ around the word are dropped
    key = (name, mtime)
    if key in _status_cache:
        return _status_cache[key]
    st = ""
    try:
        with open(OUTBOX / name, "rb") as f:
            head = f.read(SIGNAL_HEAD_BYTES).decode("utf-8", "replace")
    except OSError:
        return ""
    for m in _STATUS_LINE.finditer(head):
        raw = re.sub(r"[`\[\]()]", " ", m.group(1))
        word = re.sub(r"[\s_*-]+", " ", raw).strip().upper()     # "ready for check", "READY-FOR-CHECK" — one word
        w = _STATUS_WORD.match(word)
        s = "?" if "|" in raw or not w else next(x for x in SIGNAL_STATUSES if x.replace("-", " ") == w.group(1))
        if _STATUS_RANK[s] > _STATUS_RANK.get(st, -1):
            st = s
    if len(_status_cache) > 200:
        _status_cache.clear()
    _status_cache[key] = st
    return st


_REVIEW_LINE = re.compile(r"^[ \t>*_#•-]*(?:REVIEW|РЕВЬЮ)[ \t*_]*:(.*)$", re.I | re.M)
_review_cache: dict = {}
# an upper-case field name with no mark before it ("AFTER [APPROVED]:"): below the field, a REJECTED or PARTIAL still
# counts against an APPROVED up to such a line or a blank one — a prose line with a colon ends the field, not the scan
_UPPER_FIELD = re.compile(r"^\s*[A-ZА-ЯЁ][A-ZА-ЯЁ0-9 /\[\]().-]*:")
# the next field ends REVIEW: — "<words>:" in any case, after a list, quote or bold mark, with brackets in the name
# ("- **After [APPROVED]:**", "ПОСЛЕ [APPROVED]:"); group 1 — what follows the colon
_FIELD_LINE = re.compile(r"^[ \t>*_#•-]*[^\W\d_][\w /\[\]().'-]*?[ \t*_]*:(.*)$")
_MARK = r"^[ \t>*_#•-]*(?:\d+[.)][ \t]+)?"                      # a list, quote or bold mark before a line
_ROUND = r"(?:р|r|round|раунд)[ \t]*\.?[ \t]*\d+"               # a round label: р.2, r2, round 2, раунд 2
_ROUND_START = re.compile(_MARK + _ROUND + r"\b", re.I)
# a line of a round list counts only with the verdict first after the mark and an optional round label
_ROUND_LINE = re.compile(_MARK + r"(?:" + _ROUND + r"[ \t]*[:—–-]?[ \t]*)?[*_`\[(]*(APPROVED-PARTIAL|APPROVED|REJECTED)\b", re.I)
_FIRST_VERDICT = re.compile(r"[\s\[(*_`]*(APPROVED-PARTIAL|APPROVED|REJECTED)\b", re.I)
_VERDICT = re.compile(r"\b(APPROVED-PARTIAL|APPROVED|REJECTED)\b", re.I)
# fail closed (review hardening): «none — not approved yet», «NOT APPROVED», an unfilled template "APPROVED | REJECTED" — no verdict
_NEG_FIRST = re.compile(r"[\s\[*_`]*(?:none|нет|не|no|not|без)\b", re.I)
_NEGATED = re.compile(r"\b(?:not|не|no|non)[\s\-–—]*(?:APPROVED|REJECTED)", re.I)
_TEMPLATE = re.compile(r"APPROVED[\s*_`]*\|[\s*_`]*REJECTED", re.I)


def _field_end(line: str) -> bool:
    """A line that ends the REVIEW: field: a blank one or the next field. A round line ("- р.2: …") and a line whose
    value starts with a verdict ("second review: REJECTED") stay in the field."""
    if not line.strip():
        return True
    m = _FIELD_LINE.match(line)
    return bool(m) and not _ROUND_START.match(line) and not _FIRST_VERDICT.match(m.group(1))


def _weakest(first: str, text: str) -> str:
    """The weakest verdict of a field that starts with `first`: a REJECTED anywhere — REJECTED, else an APPROVED-PARTIAL
    (APPROVED PARTIAL) anywhere — APPROVED-PARTIAL, else an APPROVED with a negation in the field — none."""
    if re.search(r"\bREJECTED\b", text, re.I):
        return "REJECTED"
    if re.search(r"\bAPPROVED[\s_-]*PARTIAL\b", text, re.I):
        return "APPROVED-PARTIAL"
    return "" if first == "APPROVED" and _NEGATED.search(text) else first


def signal_review(name: str, mtime: float) -> str:
    # the verdict of the REVIEW: (РЕВЬЮ:) field — APPROVED | REJECTED | APPROVED-PARTIAL | '' (no field or no verdict).
    # The field is the REVIEW: line plus its continuation (lines up to a blank one or the next field, see _field_end).
    # The unfilled template — no verdict. A first-word verdict yields to the weakest in the field (see _weakest: a
    # second review can overrule the first); a verdict that is not the first word ("pending; expecting APPROVED") or a
    # negation first — none. With no verdict on the REVIEW: line: the last non-empty line of the continuation (a round
    # list) — only with the verdict first after the mark and an optional round label ("- р.2 — APPROVED"); "- р.2 —
    # ERROR", "- ожидается APPROVED", a negation or the template there — none. Either verdict also yields to what lies
    # below the field up to a blank line or an upper-case field name, and to a later REVIEW: line (fail closed).
    key = (name, mtime)
    if key in _review_cache:
        return _review_cache[key]
    try:
        with open(OUTBOX / name, "rb") as f:
            head = f.read(SIGNAL_HEAD_BYTES).decode("utf-8", "replace")
    except OSError:
        return ""
    rv = ""
    m = _REVIEW_LINE.search(head)
    if m:
        text = m.group(1)
        lines = head[m.end():].split("\n")[1:]
        cont = []                                       # the field's continuation: lines to a blank or the next field
        for line in lines:
            if _field_end(line):
                break
            cont.append(line)
        tail = []                                       # below the field, to a blank line or an upper-case field name
        for line in lines[len(cont):]:
            if not line.strip() or _UPPER_FIELD.match(line):
                break
            tail.append(line)
        against = tail + [m2.group(1) for m2 in _REVIEW_LINE.finditer(head) if m2.start() > m.start()]   # and later REVIEW: lines
        first = _FIRST_VERDICT.match(text)
        if _TEMPLATE.search(text):
            rv = ""                                     # the unfilled template
        elif first:
            rv = _weakest(first.group(1).upper(), " ".join([text] + cont + against))
        elif _NEG_FIRST.match(text) or _NEGATED.search(text) or _VERDICT.search(text):
            rv = ""                                     # a negation or a mid-line verdict ("pending; expecting APPROVED") — none
        else:
            last = next((x for x in reversed(cont) if x.strip()), "")
            r = _ROUND_LINE.match(last)
            rv = _weakest(r.group(1).upper(), " ".join([last] + against)) if r and not _TEMPLATE.search(last) else ""
    if len(_review_cache) > 200:
        _review_cache.clear()
    _review_cache[key] = rv
    return rv


def check_paste_signals(files: list) -> None:
    """Signals for the texts of cards others depend on (after=X:signal|approved): the server writes sig_file,
    sig_at, sig_status, sig_review into card X's pastes[] — the newest matching file newer than the boundary of
    "Sent" and the text's appearance, whichever is later (see _since_text), fixes them until the text is
    re-sent or re-pasted. One file counts for one text of a session: a file in the session's registry for another
    text or in the sig_file of its other text does not count; the session's busy text goes first (a file its signal
    takes is not given to another text — the session's own signal counts it too), then the newest "Sent"; a file
    named exactly by one text's signal is not taken by another text's prefix. The files go into the registry
    (sig_seen) in the same write. One write per pass: the dependent cards are judged on all of the pass's signals
    together."""
    with lock:
        asks = copy.deepcopy(state["docs"].get("asks", {}))
        agents = copy.deepcopy(state["docs"].get("agents", {}))
    deps: dict = {}
    for did, d in asks.items():
        if not isinstance(d, dict) or d.get("done"):
            continue
        for rid, kind in after_list(d):
            if kind in ("signal", "approved") and did not in deps.get(rid, []):
                deps.setdefault(rid, []).append(did)
    own = {}            # a busy session made busy by a card text: (that text, its signal, the bound) — its file is its own
    for ag, s in agents.items():
        scope = _busy_scope(asks, ag, s) if isinstance(s, dict) and s.get("state") == "busy" and s.get("signal") else None
        if scope and scope[2]:
            own[ag] = (scope[1], s["signal"], scope[0])
    todo, best = [], {}                                       # sent signal texts without a counted file yet

    def claim(ag, sig, lo):                                   # the closest name match per session and file
        for n, m in files:
            if m > lo and _match_len(n, sig) > best.get((ag, n), 0):
                best[(ag, n)] = _match_len(n, sig)

    for ag, (_t, sig, lo) in own.items():
        claim(ag, sig, lo)
    for rid in deps:
        x = asks.get(rid)
        if isinstance(x, dict) and isinstance(x.get("pastes"), list):
            for i, p in enumerate(x["pastes"]):
                if isinstance(p, dict) and p.get("signal") and not p.get("sig_file") and _since_text(p) is not None:
                    ag, me = p.get("agent") or "", _text_id(rid, p)
                    todo.append((0 if own.get(ag, ("",))[0] == me else 1, -parse_iso(p.get("sent_at")), rid, i))
                    claim(ag, p["signal"], _since_text(p) - SIGNAL_SLACK_S)
    newp, taken = {}, {}                                      # card -> its new pastes; session -> registry entries of this pass
    for _own, _sent, rid, i in sorted(todo):                  # the session's busy text first, then the newest "Sent"
        lst = newp.setdefault(rid, list(asks[rid]["pastes"]))
        p, ag = lst[i], lst[i].get("agent") or ""
        me = _text_id(rid, p)
        keys, pairs = _counted(asks, agents.get(ag) or {}, ag, me, -_sent) if ag else (set(), set())
        keys |= {e["k"] for e in taken.get(ag, [])}
        mine = own.get(ag)
        hits = [(n, m) for n, m in files if m > _since_text(p) - SIGNAL_SLACK_S and signal_match(n, p["signal"])
                and _sig_key(n, m) not in keys and (n, iso_from_ts(m)) not in pairs
                and _match_len(n, p["signal"]) == best.get((ag, n))                    # no other text names it closer
                and not (mine and mine[0] != me and m > mine[2]
                         and _match_len(n, mine[1]) >= _match_len(n, p["signal"]))]    # the busy text's own file
        if not hits:
            continue
        n, m = max(_exact_first(hits, p["signal"]), key=lambda h: h[1])
        lst[i] = dict(p, sig_file=n, sig_at=iso_from_ts(m), sig_status=signal_status(n, m), sig_review=signal_review(n, m))
        if ag:
            taken.setdefault(ag, []).append({"k": _sig_key(n, m), "at": utc_now(), "t": me})
    changed = {rid: lst for rid, lst in newp.items() if lst != asks[rid]["pastes"]}
    if not changed:
        return
    ops = [{"op": "update", "path": f"asks/{rid}", "ifVersion": asks[rid].get("_v"), "data": {"pastes": lst}}
           for rid, lst in changed.items()]
    after_docs = {"asks": dict(asks, **{rid: dict(asks[rid], pastes=lst) for rid, lst in changed.items()})}
    for did in sorted({did for rid in changed for did in deps[rid]}):
        d = asks[did]
        if d.get("unlocked_at"):
            continue
        st, why = after_state(after_docs, d)
        if st == "wait" or st == after_state({"asks": asks}, d)[0]:
            continue                                          # still waiting, or no change to report
        ok = st == "ok"
        reason = "; ".join(why) if why else ", ".join(f"{r}{':' + k if k else ''}" for r, k in after_list(d))
        ops.append({"op": "add", "collection": "log", "data": {
            "ts": utc_now(), "tone": "ok" if ok else "fail",
            "text": L["m_cond_ok" if ok else "m_cond_fail"].format(id=did, title=d.get("title") or "", why=reason)}})
    try:
        with lock:                                            # the registry from the current state: nothing else is lost
            for ag, entries in taken.items():
                cur = state["docs"].get("agents", {}).get(ag)
                if isinstance(cur, dict):
                    ops.append({"op": "update", "path": f"agents/{ag}", "data": {"sig_seen": _remember(cur, entries)}})
            apply_ops(ops, "outbox", defer_write=True)
        write_digest()
        log("signal on a text of card " + ", ".join(sorted(changed)))
    except Conflict:
        pass


def _since_text(p: dict):
    """From what time a signal counts as the answer to a text: "Sent" (sent_at), or if the text appeared on the card earlier —
    from its appearance (added_at). The owner may press "Sent" after the signal already; a signal newer than the text is the answer to it
    (each text has a signal name of its own). Without sent_at — None: the text is not sent yet."""
    sent = parse_iso(p.get("sent_at"))
    if sent is None:
        return None
    added = parse_iso(p.get("added_at"))
    return max(added if added is not None else sent, sent - SIGNAL_LOOKBACK_S)


def _busy_text(asks: dict, aid: str, since, wanted=None) -> tuple:
    """The card text the busy session answers: its exact busy_text pointer, or — for states from before the field —
    the text with sent_at = since. (card id, text), or (None, None) when the busy command started the session."""
    if wanted:
        rid0, _sep, sent = str(wanted).rpartition("|")
        b = asks.get(rid0)
        for p in (b.get("pastes") if isinstance(b, dict) and isinstance(b.get("pastes"), list) else []):
            if isinstance(p, dict) and p.get("agent") == aid and p.get("sent_at") == sent:
                return rid0, p
        return None, None      # an exact busy_text pointer never falls back to the original text at sent_at == since
    for rid, b in asks.items():
        for p in (b.get("pastes") if isinstance(b, dict) and isinstance(b.get("pastes"), list) else []):
            if isinstance(p, dict) and p.get("agent") == aid and p.get("sent_at") == since:
                return rid, p
    return None, None


def _paste_once(asks: dict, aid: str, since, wanted=None) -> bool:
    """The text the session answers is marked once."""
    if not since:
        return False
    if wanted:
        rid, p = _busy_text(asks, aid, since, wanted)
        return bool(isinstance(p, dict) and p.get("once"))
    return any(isinstance(p, dict) and p.get("agent") == aid and p.get("once") and p.get("sent_at") == since
               for b in asks.values() if isinstance(b, dict) for p in (b.get("pastes") or []))


def check_outbox() -> None:
    files = outbox_files()
    if not files:
        return
    try:
        check_paste_signals(files)
    except Exception as e:  # noqa: BLE001 — a malformed card must not stop session signals from being read
        log(f"paste signals: {e}")
    with lock:
        agents = dict(state["docs"].get("agents", {}))
        asks = dict(state["docs"].get("asks", {}))
    for aid, a in agents.items():
        if a.get("state") != "busy" or not a.get("signal"):
            continue
        scope = _busy_scope(asks, aid, a)
        if scope is None:
            continue
        bound, me, by_text = scope
        # one registry with the card texts' signals: a file counted for another text of the session does not count
        # here (sessions from before the field existed carry no sig_seen — a file counted just before the upgrade can
        # still land on a next text sent inside the slack window; the window is small on purpose)
        keys, pairs = _counted(asks, a, aid, me, float("inf") if by_text else bound, texts=by_text)
        hits = [(n, m) for n, m in files if m > bound and signal_match(n, a["signal"])
                and _sig_key(n, m) not in keys and (n, iso_from_ts(m)) not in pairs
                and not _named_by_other(asks, aid, me, a["signal"], n, m)]
        if not hits:
            continue
        once = bool(a.get("autoarchive")) or _paste_once(asks, aid, a.get("since"), a.get("busy_text"))   # once — from the card text too, if the page did not pass it
        name, mtime = max(_exact_first(hits, a["signal"]), key=lambda x: x[1])
        when = iso_from_ts(mtime)
        status = signal_status(name, mtime)
        auto = once and status == "DONE"    # a one-shot session goes to the archive only on a DONE signal; the rest is for the coordinator to see
        data = {"state": "idle", "archived": True, "archived_at": when, "autoarchive": {"__delete__": True}} if auto \
            else {"state": "review"}
        data.update(done_at=when, signal_file=name, signal_status=status or DEL, busy_text=DEL,
                    sig_seen=_remember(a, [{"k": _sig_key(name, mtime), "at": utc_now(), "t": me}]))
        try:
            apply_ops([
                {"op": "update", "path": f"agents/{aid}", "ifVersion": a.get("_v"), "data": data},
                {"op": "add", "collection": "log",
                 "data": {"ts": when, "text": L["m_signal_auto" if auto else ("m_signal_kept" if once else "m_signal")].format(
                              name=a.get("name", aid), file=name) + (f" [{status}]" if status else ""),
                          "tone": STATUS_TONE.get(status, "info")}},
            ], "outbox")
            log(f"signal {name} → {aid}")
        except Conflict:
            pass   # the document changed between read and write — we will check next time


_sig_state = {"rev": ""}      # revision of the signal list (not to confuse with the _sig function): outbox files change without a dashboard write — the page compares it with /api/version


def check_signals_rev() -> None:
    cutoff = time.time() - SIGNAL_WINDOW_H * 3600
    recent = sorted((f for f in outbox_files() if f[1] >= cutoff), key=lambda x: -x[1])[:10]
    _sig_state["rev"] = hashlib.sha1("|".join(f"{n}:{m:.3f}" for n, m in recent).encode("utf-8")).hexdigest()[:12]


def paths_info() -> dict:
    """For the page of this machine: the workspace root, the user folder and the separator of this system —
    a click on a path in text copies the full path in its format. In --lan paths are not given to other machines."""
    return {"root": os.path.abspath(str(WORKDIR)), "home": os.path.expanduser("~"), "sep": os.sep,
            "coord": os.path.abspath(str(COORD)), "open_roots": open_root_texts()}


# Open a file or folder in the associated program (a click on a path on the page opens, copying — with the icon).
# This machine only (like /api/shutdown), inside the dashboard workspaces only and safe types only:
# executables (.exe, .bat, .ps1, .lnk, .html, scripts) never open — otherwise a link in text would start a program.
OPEN_EXT = (".md", ".txt", ".log", ".json", ".jsonl", ".diff", ".patch", ".csv", ".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp")
OPEN_MAX_BODY = 4096
OPEN_NET_ERR = "network or device path outside the dashboard workspace — copy the path with the icon"


def _open_smb_unc(s: str):
    m = re.match(r"^smb:(.*)$", s, re.I)
    if not m:
        return None
    rest = m.group(1)
    if rest.startswith("//"):
        rest = rest[2:]
    elif rest.startswith("/"):
        rest = rest[1:]
    return "//" + rest


def _open_norm_text(raw) -> str:
    """The text form of a path for the very first check: separators normalized, case unimportant.
    No filesystem access at all — so smb: and UNC are compared before resolve/stat."""
    s = str(raw).strip().replace("\\", "/")
    s = _open_smb_unc(s) or s
    network = s.startswith("//")
    absolute = s.startswith("/")
    parts = [x for x in s.split("/") if x]
    prefix = "//" if network else "/" if absolute else ""
    return (prefix + "/".join(parts)).casefold()


def _open_networkish(raw: str) -> bool:
    s = str(raw).strip().replace("\\", "/")
    return s.startswith("//") or bool(re.match(r"^smb:", s, re.I))


def _open_inside_text(raw, root) -> bool:
    path, base = _open_norm_text(raw), _open_norm_text(root)
    return bool(base) and (path == base or path.startswith(base + "/"))


def _open_root_text(raw) -> str:
    s = str(raw)
    if not _open_networkish(s):
        try:
            s = os.path.abspath(s)
        except (OSError, RuntimeError):
            pass
    return _open_norm_text(s)


def open_root_texts() -> list:
    """The opening roots as text, without resolve(): the page and the early refusal must not touch the network."""
    return [_open_root_text(x) for x in (WORKDIR, COORD, OUTBOX, ROOT)]


def _open_system_path(raw: str) -> str:
    return _open_smb_unc(raw) or raw


def open_roots() -> list:
    out = []
    for x in (WORKDIR, COORD, OUTBOX, ROOT):
        try:
            out.append(Path(x).resolve())
        except (OSError, RuntimeError):
            pass
    return out


def _open_bad_windows_syntax(raw: str) -> bool:
    """Windows bypasses better not canonized silently: NTFS streams, device/extended prefix,
    a trailing dot or space in a name (Windows silently drops them and opens another object)."""
    if os.name != "nt":
        return False
    s = raw.strip().replace("/", "\\")
    if len(s) >= 4 and s[0] == s[1] == chr(92) and s[2] in "?." and s[3] == chr(92):
        return True
    drive = re.match(r"^[A-Za-z]:", s)
    rest = s[2:] if drive else s
    if ":" in rest:                         # after the drive letter ':' on NTFS — an alternative stream
        return True
    return any(seg and seg not in (".", "..") and seg.endswith((" ", ".")) for seg in rest.split("\\"))


def open_check(raw):
    """(path, '') — may open; (None, reason) — may not."""
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 1024 or "\x00" in raw:
        return None, "invalid path"
    if raw != raw.strip():
        return None, "invalid path"
    raw = raw.strip()
    if _open_networkish(raw) and not any(_open_inside_text(raw, root) for root in open_root_texts()):
        return None, OPEN_NET_ERR                       # before Path/resolve/stat: a foreign share must not see even a connection attempt
    system_raw = _open_system_path(raw)
    if _open_bad_windows_syntax(system_raw):
        return None, "this path cannot be opened — copy it with the icon"
    p = Path(system_raw)
    if not p.is_absolute():
        return None, "the path is not absolute"
    try:
        rp = p.resolve(strict=True)                       # links and ".." resolved: the real place is checked
    except (OSError, RuntimeError):
        return None, "no such file or folder"
    if not any(rp == r or r in rp.parents for r in open_roots()):
        return None, "outside the dashboard workspace"
    if rp.is_dir():
        return rp, ""
    if not rp.is_file():
        return None, "not a file"
    if rp.suffix.lower() not in OPEN_EXT:
        return None, f"files {rp.suffix or 'no extension'} cannot be opened — copy the path with the icon"
    return rp, ""


def open_launch(rp: Path) -> None:
    fresh, err = open_check(str(rp))                      # a repeated check right before launch: the file could have been swapped after /api/open
    if err or fresh is None:
        raise OSError("path changed before launch: " + (err or "not a file"))
    rp = fresh
    if os.environ.get("PULT_OPEN_DRY"):                   # tests: do not start programs
        log(f"open (dry run): {rp}")
        return
    if sys.platform.startswith("win"):
        os.startfile(str(rp))                             # noqa: S606 — the Windows associated program (or Explorer for a folder)
    elif sys.platform == "darwin":
        cmd = ["open", "-R", str(rp)] if rp.is_dir() else ["open", str(rp)]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        subprocess.Popen(["xdg-open", str(rp)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def signals_list() -> list:
    cutoff = time.time() - SIGNAL_WINDOW_H * 3600
    recent = sorted((f for f in outbox_files() if f[1] >= cutoff), key=lambda x: -x[1])[:10]
    # path — the full path in the format of the system the dashboard runs on (the page copies it on click)
    return [{"name": n, "at": iso_from_ts(m), "status": signal_status(n, m), "path": os.path.abspath(str(OUTBOX / n))} for n, m in recent]


def refresh_digest() -> None:
    """Signals in outbox change without a dashboard write — the summary is updated for them too."""
    write_digest()


def worker(ev) -> None:
    last_prune = 0.0
    while not ev.is_set():
        for fn in (process_inbox, check_outbox, check_signals_rev, check_quota_file, check_coord, refresh_digest):
            try:
                fn()
            except Exception:  # noqa: BLE001
                log(f"error in {fn.__name__}:\n{traceback.format_exc()}")
        if time.time() - last_prune > 3600:
            prune_done()
            last_prune = time.time()
        ev.wait(1.5)


# ---------- HTTP ----------

class Server(ThreadingHTTPServer):
    # Windows: without SO_REUSEADDR (it would let a second copy take the same port) and without
    # SO_EXCLUSIVEADDRUSE (with it the port stays busy with TIME_WAIT for minutes after a restart).
    # POSIX: SO_REUSEADDR — only so TIME_WAIT does not hinder the restart.
    allow_reuse_address = False
    daemon_threads = True
    lan = False

    def server_bind(self):
        if os.name != "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        socket.socket.bind(self.socket, self.server_address)
        self.server_address = self.socket.getsockname()
        self.server_name = "pult"
        self.server_port = self.server_address[1]


ALLOWED_HOSTS: set = set()    # with --lan: the names of this machine and what is added via --allow-host


def _host_name(header: str) -> str:
    """The host name from the Host header without the port."""
    h = header.strip().lower()
    if h.startswith("["):
        return h[1:].split("]", 1)[0]
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


def _own_names() -> set:
    names = set()
    for n in (socket.gethostname(), socket.getfqdn()):
        n = (n or "").strip().lower()
        if n:
            short = n.split(".")[0]
            names.update((n, short, short + ".local"))
    return names


def local_client(ip: str) -> bool:
    """The request came from this same machine (not over --lan from another)."""
    return ip in ("127.0.0.1", "::1")


class Handler(BaseHTTPRequestHandler):
    server_version = "ProrabPult/1"

    def log_message(self, fmt, *args):  # no noise in the console
        pass

    def host_ok(self) -> bool:
        host = _host_name(self.headers.get("Host") or "")
        if host in ("localhost", "127.0.0.1", "::1"):
            return True
        if not self.server.lan:
            return False
        try:
            ipaddress.ip_address(host)      # an address typed in the browser: DNS is not involved, so no DNS spoofing (DNS rebinding)
            return True
        except ValueError:
            return host in ALLOWED_HOSTS

    def send(self, code: int, body, ctype: str = "application/json; charset=utf-8") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if not self.host_ok():
            return self.send(403, {"ok": False, "error": "host"})
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            try:
                return self.send(200, INDEX.read_bytes(), "text/html; charset=utf-8")
            except OSError:
                return self.send(500, {"ok": False, "error": "no index.html"})
        if path == "/api/version":
            with lock:
                return self.send(200, {"ok": True, "version": state["version"], "coord_rev": _mail["cur"][1], "sig_rev": _sig_state["rev"]})
        if path == "/api/state":
            with lock:
                body = {"ok": True, "version": state["version"], "updated": state.get("updated"),
                        "inbox_last": state.get("inbox_last"), "docs": state["docs"],
                        "archived_asks": archived_refs(state["docs"])}
            local = local_client(self.client_address[0])
            sigs = signals_list()
            if not local:
                sigs = [{k: v for k, v in x.items() if k != "path"} for x in sigs]   # the full path — for this machine only
            body["signals"] = sigs
            body["sig_rev"] = _sig_state["rev"]
            if local:
                body["paths"] = paths_info()   # in --lan the absolute root/home/coord are not given to another machine (by design)
            body["coord"], body["coord_rev"] = _mail["cur"]
            return self.send(200, body)
        return self.send(404, {"ok": False, "error": "not found"})

    def do_POST(self):
        if not self.host_ok():
            return self.send(403, {"ok": False, "error": "host"})
        if self.headers.get("X-Pult") != "1":
            return self.send(403, {"ok": False, "error": "missing X-Pult header"})
        path = self.path.split("?", 1)[0]
        if path == "/api/shutdown":
            if not local_client(self.client_address[0]):
                return self.send(403, {"ok": False, "error": "this machine only"})
            self.send(200, {"ok": True})
            stop_event.set()
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return None
        if path == "/api/open":
            if not local_client(self.client_address[0]):
                return self.send(403, {"ok": False, "error": "this machine only"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                return self.send(400, {"ok": False, "error": "bad Content-Length"})
            if n <= 0 or n > OPEN_MAX_BODY:
                return self.send(413, {"ok": False, "error": "request too large"})
            try:
                req = json_loads(self.rfile.read(n).decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                return self.send(400, {"ok": False, "error": "bad json"})
            rp, err = open_check(req.get("path") if isinstance(req, dict) else None)
            if err:
                return self.send(200, {"ok": False, "error": err})
            try:
                open_launch(rp)
            except Exception as e:  # noqa: BLE001
                log(f"could not open ({type(e).__name__}): {e}")
                return self.send(200, {"ok": False, "error": "could not open it — copy the path with the icon"})
            return self.send(200, {"ok": True})
        if path not in ("/api/ops", "/api/quota"):
            return self.send(404, {"ok": False, "error": "not found"})
        # the script from the limits page works in the browser of this same machine: quota is not accepted from another machine
        if path == "/api/quota" and not local_client(self.client_address[0]):
            return self.send(403, {"ok": False, "error": "this machine only"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return self.send(400, {"ok": False, "error": "bad Content-Length"})
        if n <= 0 or n > (QUOTA_MAX_BODY if path == "/api/quota" else MAX_BODY):
            return self.send(413, {"ok": False, "error": "request too large"})
        try:
            payload = json_loads(self.rfile.read(n).decode("utf-8"))
            if path == "/api/quota":
                res = apply_quota(payload)
            else:
                ops = payload.get("ops") if isinstance(payload, dict) else None
                res = apply_ops(ops, "page")
            with lock:
                ver = state["version"]
            key = "result" if path == "/api/quota" else "results"
            return self.send(200, {"ok": True, "version": ver, key: res})
        except Conflict as e:
            return self.send(409, {"ok": False, "error": str(e)})
        except (ValueError, TypeError, KeyError) as e:
            return self.send(400, {"ok": False, "error": str(e)})
        except Exception:  # noqa: BLE001  # unforeseen — /api/quota gets a 500; /api/ops is left as it was
            if path != "/api/quota":
                raise
            log(f"POST {self.path} — unexpected error:\n{traceback.format_exc()}")
            return self.send(500, {"ok": False, "error": "internal server error"})


def main() -> int:
    ap = argparse.ArgumentParser(description="Local dashboard (Prorab)")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--lan", action="store_true",
                    help="listen on all addresses, so the dashboard can be opened from other computers at home")
    ap.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                    help="with --lan: one more host name the page may be opened by (the names of this machine and any IP addresses are allowed)")
    ap.add_argument("--outbox", help="agent signal folder (default ../agents/outbox)")
    args = ap.parse_args()
    global OUTBOX
    if args.outbox:
        OUTBOX = Path(args.outbox).resolve()
    for d in (DATA, INBOX, DONE):
        d.mkdir(parents=True, exist_ok=True)
    global state, stop_event
    state = load_state()
    write_digest()
    host = "0.0.0.0" if args.lan else "127.0.0.1"
    httpd = None
    for attempt in range(15):   # on a restart the old copy may still be releasing the port
        try:
            httpd = Server((host, args.port), Handler)
            break
        except OSError as e:
            err = e
            time.sleep(1)
    if httpd is None:
        log(f"port {args.port} is busy — is the dashboard already running? ({err})")
        return 1
    httpd.lan = args.lan
    if args.lan:
        ALLOWED_HOSTS.update(_own_names())
        ALLOWED_HOSTS.update(h.strip().lower() for h in args.allow_host if h.strip())
        log(f"LAN: no password — anyone on the network reads and changes the dashboard; allowed names: {sorted(ALLOWED_HOSTS)}")
    log(f"start {host}:{args.port}, outbox {OUTBOX}, python {sys.version.split()[0]}, data version {state['version']}")
    threading.Thread(target=worker, args=(stop_event,), daemon=True).start()
    try:
        httpd.serve_forever(poll_interval=0.5)
    finally:
        stop_event.set()
        httpd.server_close()
        log("stop")
    return 0


if __name__ == "__main__":
    sys.exit(main())
