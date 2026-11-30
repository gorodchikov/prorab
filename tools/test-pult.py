#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Checks for the pult's dependent cards and the queue of one session's texts.

In the spirit of the pult checks in smoke-new-project.py: tools/pult/server.py is loaded as a module and its path
constants are pointed at a temp folder — no real server start, no HTTP. Page clicks are the same ops the page sends
through POST /api/ops, applied with source "page" (the lock guard lives in apply_ops); check_outbox is called by hand
where the worker would.

Usage: python tools/test-pult.py [--server PATH]
  --server — check another server.py (e.g. a copy of the version from hub/main: the new-feature checks are red on it,
             because the features are not there yet); such a run ends with exit 1 by design.
Exit code 0 — all passed, 1 — something failed (the list is printed).
"""
import argparse
import ast
import contextlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import testkit as tk                                   # noqa: E402 — the shared check/skip/summary helpers

HERE = Path(__file__).resolve().parent


def check(ok, what):
    tk.check(ok, what)


@contextlib.contextmanager
def scenario(name):
    """One scenario — an unexpected error inside it is a failed check, not the end of the run
    (the red run against the hub/main server.py hits the missing features one by one)."""
    print(name)
    try:
        yield
    except Exception as e:  # noqa: BLE001
        check(False, "scenario %r: unexpected %s: %s" % (name, type(e).__name__, e))


def load_server(path):
    spec = importlib.util.spec_from_file_location("pult_server_test", str(path))
    srv = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True     # no __pycache__ next to the package's tools
    try:
        spec.loader.exec_module(srv)
    finally:
        sys.dont_write_bytecode = keep
    return srv


def aim(srv, root):
    """Every path the server module keeps goes under the temp folder."""
    data, inbox, outbox = root / "data", root / "inbox", root / "outbox"
    for d in (data, inbox, inbox / "done", outbox):
        d.mkdir(parents=True, exist_ok=True)
    srv.DATA = data
    srv.STATE_FILE, srv.STATE_BAK = data / "state.json", data / "state.json.bak"
    srv.ARCHIVE_FILE = data / "archive.jsonl"
    srv.INBOX, srv.DONE = inbox, inbox / "done"
    srv.OUTBOX = outbox
    srv.COORD = root / "no-such-coord"
    srv.LOG_FILE = root / "server.log"
    srv.DIGEST_FILE = data / "digest.md"
    srv.QUOTA_MAX_FILE = root / "quota" / "max.json"
    srv.QUOTA_OUT_ENV = None          # never write a real machine quota file from the test suite
    srv.ROOT = root / "pkgroot"
    srv.WORKDIR = root / "workdir"
    srv.ROOT.mkdir(parents=True, exist_ok=True)
    srv.WORKDIR.mkdir(parents=True, exist_ok=True)
    _SAFE_ROOT[0] = os.path.normcase(str(root.resolve()))
    reset(srv)


_SAFE_ROOT = [None]    # the temp folder aim() gave the suite — reset() may delete files only under it


def reset(srv):
    out, root = os.path.normcase(str(srv.OUTBOX.resolve())), _SAFE_ROOT[0]
    try:
        inside = root is not None and os.path.commonpath([out, root]) == root
    except ValueError:                      # different drives — outside for sure
        inside = False
    if not inside:                          # a stray OUTBOX must never empty a real folder
        check(False, "reset(): srv.OUTBOX %s is not inside the test temp folder — no files deleted" % (srv.OUTBOX,))
        raise SystemExit(1)
    srv.state.clear()
    srv.state.update({"version": 0, "updated": None, "docs": {}, "inbox_done": [], "inbox_last": None})
    for name in ("_status_cache", "_review_cache", "_stuck", "_first_seen"):
        c = getattr(srv, name, None)
        if isinstance(c, dict):
            c.clear()
    if hasattr(srv, "_archived_asks"):
        srv._archived_asks = {}             # this scenario's archive starts empty — no leak between scenarios
    if hasattr(srv, "_digest_last"):
        srv._digest_last[0] = ""
    for f in srv.OUTBOX.glob("*.md"):           # no signal file of an earlier scenario
        f.unlink()
    if srv.ARCHIVE_FILE.exists():               # archived cards of an earlier scenario do not leak into this one
        srv.ARCHIVE_FILE.unlink()
    if hasattr(srv, "_quota_seen"):
        srv._quota_seen[0] = None
    if hasattr(srv, "_quota_prev"):
        srv._quota_prev[0] = None


USED_COMMANDS = set()


def cmd(srv, text):
    """Expand and apply compact commands — what an inbox/*.txt file becomes."""
    for ln in text.splitlines():
        parts = ln.strip().split(None, 1)
        if parts and not parts[0].startswith("#") and parts[0].lower() in getattr(srv, "USAGE", {}):
            USED_COMMANDS.add(parts[0].lower())
    return srv.apply_ops(srv.compact_to_ops(text, srv.state["docs"]), "inbox test.txt")


def doc(srv, col, i):
    return srv.state["docs"].get(col, {}).get(i)


def logs(srv):
    return [e.get("text", "") for e in srv.state["docs"].get("log", {}).values()]


def digest(srv):
    return srv.DIGEST_FILE.read_text(encoding="utf-8") if srv.DIGEST_FILE.exists() else ""


def after_st(srv, aid):
    fn = getattr(srv, "after_state", None)
    if fn is None:
        return "?", ["no after_state"]
    return fn(srv.state["docs"], doc(srv, "asks", aid))


def queue_of(srv, aid, idx):
    fn = getattr(srv, "queue_block", None)
    if fn is None:
        return "no queue_block"
    return fn(srv.state["docs"], aid, idx)


def signal(srv, name, text, mtime):
    p = srv.OUTBOX / name
    p.write_text(text, encoding="utf-8")
    os.utime(p, (mtime, mtime))
    return p


def page_sent(srv, aid, idx, at=None):
    """The ops the page's "Sent" button sends (index.html sendPaste), minus the log entry."""
    a = doc(srv, "asks", aid)
    p = a["pastes"][idx]
    now = at or srv.utc_now()
    pastes = [dict(x, sent_at=now) if j == idx else x for j, x in enumerate(a["pastes"])]
    ops = [{"op": "update", "path": "asks/" + aid, "data": {"pastes": pastes}, "ifVersion": a["_v"]}]
    if p.get("agent"):
        d = {"state": "busy", "task": p.get("task") or p.get("label") or "", "since": now,
             "signal": p.get("signal") if p.get("signal") else {"__delete__": True}}
        ops.append({"op": "update", "path": "agents/" + p["agent"], "data": d})
    return srv.apply_ops(ops, "page")


def page_ok(srv, aid, idx):
    """The asks update behind "Did it" (own text)."""
    a = doc(srv, "asks", aid)
    pastes = [dict(x, ok_at=srv.utc_now()) if j == idx else x for j, x in enumerate(a["pastes"])]
    return srv.apply_ops([{"op": "update", "path": "asks/" + aid, "data": {"pastes": pastes}, "ifVersion": a["_v"]}], "page")


def page_done(srv, aid):
    return srv.apply_ops([{"op": "update", "path": "asks/" + aid,
                           "data": {"done": True, "done_at": srv.utc_now()}}], "page")


def page_unlock(srv, aid):
    a = doc(srv, "asks", aid)
    return srv.apply_ops([
        {"op": "update", "path": "asks/" + aid, "data": {"unlocked_at": srv.utc_now()}, "ifVersion": a["_v"]},
        {"op": "add", "collection": "log", "data": {"ts": srv.utc_now(), "text": "Opened out of turn: " + aid, "tone": "warn"}}], "page")


def expect_err(fn, needle, what):
    try:
        fn()
    except Exception as e:  # noqa: BLE001
        check(needle.lower() in str(e).lower(), "%s (refused: %s)" % (what, e))
    else:
        check(False, "%s (no refusal)" % what)


def inbox_file(srv, name, text, age):
    """An inbox file written `age` seconds ago (negative — a time in the future, another machine's clock)."""
    f = srv.INBOX / name
    f.write_text(text, encoding="utf-8")
    t = time.time() - age
    os.utime(f, (t, t))
    return f


def _self_names_ok(path: Path) -> str:
    """'' — имена в файле в порядке; иначе — текст ошибки. Имя уровня модуля, определённое дважды,
    или локальное имя, заслоняющее функцию модуля, которая вызывается в той же функции
    (module loading does not catch such errors)."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError) as e:
        return f"{type(e).__name__}: {e}"
    top_names: dict = {}
    functions = set()

    def merge_alt(out: dict, *branches: dict) -> None:
        """Слить имена альтернативных веток (if/else, try/except): имя, связанное по разу в каждой ветке,
        — одно определение; повтор внутри одной ветки — по-прежнему дубль. Присваивание внутри ветки
        после безусловного присваивания — замена значения, а не второе определение имени."""
        for name in set().union(*(b.keys() for b in branches)):
            counts = [b[name] for b in branches if name in b]
            if any(len(c) > 1 for c in counts):
                out.setdefault(name, []).extend(l for c in counts for l in c)
            elif name in out and all(kind == "assign" for _, kind in out[name] + counts[0]):
                continue
            else:
                out.setdefault(name, []).append(counts[0][0])

    def collect(stmts) -> dict:
        """Имена, связываемые на уровне модуля списком операторов — включая внутри if/try/for/with
        (та же область видимости); в тела вложенных def/class не спускаемся (их def сами имена
        связывают). AugAssign не определяет имя заново (x = 1; x += 1 — одно определение)."""
        out: dict = {}
        for node in stmts:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.setdefault(node.name, []).append((node.lineno, "def"))
                functions.add(node.name)
            elif isinstance(node, ast.ClassDef):
                out.setdefault(node.name, []).append((node.lineno, "def"))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    out.setdefault(a.asname or a.name.split(".")[0], []).append((node.lineno, "def"))
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for t in targets:
                    for n in ast.walk(t):
                        # только Name в Store-контексте — `x.y = 1` ставит атрибут, x заново не определяет
                        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
                            out.setdefault(n.id, []).append((node.lineno, "assign"))
            elif isinstance(node, ast.If):
                merge_alt(out, collect(node.body), collect(node.orelse))
            elif isinstance(node, ast.Try):
                parts = [collect(node.body + node.orelse + node.finalbody)]
                for h in node.handlers:
                    hd = collect(h.body)
                    if h.name:
                        hd.setdefault(h.name, []).append((h.lineno, "assign"))
                    parts.append(hd)
                merge_alt(out, *parts)
            elif isinstance(node, (ast.While, ast.With)):
                out2 = collect(node.body + node.orelse)
                for n, ls in out2.items():
                    out.setdefault(n, []).extend(ls)
            elif isinstance(node, ast.For):
                for t in ast.walk(node.target):
                    if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store):
                        out.setdefault(t.id, []).append((node.lineno, "assign"))
                for n, ls in collect(node.body + node.orelse).items():
                    out.setdefault(n, []).extend(ls)
        return out

    top_names = collect(tree.body)
    dups = {n: ls for n, ls in top_names.items() if len(ls) > 1}
    if dups:
        n, ls = sorted(dups.items())[0]
        return f"module-level name {n!r} is defined twice (lines {', '.join(str(line) for line, _ in ls)})"
    # локальное имя, заслоняющее вызываемую функцию модуля
    def own_nodes(fn):
        """Все узлы функции без спуска в тела вложенных def и class (def/class связывают своё имя
        в этой области; тело вложенного класса — своя область, не локалы функции)."""
        stack = list(fn.body)
        while stack:
            node = stack.pop()
            yield node
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                stack.extend(node.decorator_list + [node.args] + ([node.returns] if node.returns else []))
                continue
            if isinstance(node, ast.ClassDef):
                stack.extend(node.decorator_list + node.bases + node.keywords)
                continue
            stack.extend(ast.iter_child_nodes(node))

    def bound(fn) -> set:
        names = set()                            # параметры не считаем: `def x(log): log(...)` — обычный
                                                 # колбэк-параметр, а не заслонение функции модуля
        globs = {n for node in own_nodes(fn) if isinstance(node, ast.Global) for n in node.names} | \
                {n for node in own_nodes(fn) if isinstance(node, ast.Nonlocal) for n in node.names}
        comp_nodes = {id(n) for node in own_nodes(fn) if isinstance(node, ast.comprehension)
                      for n in ast.walk(node.target) if isinstance(n, ast.Name)}   # переменные включений — своя область
        for node in own_nodes(fn):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and id(node) not in comp_nodes:
                names.add(node.id)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                names.add(node.name)
            elif isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
                names.add(node.target.id)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    names.add(a.asname or a.name.split(".")[0])
        return names - globs

    for fn in (n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))):
        own = bound(fn)
        for node in own_nodes(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
                    and node.func.id in own and node.func.id in functions:
                return f"{fn.name}: local name {node.func.id!r} shadows a module function (called on line {node.lineno})"
    return ""


def page_fn(page, name):
    """One top-level function or const of the page's script (two-space indent) with its body, or None."""
    m = re.search(r"^  (?:async function|function|const) %s\b.*$" % re.escape(name), page, re.M)
    if not m:
        return None
    out = [m.group(0)]
    for ln in page[m.end() + 1:].split("\n"):
        if ln.startswith("    ") or not ln.strip() or re.match(r"  [})\]]", ln):
            out.append(ln)
        else:
            break
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out) + "\n"


PAGE_STUBS = """
const st = { asks: [], archived: {}, agents: [] };
let sent = null;
let selHold = 0;
let write = async (ops) => { sent = ops; return {}; };
let refresh = async () => {};
let lang = "en";
const toastMessages = [];
const toast = (m) => { toastMessages.push(String(m)); }, agentName = (id) => id;
const logOp = (text, tone) => ({ op: "add", collection: "log", data: { text, tone } });
const STATUS = {}, STAGE_LABEL = {}, AGENT = {}, AHEAD = {}, THEME_LABEL = {}, WLAB = {};
"""


def run_page(names, body, data):
    """The page's functions `names` under node with `body` reading `data` (JSON on stdin as D); the printed JSON back.
    None — node is not here; a string — the page lacks a function or node failed."""
    node = shutil.which("node")
    if not node:
        return None
    page = (HERE / "pult" / "index.html").read_text(encoding="utf-8")
    infra = ["I18N", "fillTemplate", "pluralIndex", "langForms", "t", "tEn", "plural", "releaseActionSelection"]
    allnames = infra + [n for n in names if n not in infra]
    parts = [page_fn(page, n) for n in allnames]
    missing = [n for n, p in zip(allnames, parts) if p is None]
    if missing:
        return "the page has no " + ", ".join(missing)
    stubs = PAGE_STUBS.replace("let refresh = async () => {};\n", "") if "refresh" in allnames else PAGE_STUBS
    js = stubs + "".join(parts) + "const D = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n(async () => {\n" \
        + body + "\n})().catch(e => { console.error(e); process.exit(1); });\n"
    fd, jspath = tempfile.mkstemp(prefix="pult-page-", suffix=".js")   # a file, not node -e: the command-line length limit on Windows
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(js)
        r = subprocess.run([node, jspath], input=json.dumps(data), capture_output=True, text=True, encoding="utf-8", errors="replace")
    finally:
        Path(jspath).unlink(missing_ok=True)
    err = (r.stderr.strip() or r.stdout.strip())[-300:]
    if r.returncode != 0:
        return "node rc=%s [%s]: %s" % (r.returncode, ", ".join(names), err)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return "node [%s]: %s" % (", ".join(names), err)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--server", default=str(HERE / "pult" / "server.py"), help="server.py to check (default: tools/pult/server.py)")
    args = ap.parse_args()
    srv = load_server(Path(args.server).resolve())
    tmp = Path(tempfile.mkdtemp(prefix="pult-test-"))
    try:
        aim(srv, tmp)

        with scenario("after= — the bare condition, removal, errors"):
            cmd(srv, 'agent ag1 "S" group=code\nagent ag2 "T" group=code\nask aa1 "First" when=now\nend\n')
            cmd(srv, 'ask aa2 "Second" after=aa1\nend\n')
            check((doc(srv, "asks", "aa2") or {}).get("after") == ["aa1"], "after=aa1 lands on the card")
            st, why = after_st(srv, "aa2")
            check(st == "wait" and why == ["aa1 is not done"], "a bare after= waits while the card is not done %s" % ((st, why),))
            check("[locked: aa1 is not done]" in digest(srv), "the digest shows the locked card")
            expect_err(lambda: cmd(srv, 'ask aa3 "X" after=zz9\nend\n'), "card in after=", "after=<missing card> is refused")
            expect_err(lambda: cmd(srv, 'ask aa2 after=aa2\nend\n'), "itself", "after=<the card itself> is refused")
            expect_err(lambda: cmd(srv, 'ask aa2 after=aa1:bogus\nend\n'), "unknown condition", "after=<bad kind> is refused")
            cmd(srv, 'ask aa2 after=-\nend\n')
            a2 = doc(srv, "asks", "aa2")
            check("after" not in a2 and "unlocked_at" not in a2, "after=- removes the condition (and any out-of-turn mark)")
            check("[locked" not in digest(srv), "the digest no longer shows the card as locked")
            cmd(srv, 'ask aa2 "Second" after=aa1\nend\n')
            cmd(srv, 'done aa1\nend\n')
            st, _ = after_st(srv, "aa2")
            check(st == "ok" and "[locked" not in digest(srv), "the bare condition is met once the card is done")

        with scenario("after=…:checked — the checked command; a new text clears the mark"):
            reset(srv)
            cmd(srv, 'ask aa1 "First"\nask aa2 "Second" after=aa1:checked\nend\n')
            st, why = after_st(srv, "aa2")
            check(st == "wait" and "not checked" in why[0], "after=…:checked waits for the coordinator %s" % ((st, why),))
            # the real inbox path, .txt file end to end: the result file lands, checked_at is written
            old_t = time.time() - 60
            f = srv.INBOX / "20261121-1200-t-checked.txt"
            f.write_text('checked aa1\nend\n', encoding="utf-8")
            os.utime(f, (old_t, old_t))
            srv._inbox_one(f)
            res = srv.DONE / (f.stem + ".result.json")
            got = doc(srv, "asks", "aa1") or {}
            check(res.exists() and json.loads(res.read_text(encoding="utf-8")).get("ok"), "checked runs through a real inbox file")
            check(bool(got.get("checked_at")), "checked writes asks/<id>.checked_at")
            st, _ = after_st(srv, "aa2")
            check(st == "ok", "after=…:checked opens after checked")
            check(any("Pass checked by the coordinator: aa1" in t for t in logs(srv)), "checked writes a log entry")
            cmd(srv, 'paste aa1 - "Note" <<<\na line\n>>>\nend\n')
            check("checked_at" in (doc(srv, "asks", "aa1") or {}), "an owner's note (-) keeps the checked mark")
            cmd(srv, 'agent ag1 "S" group=code\npaste aa1 ag1 "Next" <<<\na line\n>>>\nend\n')
            check("checked_at" not in (doc(srv, "asks", "aa1") or {}), "a new session text on the card clears checked_at")
            expect_err(lambda: cmd(srv, 'checked zz9\nend\n'), "no such", "checked <missing card> is refused")

        with scenario("an after= loop is refused at write — the file does not apply"):
            reset(srv)
            cmd(srv, 'ask aa1 "A"\nask aa2 "B"\nend\n')
            cmd(srv, 'ask aa1 after=aa2\nend\n')                                # aa1 waits on aa2 — fine
            expect_err(lambda: cmd(srv, 'ask aa2 after=aa1\nend\n'), "loop",
                       "after= closing the loop aa2 → aa1 → aa2 is refused")
            check(not (doc(srv, "asks", "aa2") or {}).get("after"),
                  "…and the refused write leaves no after= on aa2")
            cmd(srv, 'ask aa3 "C" after=aa1\nend\n')                            # aa3 → aa1 → aa2
            expect_err(lambda: cmd(srv, 'ask aa2 after=aa3\nend\n'), "loop",
                       "a longer loop aa2 → aa3 → aa1 → aa2 is refused too")
            expect_err(lambda: cmd(srv, 'ask aa4 "D" after=aa4\nend\n'), "itself",
                       "after=<self> is still refused")

        with scenario("signal_review fails closed — negations, template, round lists, a second review"):
            base = [
                ("REVIEW: APPROVED — ai-review round 2 of 3; second review — REJECTED", "REJECTED"),
                ("REVIEW: APPROVED — ai-review round 2 of 3\nsecond review — REJECTED", "REJECTED"),
                ("REVIEW: APPROVED — ai-review round 2 of 3\nsecond review — APPROVED too", "APPROVED"),
                ("REVIEW: APPROVED — round 1\nsecond review — NOT APPROVED", ""),
            ]
            for i, (rtxt, want) in enumerate(base):
                name = "rt%d.md" % i
                (srv.OUTBOX / name).write_text("STATUS: DONE\n%s\n" % rtxt, encoding="utf-8")
                check(srv.signal_review(name, time.time()) == want, "filled-template verdict %d → %s" % (i, want))
            (srv.OUTBOX / "rt-rep.md").write_text("REVIEW: APPROVED — first pass\nNOTES: x\nREVIEW: REJECTED — second pass\n",
                                                 encoding="utf-8")
            check(srv.signal_review("rt-rep.md", time.time()) == "REJECTED",
                  "a repeated REVIEW: line still overrules an earlier APPROVED")
            reset(srv)
            cases = [
                ("REVIEW: none — not approved yet\n", ""),
                ("REVIEW: NOT APPROVED\n", ""),
                ("REVIEW: no APPROVED\n", ""),
                ("REVIEW: APPROVED | REJECTED | none — заполнить\n", ""),
                ("REVIEW: ai-review р.3 — APPROVED\n", ""),
                ("REVIEW: pending; expecting APPROVED\n", ""),
                ("REVIEW: ai-review р.3 — APPROVED\n- р.4 — REJECTED\n", ""),
                ("REVIEW: APPROVED-PARTIAL — ждёт правок\n", "APPROVED-PARTIAL"),
                ("REVIEW: REJECTED — переделать\n", "REJECTED"),
                ("REVIEW:\n- р.1 — REJECTED\n- р.2 — APPROVED\n", "APPROVED"),
                ("REVIEW:\n- р.1 — APPROVED\n- р.2 — не APPROVED\n", ""),
            ]
            for i, (body, want) in enumerate(cases):
                p = signal(srv, "rv%d.md" % i, body, time.time() + i)
                check(srv.signal_review(p.name, os.path.getmtime(p)) == want,
                      "signal_review(%r) = %r" % (body.strip().split("\n")[0], want))

        with scenario("a condition card that left for the archive is a failed condition"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Cond" when=now\n'
                     'paste aa1 ag1 "T" signal=ax <<<\nx\n>>>\n'
                     'ask aa2 "Dep" after=aa1:signal\nask aa3 "DepC" after=aa1:checked\nend\n')
            check(after_st(srv, "aa2")[0] == "wait", "while aa1 is on the board, the dependent waits")
            srv.archive("asks", "aa1", doc(srv, "asks", "aa1"))
            del srv.state["docs"]["asks"]["aa1"]
            st, why = after_st(srv, "aa2")
            check(st == "fail" and "archive" in (why[0] or ""),
                  "an archived :signal condition card → 'condition not met': %s" % ((st, why),))
            st, why = after_st(srv, "aa3")
            check(st == "fail" and "archive" in (why[0] or ""), "…same for :checked")
            srv.write_digest()
            check("condition not met" in digest(srv), "…and the digest marks it for the coordinator")
            reset(srv)
            cmd(srv, 'ask aa4 "Done" when=now\nask aa5 "Dep" after=aa4\nask aa6 "DepT" after=aa4:signal\nend\n')
            srv.apply_ops([{"op": "update", "path": "asks/aa4", "ifVersion": doc(srv, "asks", "aa4")["_v"],
                            "data": {"done": True}}], "test")
            srv.archive("asks", "aa4", doc(srv, "asks", "aa4"))
            del srv.state["docs"]["asks"]["aa4"]
            check(after_st(srv, "aa5")[0] == "ok", "a bare condition on a card archived DONE stays met")
            check(after_st(srv, "aa6")[0] == "fail", "…while a typed one fails")

        with scenario("the signal window reaches back at most 24 h before \"Sent\""):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "T" when=now\n'
                     'paste aa1 ag1 "T" signal=w24 <<<\nx\n>>>\nask aa2 "Dep" after=aa1:signal\nend\n')
            t0 = time.time()
            a1 = doc(srv, "asks", "aa1")
            srv.apply_ops([{"op": "update", "path": "asks/aa1", "ifVersion": a1["_v"],
                            "data": {"pastes": [dict(a1["pastes"][0], added_at=srv.iso_from_ts(t0 - 3 * 86400),
                                                     sent_at=srv.iso_from_ts(t0))]}}], "test")
            signal(srv, "w24-old.md", "STATUS: DONE\n", t0 - 2 * 86400)   # inside added_at's raw span, before Sent−24h
            srv.check_outbox()
            check(not doc(srv, "asks", "aa1")["pastes"][0].get("sig_file"),
                  "a file older than Sent−24h does not count, however old added_at is")
            signal(srv, "w24-new.md", "STATUS: DONE\n", t0 - 3600)        # inside the day before "Sent"
            srv.check_outbox()
            check(doc(srv, "asks", "aa1")["pastes"][0].get("sig_file") == "w24-new.md",
                  "a file inside the 24 h before «Sent» still counts")

        with scenario("a new session text re-locks a card opened out of turn"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "First"\nask aa2 "Locked" after=aa1\n'
                     'paste aa2 ag1 "Task" <<<\nx\n>>>\nend\n')
            page_unlock(srv, "aa2")
            check(bool((doc(srv, "asks", "aa2") or {}).get("unlocked_at")), "opened out of turn")
            cmd(srv, 'paste aa2 - "Note" <<<\nn\n>>>\nend\n')
            check(bool((doc(srv, "asks", "aa2") or {}).get("unlocked_at")),
                  "an owner's note (-) keeps unlocked_at")
            cmd(srv, 'paste aa2 ag1 "Next" <<<\ny\n>>>\nend\n')
            a2 = doc(srv, "asks", "aa2") or {}
            check("unlocked_at" not in a2, "a new session text clears unlocked_at")
            check(after_st(srv, "aa2")[0] == "wait", "…and the condition locks the card again")

        with scenario("after=…:signal — the text's signal unlocks the dependent card"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "First" when=now\n'
                     'paste aa1 ag1 "Task" signal=sig1 <<<\nrun it\n>>>\nask aa2 "Second" after=aa1:signal\nend\n')
            st, why = after_st(srv, "aa2")
            check(st == "wait" and why == ["aa1 is not sent"], "after=…:signal waits for the text to be sent first %s" % ((st, why),))
            page_sent(srv, "aa1", 0)
            st, why = after_st(srv, "aa2")
            check(st == "wait" and why == ["no signal of aa1"], "after=…:signal then waits for the signal %s" % ((st, why),))
            p1 = doc(srv, "asks", "aa1")["pastes"][0]
            base = srv.parse_iso(p1["sent_at"])
            signal(srv, "sig1-20261121-1300.md", "STATUS: DONE\n", base + 10)
            srv.check_outbox()
            p1 = doc(srv, "asks", "aa1")["pastes"][0]
            check(p1.get("sig_file") == "sig1-20261121-1300.md" and p1.get("sig_status") == "DONE" and p1.get("sig_at"),
                  "the server writes sig_file/sig_at/sig_status onto the condition card's text %s" % {k: p1.get(k) for k in ("sig_file", "sig_at", "sig_status")})
            st, _ = after_st(srv, "aa2")
            check(st == "ok" and any("Opened: aa2" in t for t in logs(srv)), "the dependent card opens by the signal (a log entry too)")
            check("sig1-20261121" in digest(srv) and "[DONE]" in digest(srv), "the digest shows the signal on the text")

        with scenario("after=…:approved — APPROVED, REJECTED, no verdict"):
            for verdict, body, want, why_has in (
                    ("APPROVED", "REVIEW: APPROVED — all is well\nSTATUS: DONE\n", "ok", ""),
                    ("REJECTED", "REVIEW: REJECTED — see notes\nSTATUS: DONE\n", "fail", "REJECTED"),
                    ("PARTIAL", "REVIEW: APPROVED-PARTIAL — half\nSTATUS: DONE\n", "fail", "APPROVED-PARTIAL"),
                    ("NONE", "REVIEW: none\n", "fail", "no verdict"),
                    ("TPL", "REVIEW: APPROVED | REJECTED | none — round 1 of 1\nSTATUS: DONE\n", "fail", "DONE"),
                    ("CONT", "REVIEW:\n- notes about the review\n- APPROVED\nSTATUS: DONE\n", "ok", "")):
                reset(srv)
                cmd(srv, 'agent ag1 "S" group=code\nask aa1 "First"\n'
                         'paste aa1 ag1 "Task" signal=sig2 <<<\nrun it\n>>>\nask aa2 "Second" after=aa1:approved\nend\n')
                page_sent(srv, "aa1", 0)
                base = srv.parse_iso(doc(srv, "asks", "aa1")["pastes"][0]["sent_at"])
                signal(srv, "sig2-20261121-%s.md" % verdict.lower(), body, base + 10)
                srv.check_outbox()
                st, why = after_st(srv, "aa2")
                check(st == want and (not why_has or any(why_has in w for w in why)),
                      "after=…:approved with a %s signal → %s %s" % (verdict, want, (st, why)))
                if want == "fail":
                    check(any("Condition not met: aa2" in t for t in logs(srv)), "a failed condition writes a log entry")
                    check("! condition not met" in digest(srv) and "rewrite" in digest(srv), "the digest marks the failed condition red")
                    expect_err(lambda: page_sent(srv, "aa2", 0) if doc(srv, "asks", "aa2").get("pastes") else page_done(srv, "aa2"),
                               "locked", "the page cannot finish a card whose condition failed")
            # :signal ignores the verdict — the same REJECTED signal unlocks a :signal condition
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "First"\n'
                     'paste aa1 ag1 "Task" signal=sig3 <<<\nrun it\n>>>\nask aa2 "Second" after=aa1:signal\nend\n')
            page_sent(srv, "aa1", 0)
            base = srv.parse_iso(doc(srv, "asks", "aa1")["pastes"][0]["sent_at"])
            signal(srv, "sig3-20261121-rej.md", "REVIEW: REJECTED\nSTATUS: DONE\n", base + 10)
            srv.check_outbox()
            st, _ = after_st(srv, "aa2")
            check(st == "ok", "a :signal condition opens on any signal — the verdict is only for :approved")

        with scenario("the queue of one session's texts"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa3 "Two texts" when=now\n'
                     'paste aa3 ag1 "Part 1" signal=q1 <<<\none\n>>>\npaste aa3 ag1 "Part 2" <<<\ntwo\n>>>\nend\n')
            check(queue_of(srv, "aa3", 1) and "aa3" in queue_of(srv, "aa3", 1) and "Part 1" in queue_of(srv, "aa3", 1),
                  "a session's second text in one card is queued behind the first: %r" % queue_of(srv, "aa3", 1))
            check(queue_of(srv, "aa3", 0) == "", "the first text is free")
            expect_err(lambda: page_sent(srv, "aa3", 1), "first aa3", "the page's \"Sent\" on a queued text is refused")
            page_sent(srv, "aa3", 0)
            check("session" in queue_of(srv, "aa3", 1) and "working now" in queue_of(srv, "aa3", 1),
                  "while the session works on the previous text, the next is queued: %r" % queue_of(srv, "aa3", 1))
            base = srv.parse_iso(doc(srv, "asks", "aa3")["pastes"][0]["sent_at"])
            signal(srv, "q1-20261121-1500.md", "STATUS: DONE\n", base + 10)
            srv.check_outbox()
            check((doc(srv, "agents", "ag1") or {}).get("state") == "review", "the signal moves the session to review")
            check(queue_of(srv, "aa3", 1) == "", "the next text of the session is free once the session is done")
            page_sent(srv, "aa3", 1)
            check(doc(srv, "asks", "aa3")["pastes"][1].get("sent_at"), "…and the page can send it")

        with scenario("the queue across cards — an earlier open card goes first"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Earlier" when=now\npaste aa1 ag1 "First text" <<<\nx\n>>>\nend\n')
            cmd(srv, 'ask aa2 "Later" when=now\npaste aa2 ag1 "Second text" <<<\ny\n>>>\nend\n')
            check("aa1" in queue_of(srv, "aa2", 0) and "First text" in queue_of(srv, "aa2", 0),
                  "a text of the same session in an earlier open card blocks the next card: %r" % queue_of(srv, "aa2", 0))
            expect_err(lambda: page_sent(srv, "aa2", 0), "first aa1", "the page's \"Sent\" across cards is refused")
            cmd(srv, 'done aa1\nend\n')
            check(queue_of(srv, "aa2", 0) == "", "a done card does not block")

        with scenario("the queue skips an earlier card itself locked by after="):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Earlier" when=now\n'
                     'paste aa1 ag1 "A text" <<<\nx\n>>>\n'
                     'ask aa2 "Later" when=now\npaste aa2 ag1 "B text" signal=q7 <<<\ny\n>>>\nend\n')
            cmd(srv, 'ask aa1 after=aa2:checked\nend\n')   # reorder: B first — A waits on B's checked pass
            check(after_st(srv, "aa1")[0] == "wait", "A is locked by after=aa2:checked")
            check(queue_of(srv, "aa2", 0) == "",
                  "B is NOT queued behind the locked A — no deadlock: %r" % queue_of(srv, "aa2", 0))
            page_sent(srv, "aa2", 0)                        # B's own text sends
            base = srv.parse_iso(doc(srv, "asks", "aa2")["pastes"][0]["sent_at"])
            signal(srv, "q7-20261121-1900.md", "STATUS: DONE\n", base + 10)
            srv.check_outbox()
            cmd(srv, 'checked aa2\nend\n')
            check(after_st(srv, "aa1")[0] == "ok" and queue_of(srv, "aa1", 0) == "",
                  "after B's signal + `checked aa2`, A unlocks and its text is free")
        with scenario("the queue — the ordinary order still holds (B after=A)"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Earlier" when=now\n'
                     'paste aa1 ag1 "A text" signal=q8 <<<\nx\n>>>\n'
                     'ask aa2 "Later" when=now after=aa1:checked\n'
                     'paste aa2 ag1 "B text" <<<\ny\n>>>\nend\n')
            check("aa1" in queue_of(srv, "aa2", 0),
                  "B stays queued behind the earlier OPEN card A: %r" % queue_of(srv, "aa2", 0))
            page_sent(srv, "aa1", 0)
            base = srv.parse_iso(doc(srv, "asks", "aa1")["pastes"][0]["sent_at"])
            signal(srv, "q8-20261121-2000.md", "STATUS: DONE\n", base + 10)
            srv.check_outbox()
            cmd(srv, 'checked aa1\nend\n')
            check(after_st(srv, "aa2")[0] == "ok" and queue_of(srv, "aa2", 0) == "",
                  "after A's signal and `checked aa1`, B is free")

        with scenario("the lock guard on the page and \"Open out of turn\""):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "First"\nask aa2 "Locked" after=aa1\n'
                     'paste aa2 ag1 "Task" <<<\nrun it\n>>>\npaste aa2 - "Own note" <<<\nread it\n>>>\nend\n')
            expect_err(lambda: page_sent(srv, "aa2", 0), "card aa2 is locked", "the page's \"Sent\" on a locked card is refused")
            expect_err(lambda: page_ok(srv, "aa2", 1), "card aa2 is locked", "the page's \"Did it\" on a locked card is refused")
            expect_err(lambda: page_done(srv, "aa2"), "card aa2 is locked", "the page's \"Done\" on a locked card is refused")
            page_unlock(srv, "aa2")
            check((doc(srv, "asks", "aa2") or {}).get("unlocked_at"), "\"Open out of turn\" writes unlocked_at")
            page_sent(srv, "aa2", 0)
            check(doc(srv, "asks", "aa2")["pastes"][0].get("sent_at"), "…and the page can send on the opened card")
            check("[opened out of turn" in digest(srv), "the digest marks the opened card")
            cmd(srv, 'ask aa2 after=aa1\nend\n')
            check("unlocked_at" not in doc(srv, "asks", "aa2"), "a new after= locks an out-of-turn card again")
            # the coordinator is not the page: an inbox "done" applies on a locked card
            cmd(srv, 'done aa2\nend\n')
            check((doc(srv, "asks", "aa2") or {}).get("done"), "the coordinator's own writes are not blocked by the lock")

        with scenario("the signal boundary — \"Sent\" pressed after the signal"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "First" when=now\n'
                     'paste aa1 ag1 "Task" signal=sig9 once <<<\nrun it\n>>>\nend\n')
            t0 = time.time() - 3600
            added = srv.iso_from_ts(t0)
            sent = srv.iso_from_ts(t0 + 1800)                                  # "Sent" half an hour after the text appeared
            a1 = doc(srv, "asks", "aa1")
            srv.apply_ops([{"op": "update", "path": "asks/aa1", "ifVersion": a1["_v"],
                            "data": {"pastes": [dict(a1["pastes"][0], added_at=added, sent_at=sent)]}},
                           {"op": "update", "path": "agents/ag1", "data": {"state": "busy", "task": "Task", "since": sent, "signal": "sig9"}}], "test")
            signal(srv, "sig9-20261121-1600.md", "STATUS: DONE\n", t0 + 300)     # the signal is newer than the text, older than "Sent"
            srv.check_outbox()
            ag1 = doc(srv, "agents", "ag1") or {}
            check(ag1.get("state") == "idle" and ag1.get("archived"),
                  "a signal between the text's appearance and \"Sent\" still counts (one-shot → archive): %s" % ag1.get("state"))
            cmd(srv, 'ask aa2 "Next" after=aa1:signal\nend\n')
            srv.check_outbox()                                               # the next pass writes sig_* and the dependent opens
            check(doc(srv, "asks", "aa1")["pastes"][0].get("sig_file") == "sig9-20261121-1600.md",
                  "…and the signal counts for the dependent card's condition too")
            st, _ = after_st(srv, "aa2")
            check(st == "ok", "after=…:signal opens on such a signal")

        with scenario("a counted signal does not count again — the same signal= on the next text"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Texts" when=now\n'
                     'paste aa1 ag1 "T1" signal=sig8 <<<\none\n>>>\nask aa2 "Dep" after=aa1:signal\nend\n')
            page_sent(srv, "aa1", 0)
            base = srv.parse_iso(doc(srv, "asks", "aa1")["pastes"][0]["sent_at"])
            signal(srv, "sig8-20261121-1700.md", "STATUS: DONE\n", base + 10)
            srv.check_outbox()
            ag1 = doc(srv, "agents", "ag1") or {}
            check(ag1.get("state") == "review" and ag1.get("sig_seen"),
                  "the first text's signal is counted — and remembered in agents/<id>.sig_seen")
            cmd(srv, 'paste aa1 ag1 "T2" signal=sig8 <<<\ntwo\n>>>\nend\n')      # the next text reuses the prefix
            a1 = doc(srv, "asks", "aa1")
            srv.apply_ops([{"op": "update", "path": "asks/aa1", "ifVersion": a1["_v"],     # the text appeared before the file did
                            "data": {"pastes": [a1["pastes"][0], dict(a1["pastes"][1], added_at=srv.iso_from_ts(base - 60))]}}], "test")
            page_sent(srv, "aa1", 1)                                                      # "Sent" now — after the old file
            srv.check_outbox()
            check((doc(srv, "agents", "ag1") or {}).get("state") == "busy",
                  "the session is not finished by the earlier text's file again (sig_seen)")
            p2 = doc(srv, "asks", "aa1")["pastes"][1]
            check(not p2.get("sig_file"), "…and does not land on the next text as its signal")
            st, why = after_st(srv, "aa2")
            check(st == "wait", "…so the dependent card still waits %s" % ((st, why),))
            signal(srv, "sig8-20261121-1800.md", "STATUS: DONE\n", time.time() + 2)          # the next text's own signal
            srv.check_outbox()
            check(doc(srv, "asks", "aa1")["pastes"][1].get("sig_file") == "sig8-20261121-1800.md",
                  "a new file of the same prefix counts for the next text")
            check(doc(srv, "asks", "aa1")["pastes"][0].get("sig_file") == "sig8-20261121-1700.md",
                  "…while T1's sig_* stay fixed on its own counted file")
            st, _ = after_st(srv, "aa2")
            check(st == "ok", "…and opens the dependent card")
            a1 = doc(srv, "asks", "aa1")                                              # a re-Sent starts a new signal round
            srv.apply_ops([{"op": "update", "path": "asks/aa1", "ifVersion": a1["_v"],
                            "data": {"pastes": [a1["pastes"][0],
                                                dict(a1["pastes"][1], sent_at=srv.utc_now())]}}], "test")
            check(not doc(srv, "asks", "aa1")["pastes"][1].get("sig_file"),
                  "…and a fresh sent_at clears the text's old sig_*")

        with scenario("an owner's note keeps the checked mark — only a session text clears it"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Card"\nend\n')
            cmd(srv, 'checked aa1\nend\n')
            cmd(srv, 'paste aa1 - "Note" <<<\nread later\n>>>\nend\n')
            check(bool((doc(srv, "asks", "aa1") or {}).get("checked_at")),
                  "paste with agent '-' keeps checked_at")
            cmd(srv, 'paste aa1 ag1 "Next pass" <<<\nx\n>>>\nend\n')
            check(not (doc(srv, "asks", "aa1") or {}).get("checked_at"),
                  "…a session text clears it")

        with scenario("an exact signal name beats a file that only starts with it"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "A" when=now\n'
                     'paste aa1 ag1 "T" signal=b12 <<<\nx\n>>>\nend\n')
            page_sent(srv, "aa1", 0)
            base = srv.parse_iso(doc(srv, "asks", "aa1")["pastes"][0]["sent_at"])
            signal(srv, "b12-r2.md", "STATUS: DONE\n", base + 20)     # the newer file, but the name is a longer one
            signal(srv, "b12.md", "STATUS: DONE\n", base + 10)        # the older file — and the name is the signal exactly
            srv.check_outbox()
            check((doc(srv, "agents", "ag1") or {}).get("signal_file") == "b12.md",
                  "the exact file name wins over a newer prefix-only match: %s" % (doc(srv, "agents", "ag1") or {}).get("signal_file"))

        with scenario("a done card younger than 48 hours is not archived — checked and paste still work"):
            reset(srv)
            now = time.time()
            for i in range(16):                                     # more than KEEP_DONE_ASKS, all younger than DONE_ASKS_MIN_H
                d = "y%02d" % i
                cmd(srv, 'ask %s "Done %d"\nend\n' % (d, i))
                a = doc(srv, "asks", d)
                srv.apply_ops([{"op": "update", "path": "asks/" + d, "ifVersion": a["_v"],
                                "data": {"done": True, "done_at": srv.iso_from_ts(now - i * 60)}}], "test")
            for i in range(4):
                d = "o%02d" % i
                cmd(srv, 'ask %s "Old %d"\nend\n' % (d, i))
                a = doc(srv, "asks", d)
                srv.apply_ops([{"op": "update", "path": "asks/" + d, "ifVersion": a["_v"],
                                "data": {"done": True, "done_at": srv.iso_from_ts(now - 60 * 3600)}}], "test")
            srv.trim(srv.state["docs"])
            check(all(doc(srv, "asks", "y%02d" % i) is not None for i in range(16)),
                  "a card done under 48 hours ago survives the trim even over the cap")
            check(all(doc(srv, "asks", "o%02d" % i) is None for i in range(4)),
                  "…while the older ones leave")
            cmd(srv, 'checked y00\nend\n')
            check((doc(srv, "asks", "y00") or {}).get("checked_at"), "checked on the young done card works")
            cmd(srv, 'paste y00 - "Late note" <<<\nnote\n>>>\nend\n')
            check((doc(srv, "asks", "y00") or {}).get("done") is False, "paste on it works too — and reopens the card")
            for i in range(srv.DONE_ASKS_MAX + 5):            # over the safety cap — youngest still kept at 200
                d = "z%03d" % i
                srv.state["docs"].setdefault("asks", {})[d] = {
                    "title": "Cap %d" % i, "done": True,
                    "done_at": srv.iso_from_ts(now - i * 30), "_v": 1}
            srv.trim(srv.state["docs"])
            left = [k for k, v in srv.state["docs"]["asks"].items() if v.get("done")]
            check(len(left) == srv.DONE_ASKS_MAX,
                  "the 48-hour rule is capped at DONE_ASKS_MAX (%d kept of %d)"
                  % (len(left), srv.DONE_ASKS_MAX + 5))

        with scenario("a step written again clears the marks — and the signals — of the steps after it"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa9 "Steps" steps when=now\n'
                     'paste aa9 - "P1" <<<\none\n>>>\npaste aa9 ag1 "P2" signal=sg9 <<<\ntwo\n>>>\npaste aa9 - "P3" <<<\nthree\n>>>\nend\n')
            a9 = doc(srv, "asks", "aa9")
            srv.apply_ops([{"op": "update", "path": "asks/aa9", "ifVersion": a9["_v"],
                            "data": {"pastes": [dict(a9["pastes"][0], ok_at="t1"),
                                                dict(a9["pastes"][1], sent_at="t2", sig_file="sg9-1.md", sig_at="t3",
                                                     sig_status="DONE", sig_review="APPROVED"),
                                                dict(a9["pastes"][2], ok_at="t4")]}}], "test")
            cmd(srv, 'paste aa9 - "P1" <<<\none again\n>>>\nend\n')
            ps = doc(srv, "asks", "aa9")["pastes"]
            check(all(not ps[j].get(k) for j in (1, 2) for k in ("ok_at", "sent_at", "sig_file", "sig_at", "sig_status", "sig_review")),
                  "the marks and the old signal of the steps after the rewritten one are gone %s" % [ps[1], ps[2]])

        with scenario("an old state.json without the new fields"):
            srv.state.clear()
            srv.state.update({"version": 3, "updated": None, "inbox_done": [], "inbox_last": None,
                              "docs": {"agents": {"ag1": {"name": "S", "state": "idle", "_v": 1}},
                                       "asks": {"aa1": {"title": "Old card", "when": "now", "order": 1, "done": False,
                                                        "pastes": [{"label": "T", "text": "x", "agent": "ag1"}], "_v": 1}}}})
            srv.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
            srv.save_state()
            fresh = srv.load_state()
            check(isinstance(fresh.get("docs"), dict) and fresh["docs"]["asks"]["aa1"]["title"] == "Old card",
                  "an old state.json without after/checked_at/added_at/created_at loads")
            srv.state.clear(); srv.state.update(fresh)
            check(after_st(srv, "aa1")[0] == "ok" and queue_of(srv, "aa1", 0) == "",
                  "a card without the new fields is neither locked nor queued")
            srv.apply_ops([{"op": "set", "path": "asks/zz9",
                            "data": {"title": "Fresh", "when": "now", "pastes": []}}], "test")
            check(bool(doc(srv, "asks", "zz9").get("created_at")),
                  "a write back-fills created_at on a card that arrives without it")

        with scenario("the digest — queued and stale lines"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa3 "Two texts" when=now\n'
                     'paste aa3 ag1 "Part 1" <<<\none\n>>>\npaste aa3 ag1 "Part 2" <<<\ntwo\n>>>\nend\n')
            a3 = doc(srv, "asks", "aa3")
            two_days = srv.iso_from_ts(time.time() - 2 * 86400)
            srv.apply_ops([{"op": "update", "path": "asks/aa3", "ifVersion": a3["_v"],
                            "data": {"pastes": [dict(p, added_at=two_days) for p in a3["pastes"]]}}], "test")
            d = digest(srv)
            check("locked: first" in d and "Part 1" in d, "the digest shows a queued text: %s" % [x for x in d.splitlines() if "Part 2" in x])
            check("not sent 2 d." in d, "the digest marks a \"now\" card unsent for over a day")
            check("unsent for over a day: 1" in d, "the digest header counts the stale cards")

        with scenario("the condition follows the last signal text — a new round re-locks"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Cond" when=now\n'
                     'paste aa1 ag1 "R1" signal=sv1 <<<\nx\n>>>\n'
                     'ask aa2 "Dep" after=aa1:approved when=now\n'
                     'paste aa2 ag1 "D1" <<<\ny\n>>>\npaste aa2 ag1 "D2" <<<\nz\n>>>\nend\n')
            page_sent(srv, "aa1", 0)
            signal(srv, "sv1.md", "STATUS: DONE\nREVIEW: APPROVED\n", time.time())
            srv.check_outbox()
            check(after_st(srv, "aa2")[0] == "ok", "round 1 approved — the dependent opens")
            page_sent(srv, "aa2", 0)                                # D1 leaves; D2 still waits — a partially sent dependent
            check(bool(doc(srv, "asks", "aa2")["pastes"][0].get("sent_at")),
                  "…the dependent's already-sent texts are there")
            srv.apply_ops([{"op": "update", "path": "agents/ag1",
                            "data": {"state": "idle", "since": {"__delete__": True}, "task": {"__delete__": True}}}], "test")
            cmd(srv, 'paste aa1 ag1 "R2" signal=sv2 <<<\ny\n>>>\nend\n')
            st, why = after_st(srv, "aa2")
            check(st == "wait", "a new signal text on the condition card re-locks the dependent: %s" % (why,))
            check(bool(doc(srv, "asks", "aa2")["pastes"][0].get("sent_at")),
                  "…and the sent texts stay untouched")
            page_sent(srv, "aa1", 1)
            signal(srv, "sv2.md", "STATUS: DONE\nREVIEW: APPROVED\n", time.time() + 1)
            srv.check_outbox()
            check(after_st(srv, "aa2")[0] == "ok", "the new round's own signal re-opens it")

        with scenario("the :approved verdict — the signal's status counts"):
            for status, want in (("DONE", "ok"), ("READY-FOR-CHECK", "ok"), ("STOPPED", "fail"),
                                 ("NEEDS DECISION", "fail"), ("FAILED", "fail")):
                reset(srv)
                cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C" when=now\n'
                         'paste aa1 ag1 "T" signal=ast <<<\nx\n>>>\n'
                         'ask aa2 "D" after=aa1:approved\nask aa3 "DS" after=aa1:signal\nend\n')
                page_sent(srv, "aa1", 0)
                signal(srv, "ast.md", "STATUS: %s\nREVIEW: APPROVED\n" % status, time.time())
                srv.check_outbox()
                st, why = after_st(srv, "aa2")
                check(st == want and (want == "ok" or status in (why[0] or "")),
                      ":approved on STATUS %s + APPROVED → %s (%s)" % (status, st, why))
                check(after_st(srv, "aa3")[0] == "ok", "…while :signal opens on any status")
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C" when=now\n'
                     'paste aa1 ag1 "T" signal=anv <<<\nx\n>>>\nask aa2 "D" after=aa1:approved\nend\n')
            page_sent(srv, "aa1", 0)
            signal(srv, "anv.md", "REVIEW: APPROVED\n", time.time())      # no STATUS line at all
            srv.check_outbox()
            check(after_st(srv, "aa2")[0] == "ok", ":approved without a STATUS line judges by the verdict")

        with scenario("status and review read the same head of a signal"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C" when=now\n'
                     'paste aa1 ag1 "T" signal=sh <<<\nx\n>>>\nask aa2 "D" after=aa1:approved\nend\n')
            page_sent(srv, "aa1", 0)
            head_review = "REVIEW: APPROVED - round 7\n"
            filler = "x" * (4096 - len(head_review) + 32) + "\n"
            p = signal(srv, "sh.md", head_review + filler + "STATUS: FAILED\n", time.time())
            srv.check_outbox()
            mt = os.path.getmtime(p)
            check(srv.signal_status(p.name, mt) == "FAILED", "STATUS after the first 4 KB still counts inside the shared head")
            check(srv.signal_review(p.name, mt) == "APPROVED", "…while the verdict high in the file is still read")
            st, why = after_st(srv, "aa2")
            check(st == "fail" and "FAILED" in (why[0] if why else ""),
                  ":approved stays closed when STATUS: FAILED is beyond 4 KB but inside the shared head: %s %s" % (st, why))

        with scenario("a condition card absent from the board and the archive — a failed condition"):
            reset(srv)
            cmd(srv, 'ask aa1 "Cond" when=now\nask aa2 "Dep" after=aa1\nask aa3 "DepT" after=aa1:signal\nend\n')
            cmd(srv, "del asks/aa1\nend\n")
            st, why = after_st(srv, "aa2")
            check(st == "fail" and "not on the board" in (why[0] or ""),
                  "a bare condition on a deleted card fails too: %s" % ((st, why),))
            check(after_st(srv, "aa3")[0] == "fail", "…same for a typed one")
            srv.write_digest()
            check("condition not met" in digest(srv), "…and the digest marks it")

        with scenario("a malformed paste does not stop the outbox round"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "T" when=now\npaste aa1 ag1 "T" signal=mp <<<\nx\n>>>\n'
                     'ask aa2 "Dep" after=aa1:signal\nend\n')
            a1 = doc(srv, "asks", "aa1")
            srv.apply_ops([{"op": "update", "path": "asks/aa1", "ifVersion": a1["_v"],
                            "data": {"pastes": ["junk", dict(a1["pastes"][0])]}}], "test")
            page_sent(srv, "aa1", 1)
            check(doc(srv, "agents", "ag1").get("state") == "busy",
                  "a page click on the valid paste survives a non-dict neighbour")
            signal(srv, "mp.md", "STATUS: DONE\n", time.time())
            srv.check_outbox()
            check(doc(srv, "asks", "aa1")["pastes"][1].get("sig_file") == "mp.md",
                  "the signal lands on the text despite a non-dict paste in the card")
            check(after_st(srv, "aa2")[0] == "ok", "…and the dependent opens on it")
            srv.write_digest()
            check("ERROR" not in digest(srv) and "malformed entry" in digest(srv),
                  "the digest stays valid and marks a non-dict paste without throwing")
            cmd(srv, 'paste aa1 ag1 "After junk" <<<\ny\n>>>\nend\n')
            pasted = doc(srv, "asks", "aa1")["pastes"]
            check(pasted[0] == "junk" and pasted[-1].get("label") == "After junk",
                  "a compact paste still applies and preserves the malformed entry in place: %r" % (pasted,))

        with scenario("the failure text names the missing verdict"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Cond" when=now\n'
                     'paste aa1 ag1 "T" signal=nv <<<\nx\n>>>\nask aa2 "Dep" after=aa1:approved\nend\n')
            page_sent(srv, "aa1", 0)
            signal(srv, "nv.md", "STATUS: DONE\n", time.time())
            srv.check_outbox()
            st, why = after_st(srv, "aa2")
            check(st == "fail" and "no verdict in REVIEW (status DONE)" in (why[0] or ""),
                  "the reason reads 'no verdict in REVIEW (status DONE)': %s" % ((st, why),))
            a1 = doc(srv, "asks", "aa1")
            srv.apply_ops([{"op": "update", "path": "asks/aa1", "ifVersion": a1["_v"],
                            "data": {"pastes": [dict(a1["pastes"][0], sig_status="STOPPED", sig_review="REJECTED")]}}], "test")
            st, why = after_st(srv, "aa2")
            check("→ STOPPED" in (why[0] or ""), "…and a bad status wins over the verdict in the reason: %s" % (why,))

        with scenario("a text without added_at does not count as stale"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa3 "T" when=now\npaste aa3 ag1 "P" <<<\nx\n>>>\nend\n')
            a3 = doc(srv, "asks", "aa3")
            p = dict(a3["pastes"][0])
            p.pop("added_at", None)
            srv.apply_ops([{"op": "update", "path": "asks/aa3", "ifVersion": a3["_v"],
                            "data": {"pastes": [p], "created_at": srv.iso_from_ts(time.time() - 3 * 86400)}}], "test")
            srv.write_digest()
            check(not re.search(r"not sent \d+ d\.", digest(srv)),
                  "no added_at — no 'not sent N d.' however old created_at is")

        with scenario("STATUS: a line there but not recognized is '?' — :approved stays closed"):
            reset(srv)
            for i, (body, want) in enumerate((
                    ("STATUS: DONE | STOPPED | NEEDS DECISION\n", "?"),
                    ("STATUS: `STOPPED`\n", "STOPPED"),
                    ("СТАТУС: [NEEDS DECISION]\n", "NEEDS DECISION"),
                    ("STATUS: (DONE)\n", "DONE"),
                    ("- **STATUS:** **FAILED**\n", "FAILED"),
                    ("STATUS: _ready-for-check_\n", "READY-FOR-CHECK"),
                    ("STATUS: DONE.\n", "DONE"),
                    ("STATUS: OK\n", "?"),
                    ("STATUS: DONE | STOPPED\nSTATUS: STOPPED\n", "STOPPED"),
                    ("• STATUS: FAILED\n", "FAILED"),
                    ("STATUS — STOPPED\n", "STOPPED"),
                    ("| STATUS | FAILED |\n", "?"),
                    ("STATUS - DONE\n", "DONE"),
                    ("STATUS | DONE\n", "DONE"),
                    ("- Status-bar fixed\nSTATUS: DONE\n", "?"),
                    ("STATUS: DONE\n- Status-bar fixed\n", "?"),
                    ("STATUS-bar\nSTATUS: DONE\n", "?"),
                    ("STATUS-bar\n", "?"),
                    ("STATUS-DONE\nSTATUS: STOPPED\n", "STOPPED"),
                    ("STATUS-DONE\n", "DONE"),
                    ("STATUS- unknown\n", "?"),
                    ("STATUS - not-a-status\n", "?"),
                    ("STATUS - not-a-status\nSTATUS: STOPPED\n", "STOPPED"),
                    ("- Status-done badge removed\nSTATUS: FAILED\n", "FAILED"),
                    ("STATUS—FAILED\n", "FAILED"),
                    ("STATUS–STOPPED\n", "STOPPED"),
                    ("STATUS—later\n", "?"),
                    ("STATUS-FAILED\n", "FAILED"),
                    ("STATUS-READY-FOR-CHECK\n", "READY-FOR-CHECK"),
                    ("STATUS-NEEDS DECISION\n", "NEEDS DECISION"),
                    ("STATUS-DONES\n", "?"),
                    ("STATUS-FAILEDS\nSTATUS: DONE\n", "?"),
                    ("STATUS|DONE\n", "DONE"),
                    ("STATUS |DONE\n", "DONE"),
                    ("STATUS -DONE\n", "DONE"),
                    ("**STATUS** — FAILED\n", "FAILED"),
                    ("__STATUS__ | FAILED\n", "FAILED"),
                    ("| **STATUS** | FAILED |\n", "?"),
                    ("STATUS: DONE\nSTATUS: FAILED\n", "FAILED"),
                    ("STATUS: NEEDS DECISION\nSTATUS: DONE\n", "NEEDS DECISION"),
                    ("STATUS: READY-FOR-CHECK\nSTATUS: DONE\n", "READY-FOR-CHECK"),
                    ("STATUS - `DONE`\n", "DONE"),
                    ("STATUS - [DONE]\n", "DONE"),
                    ("STATUS - (DONE)\n", "DONE"),
                    ("STATUS - «DONE»\n", "?"),
                    ('STATUS - "DONE"\n', "?"),
                    ("STATUS | \n", "?"),
                    ("STATUS| \n", "?"),
                    ("REVIEW: APPROVED\n", ""))):
                p = signal(srv, "st%d.md" % i, body, time.time() + i)
                check(srv.signal_status(p.name, os.path.getmtime(p)) == want,
                      "signal_status(%r) = %r" % (body.strip().replace("\n", " / "), want))
            for sline, why_has in (("STATUS: DONE | STOPPED", "status not recognized"), ("STATUS: `STOPPED`", "STOPPED"),
                                   ("STATUS—FAILED", "FAILED"), ("STATUS-FAILED", "FAILED"), ("STATUS| ", "status not recognized"),
                                   ("- Status-done badge removed\nSTATUS: FAILED", "FAILED"),
                                   ("STATUS: DONE\n- Status-bar fixed", "status not recognized"),
                                   ("STATUS: DONE\nSTATUS: STOPPED", "STOPPED")):
                reset(srv)
                cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C" when=now\npaste aa1 ag1 "T" signal=su <<<\nx\n>>>\n'
                         'ask aa2 "D" after=aa1:approved\nend\n')
                page_sent(srv, "aa1", 0)
                signal(srv, "su.md", "%s\nREVIEW: APPROVED\n" % sline, time.time())
                srv.check_outbox()
                st, why = after_st(srv, "aa2")
                check(st == "fail" and why_has in (why[0] if why else ""),
                      ":approved on %r with REVIEW: APPROVED → fail (%s)" % (sline, why))

        with scenario("REVIEW: the field ends at the next field; the weakest verdict; a round list by its last line"):
            for i, (body, want) in enumerate((
                    ("REVIEW:\n- **AFTER [APPROVED]:** no commits\n", ""),
                    ("REVIEW:\nAfter [APPROVED]: no commits\n", ""),
                    ("REVIEW:\n> ПОСЛЕ [APPROVED]: коммитов нет\n", ""),
                    ("REVIEW:\n**after [approved]**: no commits\n", ""),
                    ("REVIEW:\n- р.1 — APPROVED\n- р.2 — ERROR\n", ""),
                    ("REVIEW:\n- r1: APPROVED\n- r2: ERROR\n", ""),
                    ("REVIEW:\n- round 1 — REJECTED\n- round 2: APPROVED\n", "APPROVED"),
                    ("REVIEW:\n- раунд 2 — APPROVED\nAFTER [APPROVED]: no commits\n", "APPROVED"),
                    ("REVIEW:\n- ожидается APPROVED\n", ""),
                    ("REVIEW:\n- без ревью (APPROVED не требуется)\n", ""),
                    ("REVIEW:\n- р.2 — не APPROVED\n", ""),
                    ("REVIEW:\n- р.2 — APPROVED | REJECTED\n", ""),
                    ("REVIEW:\n- р.1 — APPROVED\n- р.2 — APPROVED-PARTIAL\n", "APPROVED-PARTIAL"),
                    ("REVIEW: APPROVED — round 2 of 3; second review — APPROVED-PARTIAL\n", "APPROVED-PARTIAL"),
                    ("REVIEW: APPROVED — round 2 of 3\n- second review — APPROVED-PARTIAL\n", "APPROVED-PARTIAL"),
                    ("REVIEW: APPROVED\nsecond review: REJECTED\n", "REJECTED"),
                    ("REVIEW: APPROVED — round 1\nAFTER [APPROVED]: no commits\nFOR THE COORDINATOR: round 0 was REJECTED\n", "APPROVED"),
                    ("REVIEW: (APPROVED) — round 1\n", "APPROVED"),
                    ("REVIEW: APPROVED\nSecond round REJECTED: race in inbox\n", "REJECTED"),
                    ("REVIEW: APPROVED\nGemini REJECTED: race\n", "REJECTED"),
                    ("REVIEW: APPROVED\nsee https://x/y — gemini REJECTED it\n", "REJECTED"),
                    ("REVIEW: APPROVED\n  - Gemini (REJECTED earlier): fixed\n", "REJECTED"),
                    ("REVIEW:\n- р.1 — REJECTED\n- р.2 — APPROVED\nGemini REJECTED: race\n", "REJECTED"),
                    ("REVIEW:\n- r1: REJECTED\n- r2: APPROVED\n\nREVIEW: REJECTED (gemini)\n", "REJECTED"),
                    ("REVIEW:\n- r1: REJECTED\n- r2: APPROVED\nNext: merge after the partial rollout\n", "APPROVED"),
                    ("REVIEW: APPROVED PARTIAL — two parts of three\n", "APPROVED-PARTIAL"))):
                p = signal(srv, "rf%d.md" % i, "STATUS: DONE\n" + body, time.time() + i)
                check(srv.signal_review(p.name, os.path.getmtime(p)) == want,
                      "signal_review(%r) = %r" % (body.strip().replace("\n", " / "), want))
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C" when=now\npaste aa1 ag1 "T" signal=rl <<<\nx\n>>>\n'
                     'ask aa2 "D" after=aa1:approved\nend\n')
            page_sent(srv, "aa1", 0)
            signal(srv, "rl.md", "STATUS: DONE\nREVIEW:\n- р.1 — APPROVED\n- р.2 — ERROR\n", time.time())
            srv.check_outbox()
            check(after_st(srv, "aa2")[0] == "fail", "a round list ending in ERROR keeps :approved closed")

        with scenario("the inbox strictly in name order — a file not ready holds the later ones"):
            reset(srv)
            for f in list(srv.INBOX.glob("*.*")):
                f.unlink()
            f1 = inbox_file(srv, "20261121-1000-t-01.txt", 'ask aa1 "First"\n', 5)          # half-written: no "end" yet
            inbox_file(srv, "20261121-1000-t-02.txt", 'paste aa1 - "Note" <<<\nx\n>>>\nend\n', 5)
            srv.process_inbox()
            check(doc(srv, "asks", "aa1") is None and (srv.INBOX / "20261121-1000-t-02.txt").exists()
                  and not (srv.DONE / "20261121-1000-t-02.result.json").exists(),
                  "a half-written earlier file holds the later one (it is not applied and not closed)")
            f1.write_text('ask aa1 "First"\nend\n', encoding="utf-8")
            os.utime(f1, (time.time() - 5, time.time() - 5))
            srv.process_inbox()
            a1 = doc(srv, "asks", "aa1") or {}
            check(len(a1.get("pastes") or []) == 1, "once the earlier file is whole, both apply in name order: %s" % a1)
            inbox_file(srv, "20261121-1001-t-03.txt", 'ask aa3 "Third"\nend\n', 0)          # younger than a second
            inbox_file(srv, "20261121-1001-t-04.txt", 'ask aa4 "Fourth"\nend\n', 5)
            srv.process_inbox()
            check(doc(srv, "asks", "aa4") is None, "a file younger than a second holds the later one")
            inbox_file(srv, "20261121-1001-t-03.txt", 'ask aa3 "Third"\nend\n', 5)
            srv.process_inbox()
            check(doc(srv, "asks", "aa3") and doc(srv, "asks", "aa4"), "…and both go once it is a second old")
            inbox_file(srv, "20261121-1002-t-05.json", '{"ops": [{"op": "merge", "path": "asks/aa5"', 5)   # half-written JSON
            inbox_file(srv, "20261121-1002-t-06.txt", 'ask aa6 "Sixth"\nend\n', 5)
            srv.process_inbox()
            check(doc(srv, "asks", "aa6") is None, "a JSON file not parsed yet (younger than 30 s) holds the later one")
            inbox_file(srv, "20261121-1002-t-05.json", '{"ops": [{"op": "merge", "path": "asks/aa5"', 40)
            srv.process_inbox()
            r5 = srv.DONE / "20261121-1002-t-05.result.json"
            check(r5.exists() and not json.loads(r5.read_text(encoding="utf-8"))["ok"] and doc(srv, "asks", "aa6"),
                  "closed with an error at 30 s, it holds nothing — the later file applies in the same pass")
            inbox_file(srv, "20261121-1003-t-07.txt", "bogus line\nend\n", 5)
            inbox_file(srv, "20261121-1003-t-08.txt", 'ask aa8 "Eighth"\nend\n', 5)
            srv.process_inbox()
            check(doc(srv, "asks", "aa8") is not None, "a file refused at once (a bad command) holds nothing either")
            inbox_file(srv, "20261121-1004-t-09.txt", 'ask aa9 "Ninth"\nend\n', -600)       # another machine's clock ahead
            inbox_file(srv, "20261121-1004-t-10.txt", 'ask ab1 "Tenth"\nend\n', 5)
            srv.process_inbox()
            check(doc(srv, "asks", "aa9") is None and doc(srv, "asks", "ab1") is None,
                  "a file time ahead is not ready at the first sight and holds the later one")
            time.sleep(1.1)
            srv.process_inbox()
            check(doc(srv, "asks", "aa9") is not None and doc(srv, "asks", "ab1") is not None,
                  "…but only for a second after the server first sees it — a file time ahead does not hold the queue: %s / %s"
                  % (doc(srv, "asks", "aa9") is not None, doc(srv, "asks", "ab1") is not None))
            fs = getattr(srv, "_first_seen", None)
            check(isinstance(fs, dict) and "20261121-1004-t-09.txt" not in fs and "20261121-1004-t-10.txt" not in fs,
                  "…the first-sight entries of the files that left are dropped at the pass end")
            # a file that stays half-written holds the files after it — the wait over 30 s goes to server.log
            f11 = inbox_file(srv, "20261121-1005-t-11.txt", 'ask ac9 "Eleventh"\n', 5)          # half-written: no "end" yet
            inbox_file(srv, "20261121-1005-t-12.txt", 'ask ad1 "Twelfth"\nend\n', 5)
            srv.process_inbox()
            hold = getattr(srv, "_inbox_hold", None)
            if isinstance(hold, dict):
                hold["since"] -= 31
            srv.process_inbox()
            log_text = srv.LOG_FILE.read_text(encoding="utf-8") if srv.LOG_FILE.exists() else ""
            check(doc(srv, "asks", "ad1") is None and "20261121-1005-t-11.txt is not ready for over" in log_text,
                  "a wait over 30 s on a file still being written goes to server.log, and the later file still waits")
            f11.write_text('ask ac9 "Eleventh"\nend\n', encoding="utf-8")
            os.utime(f11, (time.time() - 5, time.time() - 5))
            srv.process_inbox()
            check(doc(srv, "asks", "ac9") is not None and doc(srv, "asks", "ad1") is not None,
                  "…once the file is whole, both apply in name order")
            # a future file rewritten during the wait starts its sight over — the version's (mtime, size) changed
            f13 = inbox_file(srv, "20261121-1006-t-13.txt", 'ask ad3 "Thirteenth"\nend\n', -600)
            srv.process_inbox()          # the first sight of this version
            time.sleep(1.1)              # the sight would be old enough now — were the file not rewritten
            f13.write_text('ask ad3 "Thirteenth — v2"\nend\n', encoding="utf-8")
            os.utime(f13, (time.time() + 700, time.time() + 700))
            srv.process_inbox()
            check(doc(srv, "asks", "ad3") is None, "a rewritten future file waits a second from its new sight")
            time.sleep(1.1)
            srv.process_inbox()
            check(doc(srv, "asks", "ad3") is not None, "…and applies once the new version is a second old")
            # the first sight covers only a file time in the future: a file rewritten since still gets its quiet second
            f14 = inbox_file(srv, "20261121-1007-t-14.txt", 'ask ad4 "Fourteenth"\nend\n', 0)
            srv.process_inbox()          # too young — waits
            time.sleep(1.1)
            f14.write_text('ask ad4 "Fourteenth — rewritten"\nend\n', encoding="utf-8")
            os.utime(f14, None)          # just rewritten — the server saw it over a second ago, but the mtime is fresh
            srv.process_inbox()
            check(doc(srv, "asks", "ad4") is None, "a file rewritten after the server first saw it waits its quiet second")
            time.sleep(1.1)
            srv.process_inbox()
            check(doc(srv, "asks", "ad4") is not None, "…and is applied once it is really quiet")
            # a future file rewritten with an ordinary time falls back to the file time — the first sight no longer counts
            f15 = inbox_file(srv, "20261121-1008-t-15.txt", 'ask ad5 "Fifteenth"\nend\n', -600)
            srv.process_inbox()          # the first sight of the future version
            time.sleep(1.1)
            f15.write_text('ask ad5 "Fifteenth — rewritten"\nend\n', encoding="utf-8")
            os.utime(f15, None)          # rewritten with the machine's own time — not in the future any more
            srv.process_inbox()
            check(doc(srv, "asks", "ad5") is None, "a future file rewritten with an ordinary time waits its quiet second again")
            time.sleep(1.1)
            srv.process_inbox()
            check(doc(srv, "asks", "ad5") is not None, "…and applies once the file is really quiet")
            for f in list(srv.INBOX.glob("*.*")):
                f.unlink()
            srv.process_inbox()

        with scenario("one signal file counts once per session — both paths, one registry"):
            reset(srv)
            check(srv.SIG_SEEN_KEEP == 50, "the registry keeps the last 50 keys (SIG_SEEN_KEEP = %s)" % srv.SIG_SEEN_KEEP)
            # two sent texts of one session with one signal=, both with dependents — one file, one tick
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C1" when=now\npaste aa1 ag1 "T1" signal=one <<<\nx\n>>>\n'
                     'ask aa2 "C2" when=now\npaste aa2 ag1 "T2" signal=one <<<\ny\n>>>\n'
                     'ask ab1 "D1" after=aa1:signal\nask ab2 "D2" after=aa2:signal\nend\n')
            t0 = time.time()
            page_sent(srv, "aa1", 0, srv.iso_from_ts(t0 - 30))
            page_unlock(srv, "aa2")
            page_sent(srv, "aa2", 0, srv.iso_from_ts(t0 - 20))
            signal(srv, "one.md", "STATUS: DONE\n", t0 - 10)
            srv.check_outbox()
            p1, p2 = doc(srv, "asks", "aa1")["pastes"][0], doc(srv, "asks", "aa2")["pastes"][0]
            check(p2.get("sig_file") == "one.md" and not p1.get("sig_file"),
                  "in one tick the file goes to one text — the one the session is busy on: %s / %s" % (p1.get("sig_file"), p2.get("sig_file")))
            check(after_st(srv, "ab2")[0] == "ok" and after_st(srv, "ab1")[0] == "wait", "…so only its dependent opens")
            seen = (doc(srv, "agents", "ag1") or {}).get("sig_seen") or []
            check(sum(1 for e in seen if e.get("k", "").startswith("one.md|")) == 1, "…the registry holds it once, for both paths")
            check((doc(srv, "agents", "ag1") or {}).get("state") == "review", "…and the session's own signal counts it too")
            srv.check_outbox()
            check(not doc(srv, "asks", "aa1")["pastes"][0].get("sig_file"), "…T1 does not get it in a later tick")
            # an older text still waiting does not take the busy text's file by prefix (…-12a and …-12a-r2)
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C1" when=now\npaste aa1 ag1 "T1" signal=x-12a <<<\nx\n>>>\n'
                     'ask ab1 "D1" after=aa1:signal\nend\n')
            page_sent(srv, "aa1", 0, srv.iso_from_ts(t0 - 30))
            cmd(srv, 'idle ag1\nask aa2 "C2" when=now\npaste aa2 ag1 "T2" signal=x-12a-r2 <<<\ny\n>>>\nask ab2 "D2" after=aa2:signal\nend\n')
            page_sent(srv, "aa2", 0)
            signal(srv, "x-12a-r2.md", "STATUS: DONE\n", time.time() + 1)
            srv.check_outbox()
            check(doc(srv, "asks", "aa2")["pastes"][0].get("sig_file") == "x-12a-r2.md" and not doc(srv, "asks", "aa1")["pastes"][0].get("sig_file")
                  and (doc(srv, "agents", "ag1") or {}).get("state") == "review",
                  "the busy text's own file is not taken by an older text's prefix; the session goes to review")
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C1" when=now\npaste aa1 ag1 "T1" signal=e-1-r2 <<<\nx\n>>>\n'
                     'ask ab1 "D1" after=aa1:signal\nask aa2 "C2" when=now\npaste aa2 ag1 "T2" signal=e-1 <<<\ny\n>>>\n'
                     'ask ab2 "D2" after=aa2:signal\nend\n')
            page_sent(srv, "aa1", 0, srv.iso_from_ts(t0 - 30))
            page_unlock(srv, "aa2")
            page_sent(srv, "aa2", 0, srv.iso_from_ts(t0 - 20))
            cmd(srv, 'idle ag1\nend\n')
            signal(srv, "e-1-r2.md", "STATUS: DONE\n", t0 - 10)
            srv.check_outbox()
            check(doc(srv, "asks", "aa1")["pastes"][0].get("sig_file") == "e-1-r2.md" and not doc(srv, "asks", "aa2")["pastes"][0].get("sig_file"),
                  "a file named exactly by one text's signal is not taken by another text's prefix")
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C1" when=now\npaste aa1 ag1 "T1" signal=x-12a <<<\nx\n>>>\n'
                     'ask ab1 "D1" after=aa1:signal\nask aa2 "C2" when=now\npaste aa2 ag1 "T2" signal=x-12 <<<\ny\n>>>\n'
                     'ask ab2 "D2" after=aa2:signal\nend\n')
            page_sent(srv, "aa1", 0, srv.iso_from_ts(t0 - 30))
            page_unlock(srv, "aa2")
            page_sent(srv, "aa2", 0, srv.iso_from_ts(t0 - 20))           # the busy text: its signal is a prefix of T1's
            signal(srv, "x-12a.md", "STATUS: DONE\n", t0 - 10)
            srv.check_outbox()
            check(doc(srv, "asks", "aa1")["pastes"][0].get("sig_file") == "x-12a.md" and not doc(srv, "asks", "aa2")["pastes"][0].get("sig_file")
                  and (doc(srv, "agents", "ag1") or {}).get("state") == "busy",
                  "an older text keeps its exactly named file even when the busy text's signal is its prefix")
            signal(srv, "x-12.md", "STATUS: DONE\n", time.time() + 1)
            srv.check_outbox()
            check(doc(srv, "asks", "aa2")["pastes"][0].get("sig_file") == "x-12.md" and (doc(srv, "agents", "ag1") or {}).get("state") == "review",
                  "…and the busy text's own file finishes it")
            cmd(srv, 'idle ag1\nask aa3 "C3" when=now\npaste aa3 ag1 "T3" signal=k-12a <<<\nx\n>>>\nask ab3 "D3" after=aa3:signal\n'
                     'ask aa4 "C4" when=now\npaste aa4 ag1 "T4" signal=k-12 <<<\ny\n>>>\nask ab4 "D4" after=aa4:signal\nend\n')
            page_sent(srv, "aa3", 0, srv.iso_from_ts(t0 - 30))
            page_unlock(srv, "aa4")
            page_sent(srv, "aa4", 0, srv.iso_from_ts(t0 - 20))
            cmd(srv, 'idle ag1\nend\n')
            signal(srv, "k-12a-r3.md", "STATUS: DONE\n", t0 - 10)
            srv.check_outbox()
            check(doc(srv, "asks", "aa3")["pastes"][0].get("sig_file") == "k-12a-r3.md" and not doc(srv, "asks", "aa4")["pastes"][0].get("sig_file"),
                  "the newest text does not take a file another text names more closely (the longer beginning)")
            # the busy command after "Sent": the card text and the session both count the file
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C1" when=now\npaste aa1 ag1 "T1" signal=y-1 <<<\nx\n>>>\n'
                     'ask ab1 "D1" after=aa1:approved\nend\n')
            page_sent(srv, "aa1", 0, srv.iso_from_ts(t0 - 30))
            cmd(srv, 'busy ag1 "same work" signal=y-1\nend\n')
            signal(srv, "y-1.md", "STATUS: DONE\nREVIEW: APPROVED\n", time.time() + 1)
            srv.check_outbox()
            check(doc(srv, "asks", "aa1")["pastes"][0].get("sig_file") == "y-1.md" and (doc(srv, "agents", "ag1") or {}).get("state") == "review",
                  "busy after Sent: the text gets the file and the session goes to review")
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C1" when=now\npaste aa1 ag1 "T1" signal=y-2 <<<\nx\n>>>\nend\n')
            page_sent(srv, "aa1", 0, srv.iso_from_ts(t0 - 30))
            cmd(srv, 'busy ag1 "same work" signal=y-2\nend\n')
            signal(srv, "y-2.md", "STATUS: DONE\n", time.time() + 1)
            srv.check_outbox()
            cmd(srv, 'ask ab1 "D1" after=aa1:signal\nend\n')
            srv.check_outbox()
            check((doc(srv, "agents", "ag1") or {}).get("state") == "review" and doc(srv, "asks", "aa1")["pastes"][0].get("sig_file") == "y-2.md",
                  "…and the other way round: counted by the session first, it still lands on the text")
            # the session leaves busy before the tick; the next text with the same signal= is sent after
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "C1" when=now\npaste aa1 ag1 "T1" signal=two <<<\nx\n>>>\n'
                     'ask ab1 "D1" after=aa1:signal\nend\n')
            page_sent(srv, "aa1", 0, srv.iso_from_ts(t0 - 30))
            signal(srv, "two.md", "STATUS: DONE\n", t0 - 10)
            cmd(srv, 'idle ag1\nend\n')
            srv.check_outbox()
            check(doc(srv, "asks", "aa1")["pastes"][0].get("sig_file") == "two.md", "T1 gets its file after the session left busy")
            cmd(srv, 'ask aa2 "C2" when=now\npaste aa2 ag1 "T2" signal=two <<<\ny\n>>>\nask ab2 "D2" after=aa2:signal\nend\n')
            a2 = doc(srv, "asks", "aa2")
            srv.apply_ops([{"op": "update", "path": "asks/aa2", "ifVersion": a2["_v"],
                            "data": {"pastes": [dict(a2["pastes"][0], added_at=srv.iso_from_ts(t0 - 60))]}}], "test")
            page_sent(srv, "aa2", 0)
            srv.check_outbox()
            check(not doc(srv, "asks", "aa2")["pastes"][0].get("sig_file") and after_st(srv, "ab2")[0] == "wait"
                  and (doc(srv, "agents", "ag1") or {}).get("state") == "busy",
                  "T2 does not get T1's file, and the session busy on T2 is not finished by it")
            # an old state: the file only in T1's sig_file, no registry entry
            ag = doc(srv, "agents", "ag1")
            srv.apply_ops([{"op": "update", "path": "agents/ag1", "ifVersion": ag["_v"], "data": {"sig_seen": []}}], "test")
            srv.check_outbox()
            check(not doc(srv, "asks", "aa2")["pastes"][0].get("sig_file") and (doc(srv, "agents", "ag1") or {}).get("state") == "busy",
                  "a file in another text's sig_file does not count without the registry either")
            signal(srv, "two-r2.md", "STATUS: DONE\n", time.time() + 1)
            srv.check_outbox()
            check(doc(srv, "asks", "aa2")["pastes"][0].get("sig_file") == "two-r2.md"
                  and (doc(srv, "agents", "ag1") or {}).get("state") == "review",
                  "T2's own file counts on both paths in one tick")
            ag = doc(srv, "agents", "ag1")
            check(sum(1 for e in ag.get("sig_seen") or [] if e.get("k", "").startswith("two-r2.md|")) == 1,
                  "…and lands in the registry once")
            ents = [{"k": "f%d|1.000" % i, "at": srv.utc_now(), "t": "x"} for i in range(60)]
            check(len(srv._remember({"sig_seen": ents}, [{"k": "new|1.000", "at": "", "t": "y"}])) == 50,
                  "the registry is cut to its last 50")

        with scenario("an archived condition card is judged by what it left with"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask ar1 "Cond" when=now\npaste ar1 ag1 "T" signal=arc <<<\nx\n>>>\n'
                     'ask ar2 "Cond2" when=now\npaste ar2 ag1 "T" signal=arn <<<\ny\n>>>\nend\n')
            page_sent(srv, "ar1", 0)
            signal(srv, "arc.md", "STATUS: DONE\nREVIEW: APPROVED\n", time.time())
            cmd(srv, 'ask aa1 "Dep" after=ar1:approved\nask aa2 "DepS" after=ar2:signal\nask aa3 "DepC" after=ar1:checked\n'
                     'ask aa4 "DepB" after=ar1\nend\n')
            srv.check_outbox()
            cmd(srv, 'checked ar1\ndone ar1 ar2\nend\n')
            for rid in ("ar1", "ar2"):
                srv.archive("asks", rid, doc(srv, "asks", rid))
                del srv.state["docs"]["asks"][rid]
            check(after_st(srv, "aa1")[0] == "ok", "an archived APPROVED card still opens :approved")
            check(after_st(srv, "aa3")[0] == "ok" and after_st(srv, "aa4")[0] == "ok", "…its checked_at opens :checked, done — bare")
            st, why = after_st(srv, "aa2")
            check(st == "fail" and "in the archive" in why[0], "a signal it never got will not come — fail: %s" % why)
            refs = srv.archived_refs(srv.state["docs"])
            check(set(refs) == {"ar1", "ar2"} and refs["ar1"]["done"] and refs["ar1"]["pastes"][0]["sig_review"] == "APPROVED",
                  "/api/state hands the page the archived cards open after= point to: %s" % sorted(refs))
            cmd(srv, 'done aa1 aa2 aa3 aa4\nend\n')
            check(srv.archived_refs(srv.state["docs"]) == {}, "…and nothing once no open card points to them")

        with scenario("the digest lists every open card; archive clears done_at"):
            reset(srv)
            cmd(srv, "".join('ask c%02d "Card %d"\n' % (i, i) for i in range(20)) + "end\n")
            d = digest(srv)
            check(all("- c%02d " % i in d for i in range(20)) and "… +" not in d, "all 20 open cards are in the digest")
            cmd(srv, 'agent ag1 "Kept" group=code\nagent ag2 "Idle" group=code\nagent ag3 "Once" group=code\n'
                     'review ag1\nreview ag2\nend\n')
            cmd(srv, 'archive ag1\nidle ag2 archive\nend\n')
            check("done_at" not in doc(srv, "agents", "ag1") and "done_at" not in doc(srv, "agents", "ag2"),
                  "archive and idle … archive clear done_at")
            srv.apply_ops([{"op": "update", "path": "agents/ag3",
                            "data": {"state": "idle", "archived": True, "archived_at": srv.utc_now(), "done_at": srv.utc_now(),
                                     "signal_file": "once.md"}}], "test")
            d = digest(srv)
            fin = d.split("Finished and archived (24 h):", 1)[-1].split("\n## ", 1)[0] if "Finished and archived" in d else ""
            check("ag3" in fin and "ag1" not in fin and "ag2" not in fin, "only the one-shot is among the finished: %r" % fin.strip())

        with scenario("after= checks on every write path; slack only for a card text; the queue sorted once"):
            reset(srv)
            cmd(srv, 'ask aa1 "A"\nask aa2 "B"\nend\n')
            for src in ("inbox x.json", "page"):
                expect_err(lambda: srv.apply_ops([{"op": "merge", "path": "asks/aa2", "data": {"after": ["zz9"]}}], src),
                           "no such card", "%s: after=<missing card> is refused" % src)
            expect_err(lambda: srv.apply_ops([{"op": "merge", "path": "asks/aa2", "data": {"after": ["aa2"]}}], "inbox x.json"),
                       "itself", "a JSON write: after=<itself> is refused")
            expect_err(lambda: srv.apply_ops([{"op": "merge", "path": "asks/aa2", "data": {"after": ["aa1:bogus"]}}], "inbox x.json"),
                       "unknown condition", "a JSON write: an unknown kind is refused")
            srv.apply_ops([{"op": "merge", "path": "asks/aa1", "data": {"after": ["aa2"]}}], "inbox x.json")
            expect_err(lambda: srv.apply_ops([{"op": "merge", "path": "asks/aa2", "data": {"after": "aa1"}}], "inbox x.json"),
                       "loop", "a JSON write closing a loop is refused")
            cmd(srv, 'del asks/aa2\nend\n')
            a1 = doc(srv, "asks", "aa1")
            srv.apply_ops([{"op": "update", "path": "asks/aa1", "ifVersion": a1["_v"], "data": {"unlocked_at": srv.utc_now()}}], "page")
            check(doc(srv, "asks", "aa1").get("unlocked_at"), "an after= left as it was never blocks a click (its card is gone)")
            # the existence check is for the conditions being added only — an old one may name a card that left
            cmd(srv, 'ask ac1 "Cond"\nask ac2 "Dep" after=ac1\nend\n')
            srv.archive("asks", "ac1", doc(srv, "asks", "ac1"))
            del srv.state["docs"]["asks"]["ac1"]
            cmd(srv, 'ask ac2 "Dep" after=ac1,aa1\nend\n')   # aa1 is on the board; ac1 is already a condition of ac2's
            check((doc(srv, "asks", "ac2") or {}).get("after") == ["ac1", "aa1"],
                  "an old condition on a card that left does not block adding a new one: %s" % (doc(srv, "asks", "ac2") or {}).get("after"))
            cmd(srv, 'ask ac2 "Dep" after=ac1:checked\nend\n')
            check((doc(srv, "asks", "ac2") or {}).get("after") == ["ac1:checked"],
                  "a kind change on a card id the after= already names is allowed (the card may be archived): %s"
                  % (doc(srv, "asks", "ac2") or {}).get("after"))
            expect_err(lambda: cmd(srv, 'ask ac3 "New" after=ac1\nend\n'),
                       "no such card", "…but a card that left for the archive cannot be named anew")
            cmd(srv, 'ask ac6 "Gone"\nask ac4 "Dep4" after=ac6\nend\n')
            del srv.state["docs"]["asks"]["ac6"]     # deleted outright — neither on the board nor in the archive
            expect_err(lambda: cmd(srv, 'ask ac4 "Dep4" after=ac6,aa1\nend\n'),
                       "no such card", "…and a kept condition on a card deleted outright does block a new one")
            expect_err(lambda: cmd(srv, 'ask ac2 "Dep" after=ac1,zz9\nend\n'),
                       "no such card", "…but a newly named card still has to exist")
            expect_err(lambda: cmd(srv, 'ask ac2 "Dep" after=ac2\nend\n'),
                       "itself", "…and a card still cannot wait for itself")
            # the busy command: no slack
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nbusy ag1 "task" signal=bz\nend\n')
            since = srv.parse_iso(doc(srv, "agents", "ag1")["since"])
            signal(srv, "bz-old.md", "STATUS: DONE\n", since - 60)
            srv.check_outbox()
            check(doc(srv, "agents", "ag1")["state"] == "busy", "a busy command without a card: a file a minute older does not count")
            signal(srv, "bz-new.md", "STATUS: DONE\n", since + 2)
            srv.check_outbox()
            check(doc(srv, "agents", "ag1").get("signal_file") == "bz-new.md", "…a newer one does")
            # a busy archived session blocks its next text — one rule with the page's isArchived
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "A" when=now\npaste aa1 ag1 "T" <<<\nx\n>>>\nend\n')
            srv.apply_ops([{"op": "update", "path": "agents/ag1", "data": {"state": "busy", "archived": True}}], "test")
            check("working now" in queue_of(srv, "aa1", 0), "a busy session that carries archived still blocks: %r" % queue_of(srv, "aa1", 0))
            # the queue order: sorted once per digest pass, not per text
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\n' + "".join('ask q%02d "Q"\npaste q%02d ag1 "A" <<<\nx\n>>>\npaste q%02d ag1 "B" <<<\ny\n>>>\n'
                                                            % (i, i, i) for i in range(30)) + "end\n")
            calls, orig = [0], srv._ask_key
            srv._ask_key = lambda *a: (calls.__setitem__(0, calls[0] + 1), orig(*a))[1]
            try:
                srv.write_digest()
            finally:
                srv._ask_key = orig
            check(calls[0] <= 2 * 90, "the digest sorts the queue once: %d key calls for 30 cards, 60 texts" % calls[0])

        with scenario("two conditions met in one tick — the dependent's \"Opened\" goes to the log"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nagent ag2 "T" group=code\nask aa1 "C1" when=now\npaste aa1 ag1 "T1" signal=w1 <<<\nx\n>>>\n'
                     'ask aa2 "C2" when=now\npaste aa2 ag2 "T2" signal=w2 <<<\ny\n>>>\nask ab1 "Dep" after=aa1:signal,aa2:signal\nend\n')
            page_sent(srv, "aa1", 0)
            page_sent(srv, "aa2", 0)
            signal(srv, "w1.md", "STATUS: DONE\n", time.time())
            signal(srv, "w2.md", "STATUS: DONE\n", time.time())
            srv.check_outbox()
            check(after_st(srv, "ab1")[0] == "ok" and sum("Opened: ab1" in t for t in logs(srv)) == 1,
                  "both conditions met in one tick — one \"Opened\" line: %s" % [t for t in logs(srv) if "ab1" in t])

        with scenario("the page — dependency/queue functions extracted under node"):
            res = run_page(["afterList", "afterState", "askKey", "keyCmp", "keyLess", "isArchived", "queueView", "queueBlock"], """
    st.asks = [
      { id: "aa1", done: false, created_at: "2026-11-01T00:00:00Z", pastes: [{ label: "P1", agent: "ag1" }] },
      { id: "aa2", done: false, after: ["aa1:checked"], created_at: "2026-11-01T00:00:00Z", pastes: [{ label: "P2", agent: "ag1" }] } ];
    st.agents = [{ id: "ag1", state: "busy", name: "S" }];
    const r = [];
    r.push(afterState(st.asks[1]).st === "wait");
    st.asks[0].checked_at = "t";
    r.push(afterState(st.asks[1]).st === "ok");
    r.push(!queueBlock(st.asks[0], 0).includes("aa2"));
    r.push(queueBlock(st.asks[1], 0).includes("aa1"));
    st.asks[0].done = true;
    r.push(queueBlock(st.asks[1], 0).includes("session"));
    st.asks[0].done = false; st.asks[0].after = ["aa2:checked"]; st.asks[1].after = []; st.asks[1].checked_at = "";
    r.push(!queueBlock(st.asks[1], 0).includes("aa1"));
    r.push(queueBlock(st.asks[1], 0).includes("session"));
    r.push(afterState({ id: "aa3", after: ["zz9"], pastes: [] }).st === "fail");
    st.asks.push({ id: "aa4", done: true, pastes: [{ agent: "ag1", signal: "s", sent_at: "t", sig_at: "t" }, { agent: "ag1", signal: "s2", sent_at: "t" }] });
    r.push(afterState({ id: "aa5", after: ["aa4:signal"], pastes: [] }).st === "wait");
    st.asks.push({ id: "aa7", done: true, pastes: [{ agent: "ag1", signal: "s", sent_at: "t", sig_at: "t", sig_status: "STOPPED", sig_review: "APPROVED" }] });
    r.push(afterState({ id: "aa8", after: ["aa7:approved"], pastes: [] }).st === "fail");
    st.asks[st.asks.length - 1].pastes[0].sig_status = "DONE";
    r.push(afterState({ id: "aa8", after: ["aa7:approved"], pastes: [] }).st === "ok");
    console.log(JSON.stringify(r));""", {})
            if res is None:
                tk.skip("page rules under node (node not found)")
            else:
                check(isinstance(res, list) and len(res) == 11 and all(res), "the page's dependency/queue rules hold (node): %s" % (res,))

        with scenario("server = page: after= and the queue on one set of cards (node)"):
            reset(srv)
            t = "2026-11-01T00:00:%02dZ"
            sig = lambda **k: dict({"agent": "ag1", "signal": "s", "sent_at": "t", "sig_at": "t"}, **k)   # noqa: E731
            asks = {
                "cx1": {"done": True, "created_at": t % 1, "pastes": [sig(sig_status="?", sig_review="APPROVED")]},
                "cx2": {"done": True, "created_at": t % 2, "pastes": [sig(sig_status="STOPPED", sig_review="APPROVED")]},
                "cx3": {"done": True, "created_at": t % 3, "pastes": [sig(sig_status="DONE")]},
                "aa1": {"created_at": t % 10, "pastes": [{"label": "A1", "agent": "ag1"}, {"label": "A2", "agent": "ag1"}]},
                "aa2": {"created_at": t % 11, "after": ["aa1:checked"], "pastes": [{"label": "B", "agent": "ag1"}]},
                "aa3": {"created_at": t % 12, "after": ["zz9"], "pastes": [{"label": "C", "agent": "ag2"}]},
                "aa4": {"created_at": t % 13, "after": ["ar1"], "pastes": [{"label": "D", "agent": "ag2"}]},
                "aa5": {"created_at": t % 14, "after": ["ar1:approved", "ar4:checked"], "pastes": [{"label": "E", "agent": "ag3"}]},
                "aa6": {"created_at": t % 15, "after": ["ar2:signal"], "pastes": []},
                "aa7": {"created_at": t % 16, "after": ["ar3:approved"], "pastes": []},
                "aa8": {"created_at": t % 17, "after": ["cx1:approved"], "pastes": []},
                "aa9": {"created_at": t % 18, "after": ["cx2:approved"], "pastes": []},
                "ab1": {"created_at": t % 19, "after": ["cx3:approved"], "pastes": []},
                "ab2": {"created_at": t % 20, "after": ["ar5"], "pastes": []},
                "ab3": {"created_at": t % 21, "after": ["aa1:bogus"], "pastes": [{"label": "F", "agent": "ag3"}]},
                "ab4": {"created_at": t % 22, "pastes": [{"label": "G", "agent": "ag2"}, {"label": "H", "agent": "ag4"}]},
                "ab5": {"created_at": t % 23, "unlocked_at": "t", "after": ["zz9"], "pastes": [{"label": "I", "agent": "ag2"}]},
            }
            srv.state["docs"] = {"asks": asks, "agents": {
                "ag1": {"name": "S1", "state": "idle"}, "ag2": {"name": "S2", "state": "busy", "archived": True},
                "ag3": {"name": "S3", "state": "busy"}, "ag4": {"name": "S4", "state": "idle", "archived": True}}}
            srv._archived_asks = {
                "ar1": {"done": True, "checked_at": None, "pastes": [sig(sig_status="DONE", sig_review="APPROVED")]},
                "ar2": {"done": True, "checked_at": None, "pastes": [{"agent": "ag1", "signal": "s", "sent_at": "t"}]},
                "ar3": {"done": True, "checked_at": None, "pastes": [sig(sig_status="?", sig_review="APPROVED")]},
                "ar4": {"done": True, "checked_at": "t", "pastes": []},
                "ar5": {"done": False, "checked_at": None, "pastes": []}}
            docs = srv.state["docs"]
            want = {i: [list(srv.after_state(docs, a))] + [srv.queue_block(docs, i, j) for j in range(len(a["pastes"]))]
                    for i, a in asks.items() if not a.get("done")}
            data = {"asks": [dict(a, id=i) for i, a in asks.items()],
                    "agents": [dict(a, id=i) for i, a in docs["agents"].items()],
                    "archived": srv.archived_refs(docs)}
            got = run_page(["afterList", "afterState", "askKey", "keyCmp", "keyLess", "isArchived", "queueView", "queueBlock"], """
    st.asks = D.asks; st.agents = D.agents; st.archived = D.archived;
    const out = {};
    for (const a of st.asks.filter(x => !x.done)) {
      const s = afterState(a);
      out[a.id] = [[s.st, s.why]].concat(a.pastes.map((p, i) => queueBlock(a, i)));
    }
    console.log(JSON.stringify(out));""", data)
            if got is None:
                tk.skip("server = page under node (node not found)")
            else:
                diff = {i: (want[i], (got or {}).get(i) if isinstance(got, dict) else got) for i in want
                        if not isinstance(got, dict) or got.get(i) != want[i]}
                check(not diff, "the page decides every card and text as the server does: %s" % (diff or "%d cards" % len(want)))
                check(want["aa7"][0][0] == "fail" and "status not recognized" in want["aa7"][0][1][0]
                      and want["aa5"][0][0] == "ok" and want["aa6"][0][0] == "fail" and want["ab2"][0][0] == "fail",
                      "…on archived cards and an unrecognized status: %s" % {k: want[k][0] for k in ("aa5", "aa6", "aa7", "ab2")})

        with scenario("the dashboard dictionaries are complete and language-pure"):
            page_text = (HERE / "pult" / "index.html").read_text(encoding="utf-8")
            a = page_text.index("  const I18N = ") + len("  const I18N = ")
            b = page_text.index("  let lang = ", a)
            cats = json.loads(page_text[a:b].strip().rstrip(";"))
            enc, ruc = cats.get("en", {}), cats.get("ru", {})
            flat_en, flat_ru = [], []
            def flat(x, out):
                for v in x.values():
                    if isinstance(v, str): out.append(v)
                    elif isinstance(v, list): out.extend(y for y in v if isinstance(y, str))
            flat(enc, flat_en); flat(ruc, flat_ru)
            check(set(enc) == set(ruc), "en/ru dictionary keys are the same: en-only %s, ru-only %s" % (sorted(set(enc)-set(ruc))[:5], sorted(set(ruc)-set(enc))[:5]))
            check(not [x for x in flat_en if re.search(r"[А-Яа-яЁё]", x)], "the English dictionary has no Russian text: %s" % ([x for x in flat_en if re.search(r"[А-Яа-яЁё]", x)][:4],))
            static = re.sub(r"<script\b.*?</script>", "", page_text, flags=re.S | re.I)
            static = re.sub(r"<style\b.*?</style>", "", static, flags=re.S | re.I)
            static = re.sub(r"/\*.*?\*/", "", static, flags=re.S)
            check(not re.search(r"[А-Яа-яЁё]", static), "the static HTML shell has no Russian text outside the dictionaries: %s" % (re.findall(r".{0,45}[А-Яа-яЁё].{0,45}", static)[:2],))
            res = run_page(["plural"], """
    const en077 = [1, 2, 11, 21, 22].map(n => plural("s077", n));
    const en141 = [1, 2].map(n => plural("s141", n));
    const enAgo = [1, 2, 5].map(n => plural("p_minutes_ago", n));
    const enFiles = [1, 2].map(n => plural("p_mail_files", n));
    lang = "ru";
    const ru077 = [1, 2, 5, 11, 12, 21, 22, 25].map(n => plural("s077", n));
    const ru141 = [1, 2, 5, 11, 12, 21, 22, 25].map(n => plural("s141", n));
    const ruAgo = [1, 2, 5, 21].map(n => plural("p_minutes_ago", n));
    const ruFiles = [1, 2, 5].map(n => plural("p_mail_files", n));
    console.log(JSON.stringify({ en077, en141, enAgo, enFiles, ru077, ru141, ruAgo, ruFiles }));""", {})
            if res is None:
                tk.skip("plural forms under node (node not found)")
            else:
                want_plural = {
                    "en077": ["! not sent 1 day.", "! not sent 2 days.", "! not sent 11 days.", "! not sent 21 days.", "! not sent 22 days."],
                    "en141": ["waiting for verification for 1 day.", "waiting for verification for 2 days."],
                    "ru077": ["! не отправлено 1 день.", "! не отправлено 2 дня.", "! не отправлено 5 дней.", "! не отправлено 11 дней.",
                              "! не отправлено 12 дней.", "! не отправлено 21 день.", "! не отправлено 22 дня.", "! не отправлено 25 дней."],
                    "ru141": ["ждёт проверки 1 день.", "ждёт проверки 2 дня.", "ждёт проверки 5 дней.", "ждёт проверки 11 дней.",
                              "ждёт проверки 12 дней.", "ждёт проверки 21 день.", "ждёт проверки 22 дня.", "ждёт проверки 25 дней."],
                    "enAgo": ["1 minute ago", "2 minutes ago", "5 minutes ago"],
                    "enFiles": ["1 file", "2 files"],
                    "ruAgo": ["1 минуту назад", "2 минуты назад", "5 минут назад", "21 минуту назад"],
                    "ruFiles": ["1 файл", "2 файла", "5 файлов"],
                }
                check(res == want_plural, "English and Russian plural forms follow the number, including 11–14 and 21/22: %s" % (res,))

        with scenario("page-visible server messages are localized (node)"):
            res = run_page(["serverReason", "serverError", "logText", "markAsk", "unlockAsk", "applyLangConstants", "fmt"], """
lang = "ru";
const out = {};
out.reason = serverReason("aa1 is not on the board — condition not met");
out.archived = serverReason("aa1 is in the archive — condition not met (aa1 is not sent)");
out.session = serverReason("session «S» finishes its current text (working now)");
out.first = serverReason("first aa1 «T»");
out.error = serverError("asks/aa1: version 4, expected 3");
out.locked = serverError('card aa1 is locked: aa2 is not done. If the order is wrong — "Open out of turn"');
out.openerr = serverError("files .exe cannot be opened — copy the path with the icon");
out.followref = serverError("follow-up 'Fix' has no signal= of its own — the coordinator must fix the card");
out.amendref = serverError("the amendment signal 'sig-a' differs from the session's expected 'sig-b' — a correction waits for the same signal");
out.service = serverError("unknown command 'bogus'; known: agent");
out.service2 = serverError("the file must end with the line: end");
out.service3 = serverError("ops must be a non-empty list");
out.confirm = t("c_done_no_sig", { sig: "sig-x", name: "S" });
out.log = logText("Sent as a follow-up: S — task");
out.signal = logText("Signal: S — sig.md (archived by itself)");
await markAsk({ id: "aa1", title: "T", _v: 1 }, true, {});
out.toast = toastMessages[0];
out.journal = sent[1].data.text;
globalThis.confirm = () => true;
await unlockAsk({ id: "aa2", title: "L", _v: 2 }, "aa1 не сделана", false, {}, "aa1 is not done");
out.unlockJournal = sent[1].data.text;
lang = "en";
applyLangConstants();
out.wlabEn = WLAB.daily;
lang = "ru";
applyLangConstants();
out.wlabRu = WLAB.daily;
lang = "en";
out.fmtEn = fmt("2026-01-02T03:04:00Z");
lang = "ru";
out.fmtRu = fmt("2026-01-02T03:04:00Z");
out.fmtChanged = out.fmtEn !== out.fmtRu;
delete out.fmtEn;
delete out.fmtRu;
console.log(JSON.stringify(out));
""", {})
            want = {
                "reason": "aa1 нет на доске — условие не выполнено",
                "archived": "aa1 в архиве — условие не выполнено (aa1 не отправлена)",
                "session": "сессия «S» завершит текущий текст (сейчас работает)",
                "first": "сначала aa1 «T»",
                "error": "asks/aa1: версия 4, ожидалась 3",
                "locked": 'карточка aa1 заперта: aa2 не сделана. Если порядок неверен — «Открыть вне очереди»',
                "openerr": "файлы .exe нельзя открыть — скопируй путь значком",
                "followref": "у дополнения 'Fix' нет своего signal= — координатор должен поправить карточку",
                "amendref": "сигнал поправки 'sig-a' отличается от ожидаемого 'sig-b' — поправка ждёт тот же сигнал",
                "service": "unknown command 'bogus'; known: agent",
                "service2": "the file must end with the line: end",
                "service3": "ops must be a non-empty list",
                "confirm": "Сигнала «sig-x» нет. Отметить «S» готовой вручную?\nУсловия других карточек «:signal» и «:approved» от этого не откроются — их открывает только настоящий сигнал.",
                "journal": "Done: T",
                "unlockJournal": "Open out of turn: aa2 — L (aa1 is not done)",
                "fmtChanged": True,
                "wlabEn": "day",
                "wlabRu": "день",
                "log": "Отправлено вдогонку: S — task",
                "signal": "Сигнал: S — sig.md (сессия ушла в архив сама)",
                "toast": "Отмечено сделанным",
            }
            if res is None:
                tk.skip("page-visible server messages under node (node not found)")
            else:
                check(res == want, "Russian mode localizes owner-facing errors, keeps service errors English, writes journal rows in English and localizes dates: %r" % (res,))

        with scenario("the page — an added_at ahead of the browser clock is not stale (node)"):
            res = run_page(["isMalformedPaste", "unsentMin", "unsentDays", "RX_NOW", "minuteTick"], """
    const future = new Date(Date.now() + 60000).toISOString();
    const ask = { when: "now", pastes: [{ agent: "ag1", added_at: future }] };
    let stale = !!unsentDays(ask), renders = 0;
    const card = {
      getAttribute: (k) => ({ "data-wait": future })[k] || "",
      hasAttribute: () => false,
      querySelector: () => stale ? { stale: true } : null,
      textContent: ""
    };
    global.document = { querySelectorAll: (sel) => sel === "[data-wait]" ? [card] : [] };
    global.renderKeeping = () => { renders++; stale = !!unsentDays(ask); };
    global.renderStamp = () => {};
    global.resetTxt = () => "";
    global.agoFill = () => {};
    global.selBlock = () => false;
    minuteTick(); minuteTick();
    const label = "! not sent " + unsentDays(ask) + " d.";
    console.log(JSON.stringify({ days: unsentDays(ask), stale, renders, minus: label.includes("-") }));""", {})
            if res is None:
                tk.skip("added_at ahead of the browser clock (node not found)")
            else:
                check(res == {"days": 0, "stale": False, "renders": 0, "minus": False},
                      "a future added_at stays at 0 days, without a stale card, a negative label or a redraw loop: %s" % (res,))

        with scenario("the page — the queue line, closing on \"Sent\", ifVersion, archive by hand (node)"):
            res = run_page(["isMalformedPaste", "queueLine"], """
    const P = [{ agent: "ag1" }, { agent: "ag1" }], all = () => true;
    console.log(JSON.stringify([queueLine(P, ["", "aa1 «A»"], all) === "", queueLine(P, ["aa0 «Z»", "aa1 «A»"], all) === "aa0 «Z»",
                                queueLine([{ agent: "ag1" }, {}], ["aa0 «Z»", ""], i => i <= 0) === "aa0 «Z»"]));""", {})
            if res is None:
                tk.skip("page buttons under node (node not found)")
            else:
                check(res == [True, True, True], "the card-wide queue line only when nothing on the card is free now (visible texts): %s" % (res,))
                res = run_page(["isMalformedPaste", "rawPaste", "stepsDone", "closesOnSend", "sendPaste"], """
    const btn = {}, r = [];
    await sendPaste({ id: "aa1", _v: 7, pastes: [{ agent: "ag1", label: "T" }, { label: "Own" }] }, 0, btn);
    r.push(!("done" in sent[0].data) && sent[0].ifVersion === 7);
    await sendPaste({ id: "aa2", _v: 3, pastes: [{ agent: "ag1", label: "T" }, { label: "Own", ok_at: "t" }] }, 0, btn);
    r.push(sent[0].data.done === true);
    console.log(JSON.stringify(r));""", {})
                check(res == [True, True], "\"Sent\" closes a usual card only with the owner's blocks marked; it passes ifVersion: %s" % (res,))
                res = run_page(["markAsk", "archiveAgent"], """
    const btn = {}, r = [];
    await markAsk({ id: "aa3", _v: 9, title: "X" }, true, btn);
    r.push(sent[0].ifVersion === 9);
    await archiveAgent({ id: "ag1", name: "S" }, true, btn);
    r.push(!!(sent[0].data.done_at && sent[0].data.done_at.__delete__));
    console.log(JSON.stringify(r));""", {})
                check(res == [True, True], "\"All done\" passes ifVersion; \"Archive\" clears done_at: %s" % (res,))
                res = run_page(["cleanPaste", "isMalformedPaste", "rawPaste", "stepsDone", "closesOnSend", "passPatch", "sendPaste"], """
    const bad = cleanPaste("junk"), btn = {}, r = [];
    const patch = passPatch({ id: "aa4", _v: 5, pastes: [bad, { label: "Own" }] }, 1, true, "now");
    r.push(patch.pastes[0] === "junk" && patch.pastes[1].ok_at === "now" && bad.label === "Malformed entry");
    await sendPaste({ id: "aa5", _v: 6, pastes: [bad, { agent: "ag1", label: "Task" }] }, 1, btn);
    r.push(sent[0].data.pastes[0] === "junk" && !!sent[0].data.pastes[1].sent_at);
    r.push(stepsDone([bad, { ok_at: "t" }]) === true);
    r.push(stepsDone([bad]) === false);
    console.log(JSON.stringify(r));""", {})
                check(res == [True, True, True, True],
                      "a click next to a malformed paste writes the raw malformed entry back unchanged; it is outside stepsDone: %s" % (res,))
                res = run_page(["isMalformedPaste", "rawPaste", "stepsDone", "closesOnSend", "passPatch", "sigList", "sendPaste", "passPaste", "markAsk", "unlockAsk", "doneAgent", "doneNoSig", "archiveAgent", "archiveReviewed"], """
    const inside = {}, outside = {};
    const card = { contains: (n) => n === inside || n === card };
    const btn = { disabled: false, closest: (sel) => sel.includes(".ask") && sel.includes(".agent") ? card : null };
    let sel = null, removed = 0, forceArgs = [];
    const mkSel = (node) => {
      const range = { commonAncestorContainer: node };
      return { isCollapsed: false, rangeCount: 1, anchorNode: node, focusNode: node,
        getRangeAt: () => range, removeAllRanges() { this.isCollapsed = true; this.rangeCount = 0; removed++; }, toString: () => "selected" };
    };
    global.window = { getSelection: () => sel };
    globalThis.confirm = () => true;
    refresh = async (force) => { forceArgs.push(force); };
    const ask = { id: "aa1", _v: 7, pastes: [{ agent: "ag1", label: "T" }, { label: "Own" }] };
    st.asks = [ask];
    const ag = { id: "ag1", name: "S", _v: 2 };
    const actions = [
      () => sendPaste(ask, 0, btn),
      () => passPaste(ask, 1, btn, true),
      () => markAsk(ask, true, btn),
      () => unlockAsk(ask, "waits", false, btn, "waits"),
      () => doneAgent(ag, btn),
      () => doneNoSig(Object.assign({ signal: ["sig.md"] }, ag), btn),
      () => archiveAgent(ag, true, btn),
      () => archiveReviewed(ag, btn)
    ];
    const insideOut = [];
    for (const fn of actions) {
      const r0 = removed, f0 = forceArgs.length;
      sel = mkSel(inside); selHold = 123;
      await fn();
      insideOut.push([removed - r0, forceArgs.length - f0, sel.isCollapsed, selHold]);
    }
    sel = mkSel(outside); selHold = 123;
    const r0 = removed, f0 = forceArgs.length;
    await sendPaste(Object.assign({}, ask, { id: "aa2" }), 0, btn);
    console.log(JSON.stringify({ inside: insideOut, outside: [removed - r0, forceArgs.length - f0, sel.isCollapsed, selHold],
      forced: forceArgs.length === actions.length && forceArgs.every(x => x === true) }));""", {})
                one = [1, 1, True, 0]
                check(res == {"inside": [one] * 8, "outside": [0, 0, False, 123], "forced": True},
                      "successful card/session clicks clear a selection inside their own card, reset its hold and force a redraw; a selection outside stays held: %s" % (res,))
                res = run_page(["list", "byTsDesc", "byOrder", "cleanPaste", "refresh"], """
    loaded = false; online = false; ver = -1; coordRev = ""; sigRev = ""; inflight = false; refreshAgain = false; checkedAt = null;
    const states = [];
    let renders = 0;
    api = async (what) => what === "state" ? new Promise(r => states.push(r)) : { version: 0 };
    globalThis.renderStamp = () => {};
    globalThis.selBlock = () => false;
    globalThis.renderDeferred = () => {};
    globalThis.syncQuotaVersions = () => {};
    globalThis.note = () => {};
    globalThis.serverError = (x) => x;
    globalThis.renderQuotaCurrent = () => {};
    globalThis.renderKeeping = () => { renders++; };
    globalThis.render = () => {};
    globalThis.$ = () => ({ hidden: true });
    const state = (version) => ({ version, updated: "u", sig_rev: "", docs: {}, signals: [], archived_asks: {}, paths: null, coord: null, coord_rev: "" });
    const first = refresh(false);
    refresh(true);
    states[0](state(1));
    await first;
    const queued = states.length;
    if (states[1]) states[1](state(2));
    await new Promise(r => setTimeout(r, 10));
    console.log(JSON.stringify({ states: states.length, queued, renders }));""", {})
                check(res == {"states": 2, "queued": 2, "renders": 2},
                      "a forced redraw requested while another refresh is in flight runs as a trailing refresh instead of being dropped: %s" % (res,))
                res = run_page(["normPathText", "networkishPath", "pathInsideText", "pathMayOpen"], """
    st.paths = D.paths;
    console.log(JSON.stringify(D.cases.map(x => pathMayOpen(x[0]) === x[1])));""", {
                    "paths": {"sep": "\\", "root": "D:\\root", "coord": "D:\\root\\coord",
                              "open_roots": ["D:\\root", "\\\\HOST\\share"]},
                    "cases": [["D:\\root\\a.md", True],
                              ["\\\\203.0.113.1\\share\\a.md", False],
                              ["//203.0.113.1/share/a.md", False],
                              ["smb://203.0.113.1/share/a.md", False],
                              ["\\\\host\\share\\dir\\a.md", True],
                              ["//HOST/share/dir/a.md", True],
                              ["smb://host/share/dir/a.md", True],
                              ["\\\\?\\D:\\root\\a.md", False]]})
                check(res == [True] * 8, "network/device paths open only when textually inside a dashboard root; otherwise they are copy-only: %s" % (res,))
                res = run_page(["PATH_RE", "isPath"], """
    console.log(JSON.stringify(D.cases.map(x => {
      const hits = Array.from(x[0].matchAll(PATH_RE)).map(m => m[0]).filter(isPath);
      return hits.length === (x[1] ? 1 : 0) && (!x[1] || hits[0] === x[0]);
    })));""", {"cases": [["\\\\host\\share\\a.md", True], ["//host/share/a.md", True],
                           ["smb://host/share/a.md", True], ["\\\\?\\D:\\x\\a.md", True],
                           ["\\\\.\\C:\\x\\a.md", True], ["http://host/share/a.md", False]]})
                check(res == [True] * 6, "share and device spellings are recognised as copyable paths, but not inside a URL: %s" % (res,))
                res = run_page(["sigList", "agentAsk"], """
    st.asks = D.asks;
    const r = agentAsk({ id: "ag1", signal: ["sig-a", "sig-b"], signal_file: "sig-b-done.md" });
    console.log(JSON.stringify([r && r.main.id]));""", {"asks": [
      {"id": "aa1", "pastes": [{"agent": "ag1", "signal": ["sig-a", "sig-b"], "sent_at": "2026-01-01T00:00:00Z"}]},
      {"id": "aa2", "pastes": [{"agent": "ag1", "signal": "other", "sent_at": "2026-01-01T01:00:00Z"}]}]})
                check(res == ["aa1"], "agentAsk matches every signal of a multi-signal paste: %s" % (res,))
                res = run_page(["projectRec", "projectMap", "projOf", "projCoord", "pausedMap", "isPaused", "vis", "coordVis"], """
    st.meta = { paused: { x: "t" }, projects: { x: { coord: "xco" }, a: { coord: "aco" } } };
    st.coord = [{ project: "xco" }, { project: "aco" }];
    console.log(JSON.stringify([vis([{ id: "xa1" }, { id: "aa1" }]).map(x => x.id), coordVis().map(c => c.project)]));""", {})
                check(res == [["aa1"], ["aco"]], "the page filters every record kind and coordinator mail of a paused project: %s" % (res,))

        with scenario("the page — empty quota fields send only non-empty edits and keep fresh automatic values (node)"):
            res = run_page(["MAXF", "QFIELDS", "quotaFormState", "syncQuotaVersions", "renderQuotaCurrent", "finishManual", "geminiMerge", "maxMerge", "setupQuota"], """
    const ids = ["q-day", "q-week", "m-day", "m-week", "m-fable"], inputs = {}, currents = {}, btn = { disabled: false };
    function makeInput(id) {
      const el = { id, listeners: {}, addEventListener(name, fn) { (this.listeners[name] = this.listeners[name] || []).push(fn); } };
      let value = "";
      Object.defineProperty(el, "value", { get: () => value, set: (v) => { value = String(v); } });
      return el;
    }
    function cur(id) { if (!currents[id]) currents[id] = { textContent: "" }; return currents[id]; }
    for (const id of ids) inputs[id] = makeInput(id);
    const form = {
      listeners: {},
      addEventListener(name, fn) { (this.listeners[name] = this.listeners[name] || []).push(fn); },
      querySelector() { return btn; }
    };
    globalThis.$ = (id) => id === "quota-form" ? form : (id.endsWith("-cur") ? cur(id) : inputs[id]);
    globalThis.document = { activeElement: null };
    setupQuota();
    st.quota = { daily: 10, weekly: 20, _v: 5 };
    st.max = { daily: 30, weekly: 40, fable_weekly: 50, _v: 8 };
    renderQuotaCurrent();
    const blank = ids.every(id => inputs[id].value === "");
    st.quota = { daily: 12, weekly: 25, _v: 6 };       // a fresh automatic report lands before the owner submits
    st.max = { daily: 45, weekly: 40, fable_weekly: 50, _v: 9 };
    renderQuotaCurrent();
    inputs["q-day"].value = "11";
    sent = null;
    await form.listeners.submit[0]({ preventDefault() {} });
    console.log(JSON.stringify({ blank, labels: ids.map(id => currents[id + "-cur"].textContent), sent }));""", {})
            if res is None:
                tk.skip("empty quota form under node (node not found)")
            else:
                ops = res.get("sent") if isinstance(res, dict) else None
                check(res.get("blank") is True and isinstance(ops, list) and len(ops) == 1
                      and ops[0].get("path") == "meta/quota" and ops[0].get("ifVersion") == 6
                      and (ops[0].get("data") or {}).get("daily") == 11 and "weekly" not in (ops[0].get("data") or {})
                      and "Now: 25%" in (res.get("labels") or []) and "Now: 45%" in (res.get("labels") or []),
                      "empty fields stay empty, only the non-empty edit goes out, and fresh automatic values stay visible/untouched: %s" % (res,))

        with scenario("the quota form recovers after a 409 without losing typed values (node)"):
            res = run_page(["MAXF", "QFIELDS", "quotaFormState", "syncQuotaVersions", "renderQuotaCurrent", "finishManual", "geminiMerge", "maxMerge", "setupQuota"], """
    const ids = ["q-day", "q-week", "m-day", "m-week", "m-fable"], inputs = {}, currents = {}, btn = { disabled: false };
    function makeInput(id) {
      const el = { id, listeners: {}, addEventListener(name, fn) { (this.listeners[name] = this.listeners[name] || []).push(fn); } };
      let value = "";
      Object.defineProperty(el, "value", { get: () => value, set: (v) => { value = String(v); } });
      return el;
    }
    function cur(id) { if (!currents[id]) currents[id] = { textContent: "" }; return currents[id]; }
    for (const id of ids) inputs[id] = makeInput(id);
    const form = {
      listeners: {},
      addEventListener(name, fn) { (this.listeners[name] = this.listeners[name] || []).push(fn); },
      querySelector() { return btn; }
    };
    globalThis.$ = (id) => id === "quota-form" ? form : (id.endsWith("-cur") ? cur(id) : inputs[id]);
    globalThis.document = { activeElement: null };
    setupQuota();
    st.quota = { daily: 10, weekly: 20, _v: 5 };
    renderQuotaCurrent();
    inputs["q-day"].value = "11";
    let fail409 = true;
    write = async (ops) => {
      if (fail409) { fail409 = false; const e = new Error("conflict"); e.status = 409; throw e; }
      sent = ops; return {};
    };
    refresh = async () => { st.quota = { daily: 12, weekly: 25, _v: 6 }; renderQuotaCurrent(); };
    await form.listeners.submit[0]({ preventDefault() {} });
    const kept = inputs["q-day"].value === "11";
    const versionAfter409 = quotaFormState.versions.quota;
    sent = null;
    await form.listeners.submit[0]({ preventDefault() {} });
    console.log(JSON.stringify([kept, versionAfter409, sent && sent[0] && sent[0].ifVersion,
                                inputs["q-day"].value, toastMessages.join(" | ")]));""", {})
            if res is None:
                tk.skip("quota form 409 recovery under node (node not found)")
            else:
                check(isinstance(res, list) and res[0] is True and res[1] == 6 and res[2] == 6 and res[3] == ""
                      and "typed numbers were kept" in res[4],
                      "after a 409 the typed value stays, versions refresh, the retry is not stuck, and the message explains it: %s" % (res,))

        with scenario("a follow-up or amendment: the server, not the page, decides the session"):
            reset(srv)
            cmd(srv, '''agent ag1 "S" group=code
ask aa1 "Card"
paste aa1 ag1 "Main" signal=sig-main task="first task" <<<
main text
>>>
ask aa2 "Next" after=aa1:signal
end
''')
            page_sent(srv, "aa1", 0)
            a0 = dict(doc(srv, "agents", "ag1"))
            cmd(srv, 'paste aa1 ag1 "Follow-up" signal=sig-follow followup expect=5 <<<\nmore details\n>>>\nend\n')
            check(queue_of(srv, "aa1", 1) == "", "a follow-up is not locked by the session's current work")
            res = page_sent(srv, "aa1", 1)
            acts = [r.get("action") for r in res if isinstance(r, dict)]
            a = doc(srv, "agents", "ag1")
            check("followup" in acts, "the server answers action=followup: %r" % acts)
            check(a.get("state") == "busy" and a.get("signal") == "sig-follow" and a.get("since") == a0.get("since")
                  and a.get("task") == "first task" and a.get("expect_h") == 5.0,
                  "only the expected signal and expect change: %r" % {k: a.get(k) for k in ("state", "signal", "since", "task", "expect_h")})
            check(any(t.startswith("Sent as a follow-up:") for t in logs(srv)), "the follow-up log line is English")
            t0 = time.time()
            signal(srv, "sig-follow-done.md", "STATUS: DONE" + chr(10), t0 - 3600)
            srv.check_outbox()
            check(doc(srv, "agents", "ag1").get("state") == "busy" and not doc(srv, "asks", "aa1").get("pastes", [])[1].get("sig_file"),
                  "a follow-up signal from before the follow-up does not count")
            signal(srv, "sig-main-done.md", "STATUS: DONE\n", t0)
            srv.check_outbox()
            check(doc(srv, "agents", "ag1").get("state") == "busy", "the old signal no longer finishes the session")
            signal(srv, "sig-follow-done.md", "STATUS: DONE\n", t0 + 1)
            srv.check_outbox()
            check(doc(srv, "agents", "ag1").get("state") == "review", "the follow-up signal finishes it")
            p1 = doc(srv, "asks", "aa1").get("pastes", [])[1]
            check(p1.get("sig_file") == "sig-follow-done.md", "the follow-up signal is registered on its own text: %r" % p1)
            check(srv.after_state(srv.state["docs"], doc(srv, "asks", "aa2"))[0] == "ok", "the dependent card unlocks on the follow-up signal")

        with scenario("bad follow-up/amendment combinations are refused; an amendment keeps the session"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nask aa1 "Card"\npaste aa1 ag1 "Main" signal=sig-main <<<\nmain text\n>>>\nask aa2 "Next" after=aa1:signal\nend\n')
            page_sent(srv, "aa1", 0)
            expect_err(lambda: cmd(srv, 'paste aa1 ag1 "No signal" followup <<<\nt\n>>>\nend\n'),
                       "own signal", "followup without signal= is refused")
            expect_err(lambda: cmd(srv, 'paste aa1 ag1 "Same" signal=sig-main-more followup <<<\nt\n>>>\nend\n'),
                       "overlap", "a follow-up signal overlapping the expected one is refused")
            expect_err(lambda: cmd(srv, 'paste aa1 ag1 "Both" signal=sig-other followup amend <<<\nt\n>>>\nend\n'),
                       "together", "followup+amend together is refused")
            cmd(srv, 'paste aa1 ag1 "Amendment" amend task="first task, corrected" <<<\nuse the correction\n>>>\nend\n')
            check(queue_of(srv, "aa1", 1) == "", "an amendment is not locked by the session's current work")
            a0 = dict(doc(srv, "agents", "ag1"))
            res = page_sent(srv, "aa1", 1)
            acts = [r.get("action") for r in res if isinstance(r, dict)]
            a = doc(srv, "agents", "ag1")
            check("amend" in acts and a.get("state") == "busy" and a.get("signal") == "sig-main"
                  and a.get("since") == a0.get("since") and a.get("task") == "first task, corrected"
                  and a.get("busy_text") == a0.get("busy_text"),
                  "an amendment keeps state/start/signal/text ownership and replaces only the visible task: %r %r" % (acts, a))
            check(any(t.startswith("Sent as an amendment:") for t in logs(srv)), "the amendment log line is English")
            expect_err(lambda: cmd(srv, 'paste aa1 ag1 "Bad amendment" signal=sig-other amend <<<\nt\n>>>\nend\n'),
                       "same signal", "an amendment with another signal is refused")
            signal(srv, "sig-main-after-amend.md", "STATUS: DONE\n", time.time())
            srv.check_outbox()
            p0 = doc(srv, "asks", "aa1").get("pastes", [])[0]
            check(p0.get("sig_file") == "sig-main-after-amend.md",
                  "the original text still owns the main signal after an amendment: %r" % p0)
            check(srv.after_state(srv.state["docs"], doc(srv, "asks", "aa2"))[0] == "ok",
                  "the dependent card opens on the main signal after an amendment")


        with scenario("busy_text fallback and quota-out locking regressions"):
            reset(srv)
            sent0 = "2026-01-01T00:00:00Z"
            sent1 = "2026-01-01T00:10:00Z"
            asks = {"aa1": {"pastes": [
                {"agent": "ag1", "sent_at": sent0, "label": "original"},
                {"agent": "ag1", "sent_at": "2026-01-01T00:09:00Z", "label": "follow-up"}]}}
            check(srv._busy_text(asks, "ag1", sent0, "aa1|" + sent1) == (None, None),
                  "a missing exact busy_text target does not fall back to the original paste")
            seen = []
            orig_wq = srv.write_quota_out
            def watching_write(prepared=None):
                seen.append(bool(srv.lock._is_owned()))
                return orig_wq(prepared)
            srv.write_quota_out = watching_write
            parts = []

            def part():
                parts.append(list(seen))
                seen.clear()

            try:
                srv.apply_ops([{"op": "merge", "path": "meta/quota", "data": {"daily": 12}}], "test")
                part()
                srv.apply_quota({"source": "claude", "at": srv.utc_now(), "daily": 34})
                part()
                reset(srv)
                srv.QUOTA_MAX_FILE.parent.mkdir(parents=True, exist_ok=True)
                srv.QUOTA_MAX_FILE.write_text(json.dumps({"at": srv.utc_now(), "five_hour": {"pct": 55}}), encoding="utf-8")
                srv._quota_seen[0] = None
                srv.check_quota_file()
                part()
                reset(srv)
                inbox_file(srv, "p10-lock.txt", 'ask aa9 "Inbox"\nend\n', 2)
                srv._inbox_one(srv.INBOX / "p10-lock.txt")
                part()
                reset(srv)
                cmd(srv, 'agent ag1 "S" group=code\nask aa1 "T" when=now\npaste aa1 ag1 "Task" signal=sigp <<<\nrun\n>>>\n'
                         'ask aa2 "Dep" after=aa1:signal\nend\n')
                page_sent(srv, "aa1", 0)
                seen.clear()
                signal(srv, "sigp-20261121-1300.md", "STATUS: DONE\n", time.time())
                srv.check_paste_signals(srv.outbox_files())
                part()
            finally:
                srv.write_quota_out = orig_wq
            check(len(parts) == 5 and all(x and not any(x) for x in parts),
                  "network quota file writes run after the state lock, including external RLock callers: %r" % (parts,))

        with scenario("older digest and quota snapshots do not overwrite newer writes"):
            reset(srv)

            def snapshot(text, pct):
                with srv.lock:
                    srv.state["docs"] = {
                        "meta": {"quota": {"daily": pct}},
                        "log": {"l1": {"ts": "2026-01-01T00:00:00Z", "text": text, "tone": "info"}},
                    }
                    srv.state["version"] += 1
                    return srv.prepare_digest_locked()

            old_job = snapshot("older snapshot", 10)
            new_job = snapshot("newer snapshot", 20)
            old_started, new_done = threading.Event(), threading.Event()
            thread_errors = []
            orig_wd = srv.write_digest

            def controlled_write(prepared=None):
                if prepared is old_job:
                    old_started.set()
                    new_done.wait(2)
                return orig_wd(prepared)

            def write_job(job, mark_done=False):
                try:
                    srv.write_digest(job)
                except Exception as e:  # noqa: BLE001
                    thread_errors.append(e)
                finally:
                    if mark_done:
                        new_done.set()

            srv.write_digest = controlled_write
            try:
                old_thread = threading.Thread(target=write_job, args=(old_job,))
                old_thread.start()
                check(old_started.wait(2), "the older snapshot write is waiting for the newer one")
                new_thread = threading.Thread(target=write_job, args=(new_job, True))
                new_thread.start()
                new_thread.join(2)
                old_thread.join(2)
            finally:
                srv.write_digest = orig_wd
            check(not thread_errors and not new_thread.is_alive() and not old_thread.is_alive(),
                  "the controlled out-of-order digest writes finished: %r" % (thread_errors,))
            d = digest(srv)
            check("newer snapshot" in d and "older snapshot" not in d,
                  "an older digest snapshot does not overwrite a newer one: %r" % (d[:240],))
            out = json.loads(srv.quota_out_file().read_text(encoding="utf-8"))
            check((out.get("devin", {}).get("day") or {}).get("pct") == 20,
                  "an older quota snapshot does not overwrite a newer one: %r" % (out.get("devin"),))
            reset(srv)

        with scenario("a digest build error does not escape apply_ops"):
            reset(srv)
            orig_build = srv.build_digest

            def broken_build(*args):
                raise RuntimeError("boom")

            r = None
            srv.build_digest = broken_build
            try:
                r = srv.apply_ops([{"op": "merge", "path": "meta/quota", "data": {"daily": 44}}], "test")
            finally:
                srv.build_digest = orig_build
            check(bool(r), "apply_ops returns when digest construction fails")
            d = digest(srv)
            check("ERROR" in d and "boom" in d, "the digest keeps an error line after a build failure: %r" % (d[:160],))
            reset(srv)

        with scenario("expect= and the expect command set the no-signal horizon"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nbusy ag1 "manual pass" signal=sig-exp expect=1.5\nend\n')
            check(doc(srv, "agents", "ag1").get("expect_h") == 1.5, "busy expect=1.5 lands on the session")
            a0 = dict(doc(srv, "agents", "ag1"))
            cmd(srv, 'expect ag1 8\nend\n')
            a = doc(srv, "agents", "ag1")
            check(a.get("expect_h") == 8.0 and a.get("signal") == a0.get("signal") and a.get("since") == a0.get("since"),
                  "expect changes only the horizon: %r" % a)
            srv.apply_ops([{"op": "update", "path": "agents/ag1", "ifVersion": a["_v"],
                            "data": {"since": srv.iso_from_ts(time.time() - 4 * 3600)}}], "test")
            d = srv.build_digest(srv.state["docs"], srv.state["version"], [], time.time())
            check("no signal for 4 h" not in d, "an 8 h horizon holds back the 4 h no-signal warning")
            cmd(srv, 'expect ag1 2\nend\n')
            d = srv.build_digest(srv.state["docs"], srv.state["version"], [], time.time())
            check("no signal for 4 h" in d, "a 2 h horizon lets the 4 h no-signal warning appear")
            cmd(srv, 'expect ag1 -\nend\n')
            check(doc(srv, "agents", "ag1").get("expect_h") is None, "expect - removes the horizon")
            for bad in ("abc", "0", "100"):
                expect_err(lambda bad=bad: cmd(srv, f'expect ag1 {bad}\nend\n'), "expect", "expect %s is refused" % bad)
            cmd(srv, 'wait ag1 "held" blocked="owner input"\nend\n')
            expect_err(lambda: cmd(srv, 'expect ag1 5\nend\n'), "not working", "expect on a non-working session is refused")

        with scenario("brief ids by project letter do not overwrite each other in one minute"):
            reset(srv)
            cmd(srv, 'brief x "First" verdict=ready <<<\nalpha\n>>>\nbrief x "Second" verdict=ready <<<\nbeta\n>>>\nend\n')
            briefs = srv.state["docs"].get("briefs", {})
            titles = sorted(v.get("title") for v in briefs.values())
            ids = sorted(briefs)
            check(titles == ["First", "Second"] and len(ids) == 2 and ids[1] == ids[0] + "b",
                  "two briefs in one minute get suffixes: %r" % ids)
            cmd(srv, 'brief x "Third" <<<\ngamma\n>>>\nend\n')
            ids = sorted(srv.state["docs"]["briefs"])
            check(len(ids) == 3 and ids[2].endswith("c"), "the third brief gets suffix c: %r" % ids)
            cmd(srv, 'brief xb-manual "Explicit" <<<\none\n>>>\nbrief xb-manual "Explicit 2" <<<\ntwo\n>>>\nend\n')
            check(srv.state["docs"]["briefs"]["xb-manual"]["title"] == "Explicit 2", "an explicit brief id is replaced")

        with scenario("the rest of USAGE runs: wait, restore, stream, log, raw"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nwait ag1 "held" blocked="owner input"\nend\n')
            check(doc(srv, "agents", "ag1").get("state") == "waiting" and doc(srv, "agents", "ag1").get("blocked") == "owner input",
                  "wait blocked= lands on the session")
            cmd(srv, 'stream sx1 "Feature branch" status=run now="implementing" branch=feature/x dev=run:"coding"\n'
                     'log "checkpoint" tone=info\n'
                     'raw {"op":"add","collection":"log","data":{"text":"raw note","tone":"info"}}\nend\n')
            st = doc(srv, "streams", "sx1")
            check(st and st.get("status") == "run" and (st.get("stages") or {}).get("dev", {}).get("s") == "run",
                  "stream with a stage lands: %r" % st)
            check("checkpoint" in logs(srv) and "raw note" in logs(srv), "log and raw both write log entries")
            cmd(srv, 'archive ag1\nrestore ag1\nend\n')
            check(doc(srv, "agents", "ag1").get("state") == "idle" and not doc(srv, "agents", "ag1").get("archived"),
                  "archive + restore leave the session visible; archive itself resets it to idle")
            cmd(srv, 'del streams/sx1\nend\n')
            check(doc(srv, "streams", "sx1") is None, "del removes the stream")
            missing = sorted(set(srv.USAGE) - USED_COMMANDS)
            check(not missing, "every USAGE command was executed in this test file; missing: %s" % missing)

        with scenario("server.py has no duplicate module-level names or repeated dict keys"):
            dup = []
            tree = ast.parse(Path(args.server).read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Dict):
                    keys = [k.value for k in node.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)]
                    dup += sorted({k for k in keys if keys.count(k) > 1})
            check(not dup, "repeated dict keys: %r" % dup)
            check(_self_names_ok(Path(args.server)) == "", "the module-level name check passes")
            badmod = srv.OUTBOX.parent / "duplicate-module.py"
            badmod.write_text("def duplicated():" + chr(10) + "    pass" + chr(10) + chr(10) + "def duplicated():" + chr(10) + "    pass" + chr(10), encoding="utf-8")
            got = _self_names_ok(badmod)
            check("duplicated" in got, "the module-level name check catches a synthetic duplicate: %r" % got)
            badmod.write_text("value = 1" + chr(10) + "if value:" + chr(10) + "    value = 2" + chr(10), encoding="utf-8")
            got = _self_names_ok(badmod)
            check(got == "", "a conditional override after an unconditional assignment is not a duplicate: %r" % got)

        with scenario("page-driven self-update and restart are removed"):
            # Deletion test: there is no behaviour left to exercise, so this checks the absence of the mechanism
            # and the presence of the script-driven stop/start path that replaces it.
            server_text = Path(args.server).read_text(encoding="utf-8")
            page_text = (HERE / "pult" / "index.html").read_text(encoding="utf-8")
            readme_text = (HERE / "pult" / "README.md").read_text(encoding="utf-8") + "\n" \
                          + (HERE.parent / "ru" / "tools" / "pult" / "README.md").read_text(encoding="utf-8")
            ignore_text = (HERE / "pult" / ".gitignore").read_text(encoding="utf-8")
            gone_server = ["/api/restart", "_archive_self", 'ROOT / "_prev"',
                           "server-start.log", "server_stale", "restart_error", "page_rev"]
            gone_server_re = [r"\b_restart\b", r"ap\.add_argument\(\s*[\"']--check[\"']", r"\[\s*[\"']--check[\"']\s*\]"]
            gone_page = ['api("restart"', 'id="restart"', "restart_error", "server_stale", "page_rev", "upd-b"]
            check(not [x for x in gone_server if x in server_text]
                  and not [x for x in gone_server_re if re.search(x, server_text)],
                  "server.py has no page-driven restart/self-update pieces: %s" % (
                      [x for x in gone_server if x in server_text] + [x for x in gone_server_re if re.search(x, server_text)],))
            check(not [x for x in gone_page if x in page_text],
                  "index.html has no restart button, banner or self-reload pieces: %s" % [x for x in gone_page if x in page_text])
            check("server.py --check" not in readme_text and "server-start.log" not in readme_text and "_prev" not in readme_text,
                  "README files no longer describe the removed self-update mechanism")
            check("server-start.log" not in ignore_text and "_prev/" not in ignore_text,
                  ".gitignore no longer carries removed self-update artifacts")
            cmd_text = (HERE / "pult" / "restart-pult.cmd").read_text(encoding="utf-8")
            check("/api/shutdown" in cmd_text and "start-pult.cmd" in cmd_text,
                  "restart-pult.cmd still stops the board through /api/shutdown and starts it again")

        with scenario("the quota userscript parsing and posting logic"):
            if not shutil.which("node"):
                tk.skip("the quota userscript checks (node not found)")
            else:
                r = subprocess.run(["node", "test-quota-user.js"], cwd=HERE / "pult", capture_output=True,
                                   text=True, encoding="utf-8", errors="replace", timeout=60)
                tail = (r.stdout + r.stderr).strip().splitlines()[-1:] or [""]
                check(r.returncode == 0 and "tests passed" in (r.stdout + r.stderr),
                      "tools/pult/test-quota-user.js: rc=%s, %s" % (r.returncode, tail[0]))

        with scenario("quota reports: per-window freshness, validation and the agents' quota file"):
            reset(srv)
            at = srv.utc_now()
            future = srv.iso_from_ts(time.time() + 3600)
            r = srv.apply_quota({"source": "claude", "at": at, "daily": 80, "weekly": 50,
                                 "daily_resets": future, "weekly_resets": future})
            q = doc(srv, "meta", "quota-max") or {}
            check(r.get("path") == "meta/quota-max" and q.get("daily") == 80 and q.get("weekly") == 50
                  and q.get("daily_src") == "userscript" and q.get("weekly_resets") == future,
                  "a Claude report lands with per-window marks: %r" % q)
            r = srv.apply_quota({"source": "claude", "at": at, "daily": 80, "weekly": 50,
                                 "daily_resets": future, "weekly_resets": future})
            check(r.get("skipped") == "unchanged", "the same report is skipped as unchanged: %r" % r)
            reset(srv)
            base = time.time()
            srv.apply_quota({"source": "claude", "at": srv.iso_from_ts(base - 100), "daily": 80, "weekly": 50})
            q = doc(srv, "meta", "quota-max")
            srv.apply_ops([{"op": "merge", "path": "meta/quota-max",
                            "data": {"weekly_at": srv.iso_from_ts(base - 10)}}], "test")   # the week is newer than the report below, the day is older
            r = srv.apply_quota({"source": "claude", "at": srv.iso_from_ts(base - 50), "daily": 20, "weekly": 10})
            q = doc(srv, "meta", "quota-max") or {}
            check(q.get("daily") == 20 and q.get("weekly") == 50,
                  "freshness is per window — the newer week is not overwritten: %r" % q)
            r = srv.apply_quota({"source": "claude", "at": srv.iso_from_ts(base - 5000), "daily": 1, "weekly": 1})
            q = doc(srv, "meta", "quota-max") or {}
            check(q.get("daily") == 20 and q.get("weekly") == 50 and r.get("skipped") == "a newer record exists",
                  "an older report changes neither window: %r %r" % (r, q))
            check(q.get("daily") == 20, "precondition for the null-delete check: the daily window is present")
            r = srv.apply_quota({"source": "claude", "at": srv.utc_now(), "daily": None, "weekly": 50})
            q = doc(srv, "meta", "quota-max") or {}
            check("daily" not in q and "daily_resets" not in q,
                  "null deletes its window and that window's reset: %r" % q)
            srv.apply_quota({"source": "claude", "at": srv.utc_now(), "daily": 80, "weekly": 50,
                             "daily_resets": future, "weekly_resets": future})
            expect_err(lambda: srv.apply_quota({"source": "claude", "at": srv.utc_now(), "daily": 101, "weekly": 50}),
                       "0-100", "a percent outside 0–100 is refused")
            expect_err(lambda: srv.apply_quota({"source": "devin", "at": srv.utc_now(), "daily": 20}),
                       "required", "a Devin report without both windows is refused")
            r = srv.apply_quota({"source": "claude", "at": srv.utc_now(), "login": False})
            q = doc(srv, "meta", "quota-max") or {}
            check(q.get("login") is False and q.get("login_reason") == "sign-in page — not signed in",
                  "login:false is stored with the server's fixed reason: %r" % q)
            srv.write_quota_out()
            out = json.loads(srv.quota_out_file().read_text(encoding="utf-8"))
            check((out.get("claude", {}).get("five_hour") or {}).get("pct") == 80
                  and set(out.get("claude", {})) <= {"five_hour", "week", "fable_week"},
                  "the agents' quota file carries only whitelisted windows: %r" % out.get("claude"))

        with scenario("the Claude status-line file lands in quota-max without trampling manual windows"):
            reset(srv)
            srv.QUOTA_MAX_FILE.parent.mkdir(parents=True, exist_ok=True)
            base = time.time()
            reset_at = srv.iso_from_ts(base + 7200)

            def write_max(obj):
                srv.QUOTA_MAX_FILE.write_text(json.dumps(obj), encoding="utf-8")
                srv._quota_seen[0] = None
                srv.check_quota_file()

            write_max({"at": srv.iso_from_ts(base), "five_hour": {"pct": 33, "resets_at": reset_at},
                       "seven_day": {"pct": 44, "resets_at": reset_at}})
            q = doc(srv, "meta", "quota-max") or {}
            check(q.get("daily") == 33 and q.get("weekly") == 44 and q.get("daily_src") == "statusline"
                  and q.get("daily_resets") == reset_at,
                  "the first max.json import lands with windows, resets and source: %r" % q)

            srv.QUOTA_MAX_FILE.write_text("{not json", encoding="utf-8")
            srv._quota_seen[0] = None
            srv.check_quota_file()
            check((doc(srv, "meta", "quota-max") or {}).get("daily") == 33,
                  "a malformed max.json is ignored without erasing the last good values")
            original_apply = srv.apply_ops
            def failing_apply(*args, **kwargs):
                raise OSError("simulated state write failure")
            srv.apply_ops = failing_apply
            failed = {"at": srv.iso_from_ts(base + 5), "five_hour": {"pct": 34, "resets_at": reset_at},
                      "seven_day": {"pct": 44, "resets_at": reset_at}}
            expect_err(lambda: write_max(failed), "simulated state write failure",
                       "a failed quota-file write is not swallowed")
            srv.apply_ops = original_apply
            srv.check_quota_file()       # no rewrite and no _quota_seen reset: the failed write itself must leave the file eligible
            check((doc(srv, "meta", "quota-max") or {}).get("daily") == 34,
                  "the same max.json is retried after a failed write")

            srv.apply_ops([{"op": "merge", "path": "meta/quota-max",
                            "data": {"daily": 55, "daily_src": "manual", "daily_at": srv.utc_now()}}], "test")
            srv._quota_prev[0] = None          # as after a server restart: the first file read must not erase manual input
            write_max({"at": srv.iso_from_ts(base + 10), "five_hour": {"pct": 60, "resets_at": reset_at},
                       "seven_day": {"pct": 44, "resets_at": reset_at}})
            q = doc(srv, "meta", "quota-max") or {}
            check(q.get("daily") == 55 and q.get("daily_src") == "manual",
                  "the first status-line read after a restart preserves a manual value: %r" % q)
            write_max({"at": srv.iso_from_ts(base + 20), "five_hour": {"pct": 61},
                       "seven_day": {"pct": 44, "resets_at": reset_at}})
            q = doc(srv, "meta", "quota-max") or {}
            check(q.get("daily") == 61 and q.get("daily_src") == "statusline" and "daily_resets" not in q,
                  "a real change in max.json replaces the manual value and deletes a missing reset: %r" % q)
            reset(srv)
            now_ts = time.time()
            srv.apply_ops([{"op": "merge", "path": "meta/quota-max", "data": {
                            "daily": 90, "daily_at": srv.iso_from_ts(now_ts), "daily_src": "userscript",
                            "weekly": 10, "weekly_at": srv.iso_from_ts(now_ts - 3600), "weekly_src": "userscript"}}], "test")
            write_max({"at": srv.iso_from_ts(now_ts - 60), "five_hour": {"pct": 20, "resets_at": reset_at},
                       "seven_day": {"pct": 30, "resets_at": reset_at}})
            q = doc(srv, "meta", "quota-max") or {}
            check(q.get("daily") == 90 and q.get("weekly") == 30 and q.get("weekly_src") == "statusline",
                  "max.json freshness is per window — the newer day survives while the older week updates: %r" % q)

            future_at = srv.iso_from_ts(time.time() + 3600)
            write_max({"at": future_at, "five_hour": {"pct": 62}, "seven_day": {"pct": 45, "resets_at": reset_at}})
            q = doc(srv, "meta", "quota-max") or {}
            daily_ts = srv.parse_iso(q.get("daily_at")) or 0
            check(q.get("daily") == 62 and daily_ts <= time.time() + 1,
                  "a future max.json timestamp is clamped to server time: %r" % q)

        with scenario("a full Claude window pauses the no-signal flag until its reset"):
            reset(srv)
            cmd(srv, 'agent ag1 "S" group=code\nbusy ag1 "long pass" signal=sig-limit\nend\n')
            a = doc(srv, "agents", "ag1")
            srv.apply_ops([{"op": "update", "path": "agents/ag1", "ifVersion": a["_v"],
                            "data": {"since": srv.iso_from_ts(time.time() - 4 * 3600)}}], "test")
            srv.apply_quota({"source": "claude", "at": srv.utc_now(), "daily": 100, "weekly": 20,
                             "daily_resets": srv.iso_from_ts(time.time() + 3600)})
            d = srv.build_digest(srv.state["docs"], srv.state["version"], [], time.time())
            check("Claude limit" in d and "no signal for 4 h" not in d,
                  "a 100%% window with a future reset explains the wait: %r" % [x for x in d.splitlines() if "Claude limit" in x or "no signal" in x])
            srv.apply_quota({"source": "claude", "at": srv.utc_now(), "daily": 99, "weekly": 20,
                             "daily_resets": srv.iso_from_ts(time.time() + 3600)})
            d = srv.build_digest(srv.state["docs"], srv.state["version"], [], time.time())
            check("Claude limit" not in d and "no signal for 4 h" in d,
                  "at 99%% the usual no-signal flag returns")

        with scenario("a paused project still satisfies dependency logic in the digest"):
            reset(srv)
            now = time.time()
            docs = {"meta": {"board": {"paused": {"x": "2026-01-01T00:00:00Z"},
                                       "projects": {"x": {"name": "X", "coord": "xco"}, "a": {"name": "A", "coord": "aco"}}}},
                    "asks": {"xx1": {"title": "Hidden", "done": True, "created_at": "2026-01-01T00:00:00Z"}},
                    "agents": {"ag1": {"name": "S", "state": "waiting", "after": ["xx1"], "order": 1},
                               "xg1": {"name": "XS", "state": "waiting", "after": ["xx1"], "order": 2}},
                    "streams": {"xs1": {"name": "Hidden branch", "status": "run", "order": 1},
                                "as1": {"name": "Visible branch", "status": "run", "order": 2}},
                    "briefs": {"xb1": {"title": "Hidden brief", "ts": "2026-01-01T00:00:00Z"},
                               "ab1": {"title": "Visible brief", "ts": "2026-01-01T01:00:00Z"}}}
            coord = [{"project": "xco", "mark": "20260101-0000", "files": 1, "count": 1, "unread": ["x.md"]},
                     {"project": "aco", "mark": "20260101-0000", "files": 1, "count": 1, "unread": ["a.md"]}]
            d = srv.build_digest(docs, 1, [], now, coord=coord)
            check("condition met" in d and "xx1 is not on the board" not in d,
                  "a paused dependency is hidden but still evaluated: %r" % [ln for ln in d.splitlines() if "ag1" in ln or "condition" in ln])
            check("xs1" not in d and "xb1" not in d and "xco" not in d
                  and "as1" in d and "ab1" in d and "aco" in d,
                  "paused branches, briefs and mail stay out while visible projects remain")
            check("Hidden" not in d and "xg1" not in d,
                  "the paused project's card and session rows stay out of the digest")

        with scenario("rules.md versions and coordinator marks are scanned without project names in code"):
            reset(srv)
            coord = srv.OUTBOX.parent / "coord"
            srv.COORD = coord
            for prj in ("alpha", "beta"):
                (coord / ("to-" + prj)).mkdir(parents=True)
            (coord / "status").mkdir()
            (coord / "status" / "alpha.md").write_text("Read until: 20261124-1900\nRules: v2\n", encoding="utf-8")
            (coord / "status" / "beta.md").write_text("Read until: 20261124-1900\nRules: twelve items\n", encoding="utf-8")
            lst = srv.scan_coord()
            check(all(c["rules_ver"] is None for c in lst), "without rules.md there is no version")
            (coord / "rules.md").write_text("# Live rules\n\nVersion: 2\n", encoding="utf-8")
            lst = {c["project"]: c for c in srv.scan_coord()}
            check(lst["alpha"]["rules"] == 2 and lst["beta"]["rules_bad"], "read and malformed marks are told apart")
            d = srv.build_digest(srv.state["docs"], srv.state["version"], [], time.time(), None, list(lst.values()))
            check("Rules (coord/rules.md): v2" in d and "unreadable mark: beta" in d,
                  "the digest names the malformed mark in English: %r" % [x for x in d.splitlines() if "Rules" in x])

        with scenario("the page hint and the README say what the pult does"):
            page = (HERE / "pult" / "index.html").read_text(encoding="utf-8")
            check('A "now" card whose texts wait unsent' in page and "in the quota cards at the top" in page,
                  "the hint: \"! not sent\" is for \"now\" cards; the quota cards at the top")
            check("devin" + chr(92) + "outbox" not in page, "the signals card does not hardcode an installation folder")
            check("Н10" not in page and "Н9" not in page and "ревью пачки" not in page and "исследование 24.11" not in page, "the page carries no internal review references")
            check('logOp("Sent: " + agentName(p.agent)' not in page, "the page leaves the exact follow-up/amendment journal row to the server")
            check('document.title = t("x_title")' in page and 'aria-label", t("x_hq_aria")' in page,
                  "the title and quota aria-label come from the dictionaries")
            check('syncQuotaVersions();\n      const il = s.inbox_last;' in page,
                  "quota form versions refresh on every state poll before a selection can defer rendering")
            check('st.signals.slice(0, 10)' in page and 'The last 10 files' in page,
                  "the signals card shows the same ten files its hint promises")
            en = (HERE / "pult" / "README.md").read_text(encoding="utf-8")
            ru = (HERE.parent / "ru" / "tools" / "pult" / "README.md").read_text(encoding="utf-8")
            check("The page cannot see the archive" not in en and "Страница архив не видит" not in ru
                  and "48 h" in en and "48 ч" in ru and "rate_limits" in en and "rate_limits" in ru,
                  "README en/ru: the archive rule is one, the 48-hour trim, where the Claude limits come from")
            check("NTP" in en and "NTP" in ru and "open cards" in en and "открытых карточек" in ru
                  and "3–12" not in en and "3–12" not in ru and "0.1–0.3" not in en and "0,1–0,3" not in ru,
                  "README en/ru: the clocks must agree for signals (NTP); the digest grows with the open cards")
            check('"Did it" at the bottom marks the whole card' in page
                  and 'кнопка «Сделал» внизу отмечает всю карту' in page,
                  "the page help names the card-wide button as on the button itself")
            check('the general "Did it" button at the bottom' in en and 'общая кнопка «Сделал» внизу' in ru
                  and 'general "All done" button' not in en and 'кнопка «Всё сделано»' not in ru,
                  "README en/ru name the card-wide button as on the button itself")
            check('standalone usage tab it reloads itself' in en and 'visible or touched usage tab' in en
                  and 'отдельной вкладке лимитов, которую перезагружает сам' in ru and 'видимой или тронутой вкладки' in ru,
                  "README en/ru qualify when userscript quota reports outrank manual values")
            check('the ⧉ mark copies the full path. On macOS, a folder click reveals it in Finder instead of opening it.</li>' in page
                  and '"h014": "Paths in texts (underlined with dots) open on click; the ⧉ mark copies the full path. On macOS, a folder click reveals it in Finder instead of opening it.",' in page
                  and '"h014": "Пути в текстах (подчеркнуты точками) открываются по клику; знак ⧉ копирует полный путь. На macOS щелчок по папке выделяет её в Finder, а не открывает.",' in page,
                  "the rendered static help and both h014 dictionaries warn that macOS reveals folders in Finder")
            check('if (inflight) { if (force) refreshAgain = true; return; }' in page
                  and 'if (refreshAgain) { refreshAgain = false; refresh(true); }' in page,
                  "a forced redraw requested during another refresh is queued rather than dropped")
            check('On macOS, clicking a folder reveals it in Finder rather than opening it' in en
                  and 'На macOS щелчок по папке выделяет её в Finder, а не открывает' in ru,
                  "README en/ru warn that macOS reveals folders in Finder")

        with scenario("quota labels carry no plan names"):
            page_text = (HERE / "pult" / "index.html").read_text(encoding="utf-8")
            static = re.sub(r"<script\b.*?</script>", "", page_text, flags=re.S | re.I)
            static = re.sub(r"<style\b.*?</style>", "", static, flags=re.S | re.I)
            static = re.sub(r"/\*.*?\*/", "", static, flags=re.S)
            a = page_text.index("  const I18N = ") + len("  const I18N = ")
            b = page_text.index("  let lang = ", a)
            cats = json.loads(page_text[a:b].strip().rstrip(";"))

            def strings(x):
                if isinstance(x, str):
                    return [x]
                if isinstance(x, list):
                    return [y for y in x if isinstance(y, str)]
                if isinstance(x, dict):
                    out = []
                    for v in x.values():
                        out.extend(strings(v))
                    return out
                return []

            visible = [static] + strings(cats.get("en", {})) + strings(cats.get("ru", {}))
            bad_re = re.compile(r"Claude Max|Devin Pro|Max 5x|Max 20x|Ultra")

            def hits(xs):
                out = []
                for x in xs:
                    m = bad_re.search(x)
                    if m:
                        out.append(x[max(0, m.start() - 50):m.end() + 50])
                return out

            check(not hits(visible), "visible page strings en/ru have no tariff names: %s" % hits(visible)[:4])
            check(not bad_re.search(page_text), "the page source, including rendered literals, has no tariff names")
            check(page_text.count('<div class="qh">Claude</div>') == 1 and page_text.count('<div class="qh">Devin</div>') == 1,
                  "the quota card groups are named Claude and Devin")
            groups = re.findall(r'group\("([^"]+)",\s*(mx|oq)\s*,', page_text)
            check(groups == [("Claude", "mx"), ("Devin", "oq")],
                  "the header quota groups are exactly Claude and Devin: %s" % (groups,))
            server_text = Path(args.server).read_text(encoding="utf-8")
            check(not bad_re.search(server_text), "the server source, including digest construction, has no tariff names")
            bad_labels = {k: v for k, v in srv.L.items() if bad_re.search(v)}
            check(not bad_labels, "the digest labels have no tariff names: %s" % bad_labels)
            check(srv.L.get("d_max") == "Claude" and srv.L.get("d_gem") == "Devin",
                  "the digest quota labels are Claude and Devin: %r/%r" % (srv.L.get("d_max"), srv.L.get("d_gem")))
            reset(srv)
            srv.apply_quota({"source": "devin", "at": srv.utc_now(), "daily": 20, "weekly": 30})
            srv.apply_quota({"source": "claude", "at": srv.utc_now(), "daily": 40, "weekly": 50})
            d = srv.build_digest(srv.state["docs"], srv.state["version"], [], time.time())
            quota_lines = [x for x in d.splitlines() if x.startswith(srv.L["d_quotas"] + ":")]
            check(quota_lines and not bad_re.search(quota_lines[0])
                  and "Devin:" in quota_lines[0] and "Claude:" in quota_lines[0],
                  "the built digest names the quota groups Claude and Devin without tariff names: %r" % (quota_lines[:1],))

        with scenario("the whole page script parses; the session lock mirror exists"):
            if not shutil.which("node"):
                tk.skip("the whole page script parses under node (node not found)")
            else:
                page = (HERE / "pult" / "index.html").read_text(encoding="utf-8")
                start = page.rfind("<script>") + len("<script>")
                end = page.rfind("</script>")
                fd, jspath = tempfile.mkstemp(prefix="pult-page-full-", suffix=".js")
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as f:
                        f.write(page[start:end])
                    r = subprocess.run(["node", "--check", jspath], capture_output=True, text=True,
                                       encoding="utf-8", errors="replace", timeout=30)
                finally:
                    Path(jspath).unlink(missing_ok=True)
                check(r.returncode == 0, "the whole page script parses under node: %s" % ((r.stderr or r.stdout).strip()[-240:],))
            res = run_page(["isArchived", "afterList", "afterState", "askKey", "keyCmp", "keyLess", "queueView", "queueBlock", "agentLock"], """
st.agents.splice(0, st.agents.length, { id: "ag1", state: "waiting" });
const out = [];
const shape = (lk) => lk ? [!!lk.met, !!lk.fail, lk.why || ""] : null;
out.push(shape(agentLock({ id: "ag1", state: "waiting", blocked: "owner input" })));
out.push(shape(agentLock({ id: "ag1", state: "waiting", after: ["zz9"] })));
out.push(shape(agentLock({ id: "ag1", state: "waiting" })));
st.asks.splice(0, st.asks.length, { id: "aa1", created_at: "2026-01-01T00:00:00Z", after: ["zz9"], pastes: [{ agent: "ag1", label: "T" }] });
out.push(shape(agentLock({ id: "ag1", state: "waiting" })));
console.log(JSON.stringify(out));
""", {})
            want = [[False, False, "owner input"], [False, True, "zz9 is not on the board — condition not met"], None,
                    [False, False, "aa1: zz9 is not on the board — condition not met"]]
            if res is None:
                tk.skip("agentLock page mirror under node (node not found)")
            else:
                check(res == want, "agentLock on the page mirrors the server cases: %r" % (res,))

        with scenario("the page writes one-shot Done and manual Archive like the server"):
            res = run_page(["doneAgent", "archiveAgent"], """
const out = [];
const btn = { disabled: false };
await doneAgent({ id: "ag1", name: "S", state: "busy", autoarchive: true, _v: 2 }, btn);
out.push(sent);
await archiveAgent({ id: "ag1", name: "S", state: "idle", done_at: "2026-01-01T00:00:00Z", signal: "sig", since: "t", _v: 3 }, true, btn);
out.push(sent);
console.log(JSON.stringify(out));
""", {})
            if res is None:
                tk.skip("one-shot Done/manual Archive page writes under node (node not found)")
            else:
                delmark = {"__delete__": True}
                ok = isinstance(res, list) and len(res) == 2
                done_data = res[0][0]["data"] if ok else {}
                arch_data = res[1][0]["data"] if ok else {}
                check(ok and done_data.get("state") == "idle" and done_data.get("archived") is True
                      and done_data.get("done_at") and done_data.get("autoarchive") == delmark,
                      "Done on a one-shot session archives it: %r" % (res,))
                check(ok and arch_data.get("archived") is True
                      and arch_data.get("done_at") == delmark and arch_data.get("signal") == delmark
                      and arch_data.get("since") == delmark and arch_data.get("autoarchive") == delmark,
                      "manual Archive clears completion/signal fields: %r" % (res,))

        with scenario("open path checks: containment, extensions and Windows syntax"):
            inside = srv.OUTBOX / "note.md"
            inside.write_text("x", encoding="utf-8")
            rp, why = srv.open_check(str(inside))
            check(rp == inside.resolve() and why == "", "a safe file inside the signal folder can open: %r %r" % (rp, why))
            exe = srv.OUTBOX / "evil.exe"
            exe.write_text("x", encoding="utf-8")
            rp, why = srv.open_check(str(exe))
            check(rp is None and "cannot be opened" in why, "an executable extension is refused: %r" % why)
            outside = srv.OUTBOX.parent / "outside.md"
            outside.write_text("x", encoding="utf-8")
            rp, why = srv.open_check(str(outside))
            check(rp is None and why == "outside the dashboard workspace", "a path outside the workspace is refused: %r" % why)
            rp, why = srv.open_check(str(inside.parent / "missing.md"))
            check(rp is None and why == "no such file or folder", "a missing path is refused before launch")
            real_methods = {}
            def fs_bomb(self, *args, **kwargs):
                raise AssertionError("filesystem touched before the network-path root check")
            try:
                for meth in ("resolve", "exists", "stat", "is_dir", "is_file"):
                    real_methods[meth] = getattr(srv.Path, meth)
                    setattr(srv.Path, meth, fs_bomb)
                for raw in (r"\\203.0.113.1\share\a.md", r"//203.0.113.1/share/a.md",
                            r"smb://203.0.113.1/share/a.md", r"smb:203.0.113.1/share/a.md", r"\\?\D:\outside\a.md"):
                    rp, why = srv.open_check(raw)
                    check(rp is None and "outside the dashboard workspace" in why and ("network" in why or "device" in why),
                          "a network/device path outside the roots is refused before any filesystem call: %r → %r" % (raw, why))
            finally:
                for meth, fn in real_methods.items():
                    setattr(srv.Path, meth, fn)

            real_path_cls = srv.Path
            real_workdir = srv.WORKDIR
            real_dry = os.environ.get("PULT_OPEN_DRY")
            files = {"//host/share/dir/file.md"}
            dirs = {"//", "//host", "//host/share", "//host/share/dir"}

            def unc_resolve(norm):
                parts = norm.split("/")
                if len(parts) < 4:
                    return norm
                root, tail = parts[:4], []
                for seg in parts[4:]:
                    if not seg or seg == ".":
                        continue
                    if seg == "..":
                        if tail:
                            tail.pop()
                    else:
                        tail.append(seg)
                return "/".join(root + tail) if tail else "//" + root[2] + "/" + root[3]

            def fake_parent(norm):
                if norm == "//":
                    return ""
                pos = norm.rfind("/")
                return "//" if pos <= 1 else norm[:pos]

            class FakePath:
                def __init__(self, raw):
                    self.norm = srv._open_norm_text(str(raw))
                def __str__(self):
                    return self.norm
                def __repr__(self):
                    return "FakePath(%r)" % self.norm
                def __eq__(self, other):
                    return isinstance(other, FakePath) and self.norm == other.norm
                def is_absolute(self):
                    return self.norm.startswith("//")
                def resolve(self, strict=False):
                    resolved = FakePath(unc_resolve(self.norm))
                    if strict and resolved.norm not in files and resolved.norm not in dirs:
                        raise OSError("missing")
                    return resolved
                @property
                def parents(self):
                    out, cur = [], fake_parent(self.norm)
                    while cur:
                        out.append(FakePath(cur))
                        cur = fake_parent(cur)
                    return out
                def is_dir(self):
                    return self.norm in dirs
                def is_file(self):
                    return self.norm in files
                @property
                def suffix(self):
                    leaf = self.norm.rsplit("/", 1)[-1]
                    dot = leaf.rfind(".")
                    return leaf[dot:] if dot >= 0 else ""

            try:
                srv.Path = FakePath
                srv.WORKDIR = r"\\HOST\share"
                os.environ["PULT_OPEN_DRY"] = "1"
                for raw in (r"\\host\share\dir\file.md", r"//HOST/share/dir/file.md",
                            r"smb://host/share/dir/file.md", r"smb:host/share/dir/file.md"):
                    rp, why = srv.open_check(raw)
                    check(rp is not None and why == "", "a file inside a share root can open in dry-run mode: %r → %r" % (raw, why))
                    if rp is not None:
                        srv.open_launch(rp)
                rp, why = srv.open_check("//host/share/work/../..")
                check(rp is not None and why == "" and str(rp) == "//host/share",
                      "dot-dot segments inside a share root resolve without leaving the workspace: %r → %r" % (rp, why))
            finally:
                srv.Path = real_path_cls
                srv.WORKDIR = real_workdir
                if real_dry is None:
                    os.environ.pop("PULT_OPEN_DRY", None)
                else:
                    os.environ["PULT_OPEN_DRY"] = real_dry
            if os.name == "nt":
                rp, why = srv.open_check(str(inside) + ":stream")
                check(rp is None and "cannot be opened" in why, "an NTFS alternate-stream spelling is refused")
                rp, why = srv.open_check(str(srv.OUTBOX) + os.sep + "trailing." + os.sep + "file.md")
                check(rp is None and "cannot be opened" in why, "a trailing-dot Windows segment is refused")
            link = srv.OUTBOX / "link.md"
            try:
                os.symlink(str(outside), str(link))
            except (OSError, NotImplementedError):
                pass
            else:
                rp, why = srv.open_check(str(link))
                check(rp is None and why == "outside the dashboard workspace", "a symlink cannot escape the workspace: %r" % why)
            rp, why = srv.open_check(str(inside))
            check(rp is not None and why == "", "the launch re-check starts from a valid file")
            real_dry = os.environ.get("PULT_OPEN_DRY")
            os.environ["PULT_OPEN_DRY"] = "1"
            try:
                inside.unlink()
                expect_err(lambda: srv.open_launch(rp), "path changed before launch",
                           "a file swapped away after open_check is not launched")
            finally:
                if real_dry is None:
                    os.environ.pop("PULT_OPEN_DRY", None)
                else:
                    os.environ["PULT_OPEN_DRY"] = real_dry
                inside.write_text("x", encoding="utf-8")

        with scenario("macOS open reveals folders instead of launching packages"):
            appdir = srv.OUTBOX / "X.app"
            appdir.mkdir(exist_ok=True)
            note = srv.OUTBOX / "mac-note.md"
            note.write_text("x", encoding="utf-8")
            calls = []
            real_platform = srv.sys.platform
            real_popen = srv.subprocess.Popen
            real_dry = os.environ.get("PULT_OPEN_DRY")
            def fake_popen(cmd, **kwargs):
                calls.append((cmd, kwargs))
                return object()
            try:
                srv.sys.platform = "darwin"
                srv.subprocess.Popen = fake_popen
                os.environ.pop("PULT_OPEN_DRY", None)
                srv.open_launch(appdir.resolve())
                srv.open_launch(note.resolve())
            finally:
                srv.sys.platform = real_platform
                srv.subprocess.Popen = real_popen
                if real_dry is None:
                    os.environ.pop("PULT_OPEN_DRY", None)
                else:
                    os.environ["PULT_OPEN_DRY"] = real_dry
            check(len(calls) == 2, "the macOS dry launch captured both commands: %r" % (calls,))
            if calls:
                check(calls[0][0] == ["open", "-R", str(appdir.resolve())],
                      "on macOS a folder — including X.app — is revealed in Finder, not launched: %r" % (calls[0][0],))
            if len(calls) > 1:
                check(calls[1][0] == ["open", str(note.resolve())],
                      "on macOS a safe file still opens in the associated program: %r" % (calls[1][0],))

        with scenario("the harness: reset() only inside the temp folder; run_page names a failed page check"):
            guard = Path(tempfile.mkdtemp(prefix="pult-guard-"))
            outside = Path(tempfile.mkdtemp(prefix="pult-outside-"))
            try:
                code = ("import sys, importlib.util\n"
                        "sys.path.insert(0, %r)\n"
                        "spec = importlib.util.spec_from_file_location('tp', %r)\n"
                        "tp = importlib.util.module_from_spec(spec)\n"
                        "spec.loader.exec_module(tp)\n"
                        "srv = tp.load_server(tp.Path(%r).resolve())\n"
                        "tp.aim(srv, tp.Path(%r))\n"
                        "srv.OUTBOX = tp.Path(%r)\n"   # a real folder outside the suite's temp root — the commonpath check itself
                        "tp.reset(srv)\n" % (str(HERE), str(HERE / "test-pult.py"),
                                             str(HERE / "pult" / "server.py"), str(guard), str(outside)))
                r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=60)
            finally:
                tk.rmtree(guard)
                tk.rmtree(outside)
            check(r.returncode != 0 and "not inside the test temp folder" in r.stdout,
                  "reset() with srv.OUTBOX outside the temp folder: FAIL + exit — rc=%s, %r"
                  % (r.returncode, (r.stdout.strip() or r.stderr.strip())[-160:]))
            if not shutil.which("node"):
                tk.skip("run_page names the page checks on a node failure (node not found)")
            else:
                bad = run_page(["afterList"], "process.exit(3);", {})
                check(isinstance(bad, str) and "rc=3" in bad and "afterList" in bad,
                      "run_page reports a node failure with the page check names: %r" % bad)
                bad = run_page(["afterList"], "console.log('junk');", {})
                check(isinstance(bad, str) and "afterList" in bad and "junk" in bad,
                      "…and on output that does not parse: %r" % bad)

    finally:
        tk.rmtree(tmp)
    print()
    return tk.summary()


if __name__ == "__main__":
    sys.exit(main())
