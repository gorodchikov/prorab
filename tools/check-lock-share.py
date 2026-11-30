#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check-lock-share — does a lock folder on a network share (SMB) keep its promise: exactly one winner?

    python tools/check-lock-share.py --dir \\\\server\\share\\agents\\locks\\_check [--procs 6] [--rounds 40]
    python tools/check-lock-share.py --dir <folder> --tag T --machines 2 --start-at 14:05:00     # the same line on two machines
    python tools/check-lock-share.py --clean T --dir <folder>                                     # after a two-machine run

Why: tests-lock.ps1 takes the lock with CreateDirectoryW ("atomic, also over SMB"). On a local disk that is certain; over SMB it
depends on the server and the client's cache, so the claim is checked once on YOUR setup (docs/10-reference-setup.md).

Phase A — a race of the bare mechanism: --procs processes call mkdir on the same new folder at the same moment, --rounds times (python's
os.mkdir is CreateDirectoryW on Windows). In every round exactly one must win. With --machines 2 two machines race through the same
share (--start-at HH:MM:SS, in UTC, puts the rounds at the same moment, and --tag NAME, the same on both machines, tells the result files apart — both are required with --machines 2; each machine writes race-<tag>.<host>.json, the verdict merges them).
The check also counts the rounds that were a real race (the mkdir calls of two racers overlapped in time, within 2 ms; with --machines 2 —
racers of different machines) and warns when there were few: a PASS in which nobody raced proves nothing. Only a two-machine run checks the real case — processes
of one machine go through the same SMB client. The clocks of the machines must agree to within a few ms (time sync, NTP / w32tm /resync):
otherwise the machines never meet in a round. Each machine measures its clock against the share's own time (the modification time the
server gives a file it has just written), the times are put on that clock before they are compared, and a difference above 50 ms or a
machine that won none (or all) of the rounds is a warning (weak pass). A share that stamps files with the client's clock shows no skew:
the check then says that every offset is 0.
Phase B — the real wrapper (Windows with PowerShell; skipped otherwise or with --no-wrapper): --procs parallel tests-lock.ps1 runs, --wrapper-rounds
each, hold the same lock one after another; inside, the command takes a marker file with "create new" (it must never exist) — two runs
inside at once are a violation. Wrapper exit codes other than 0 (75 = the lock was taken away mid-run) fail the check too. With --machines 2
phase B starts on both machines at the same moment (the end of phase A + 10 s), so the runs of the two machines overlap on purpose.

Use a folder made for the check (for example <locks>\\_check), not the live lock folder: the check makes and removes its own files
(race-<tag>.*, inside-<tag>) and takes its own lock "sharecheck-<tag>", so it does not touch the real tests.lock. A tag is 1-40 letters,
digits, - or _; a start with files of the same tag left from an earlier run is refused (--clean TAG first).
Not covered: how fast a new folder becomes visible to the other machine (SMB caches directory lists for several seconds) — the wrapper
rechecks the lock every -CheckSec, so this only delays a waiter and cannot give the lock to two runs.
Exit code: 0 — passed (or the phase skipped), 1 — a violation or a failed run, 2 — bad usage or the folder is unavailable.
Standard library only, Python 3.8+. Messages are English, shared by the Russian package.
"""
import argparse
import collections
import datetime as dt
import glob
import json
import multiprocessing
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

HOST = os.environ.get("CHECK_LOCK_SHARE_HOST") or socket.gethostname()     # the variable lets the smoke test play two machines on one
HOSTF = re.sub(r"[^A-Za-z0-9_-]", "_", HOST)[:40]                           # the host name as a part of a file name
TAG_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
GAP = 0.25          # seconds between the rounds of phase A
TOL = 0.002         # two mkdir calls whose time spans come within this many seconds of each other overlap (a real race)
TOL_NOW = max(TOL, time.get_clock_info("time").resolution)    # a coarse clock (Windows: ~15 ms) cannot tell closer than its step
SKEW_WARN = 0.05    # machines whose clocks differ by more than this many seconds (by the share's file times) did not start together
BSYNC = 10.0        # phase B of the two machines starts this many seconds after the last round of phase A
MAX_AHEAD = 3600    # --start-at further than this from now is taken for a typo


def race_worker(d, tag, rounds, start, broken, q):
    """One racer: at the moment start + r*GAP try to create the folder of round r; report the rounds it won."""
    wins, errs, tries = [], [], []     # tries: per round [start, end] of this racer's mkdir call
    for r in range(rounds):
        path = os.path.join(d, "race-%s.%04d.d" % (tag, r))
        t = start + r * GAP
        while True:
            left = t - time.time()
            if left <= 0:
                break
            if left > 0.02:
                time.sleep(left - 0.01)
        t_a = time.time()
        try:
            if broken:                      # a deliberately non-atomic "check, then create" — the test of the checker itself
                if os.path.exists(path):
                    raise FileExistsError(path)
                time.sleep(0.02)
                os.makedirs(path, exist_ok=True)
            else:
                os.mkdir(path)
            wins.append(r)
        except FileExistsError:
            pass
        except OSError as e:
            errs.append([r, str(e)])
        tries.append([round(t_a, 5), round(time.time(), 5)])
    q.put([wins, errs, tries])


def share_clock(d, tag, n=7):
    """The share's clock minus ours, from the modification time the server gives a file just written: (offset, uncertainty) in seconds.
    The uncertainty is the larger of half the round trip and the spread of the samples (a coarse file clock). On a local disk the
    offset is about 0. A share that stamps files with the client's clock shows 0 too: then skew cannot be seen this way."""
    path = os.path.join(d, "probe-%s-%s.tmp" % (tag, HOSTF))
    samples, rtt = [], []
    try:
        for _ in range(n):
            t0 = time.time()
            with open(path, "w") as fh:
                fh.write("x")
            t1 = time.time()
            m = os.stat(path).st_mtime
            os.remove(path)
            samples.append(m - (t0 + t1) / 2)
            rtt.append((t1 - t0) / 2)
    finally:
        if os.path.exists(path):
            os.remove(path)
    samples.sort()
    return samples[len(samples) // 2], max(min(rtt), samples[-1] - samples[0])


def leftovers(d, tag):
    """Files of an earlier check with this tag: they would be merged into this one."""
    out = glob.glob(os.path.join(glob.escape(d), "race-%s.*" % tag))
    out += [x for x in (os.path.join(d, "inside-%s" % tag),) if os.path.exists(x)]
    return out


def start_moment(a):
    """(start timestamp, None) or (None, error text). --start-at that has passed means the same time tomorrow."""
    if not a.start_at:
        return time.time() + a.start_in, None
    try:
        hh, mm, ss = (int(x) for x in a.start_at.split(":"))
        now = dt.datetime.now(dt.timezone.utc)
        start = now.replace(hour=hh, minute=mm, second=ss, microsecond=0).timestamp()
    except ValueError:
        return None, "--start-at: HH:MM:SS (UTC) is expected"
    if start < time.time() + 2:
        start += 86400                      # a moment just after midnight, set before it
    ahead = start - time.time()
    if ahead > MAX_AHEAD:
        return None, ("--start-at %s UTC is %d min from now (UTC now: %s): more than an hour — a typo or a moment that has just passed; pick one within the hour"
                      % (a.start_at, ahead // 60, now.strftime("%H:%M:%S")))
    return start, None


def phase_a(d, a, clock=(0.0, 0.0)):
    """(exit code, start timestamp). clock: (the share's clock minus ours, uncertainty) from share_clock()."""
    ctx = multiprocessing.get_context("spawn")
    old = leftovers(d, a.tag)
    if old:
        print("files with the tag %s are in %s (%s%s): left by an earlier check — remove them once, on one machine: python tools/check-lock-share.py --clean %s --dir \"%s\"%s" %
              (a.tag, d, os.path.basename(old[0]), ", ..." if len(old) > 1 else "", a.tag, d,
               "; or the other machine's check is running right now (then do NOT clean): start both with the same --start-at, at least a minute ahead" if a.machines > 1 else ""))
        return 2, 0
    start, err = start_moment(a)
    if err:
        print(err)
        return 2, 0
    q = ctx.Queue()
    ps = [ctx.Process(target=race_worker, args=(d, a.tag, a.rounds, start, a.broken, q)) for _ in range(a.procs)]
    for p in ps:
        p.start()
    deadline = max(start, time.time()) + a.rounds * GAP + 60
    got = []
    while len(got) < len(ps):
        try:
            got.append(q.get(timeout=1))
        except queue.Empty:
            if time.time() > deadline or (not any(p.is_alive() for p in ps) and q.empty()):
                break
    if len(got) < len(ps):                  # a racer died or hangs: the check must say so, not wait for ever
        for p in ps:
            if p.is_alive():
                p.terminate()
            p.join(5)
        print("phase A: %d of %d racers answered (exit codes: %s): FAIL" % (len(got), len(ps), [p.exitcode for p in ps]))
        return 1, start
    for p in ps:
        p.join()
    wins = collections.Counter(r for w, _, _ in got for r in w)
    errs = [e for _, es, _ in got for e in es]
    won = sorted(wins.elements())
    tries = [[t[r] for _, _, t in got if r < len(t)] for r in range(a.rounds)]
    out = os.path.join(d, "race-%s.%s.json" % (a.tag, HOSTF))
    with open(out + ".tmp", "w", encoding="utf-8") as fh:        # the other machine must never read a half-written file
        json.dump({"host": HOST, "tag": a.tag, "rounds": a.rounds, "won": won, "errors": errs, "tries": tries, "clock": list(clock)}, fh)
    os.replace(out + ".tmp", out)
    print("phase A: %s raced %d process(es) over %d rounds; won here: %d round(s), errors: %d" % (HOST, a.procs, a.rounds, len(won), len(errs)))
    return 0, start


def contested(rows, cross, slack=None):
    """Rounds in which two mkdir calls (of different machines when cross) overlapped in time.
    rows: per round, a list of (start, end, host) on the share's clock; slack: host -> uncertainty of its clock offset (added for
    two different machines)."""
    slack = slack or {}

    def eps(a, b):
        return TOL_NOW + (slack.get(a[2], 0.0) + slack.get(b[2], 0.0) if a[2] != b[2] else 0.0)
    n = 0
    for row in rows:
        if any(a[0] <= b[1] + eps(a, b) and b[0] <= a[1] + eps(a, b) and (not cross or a[2] != b[2]) for i, a in enumerate(row) for b in row[i + 1:]):
            n += 1
    return n


def collect(d, tag, machines, wait):
    """Merge race-<tag>.<host>.json: in every round exactly one winner over all machines.
    Returns (problems, rounds, rounds with a real race, of them between machines, info); info: clocks {host: (offset, uncertainty)}
    and wins {host: rounds won}. Times of every machine are moved onto the share's clock before they are compared."""
    pat = os.path.join(glob.escape(d), "race-%s.*.json" % tag)
    deadline = time.time() + wait
    while len(glob.glob(pat)) < machines and time.time() < deadline:
        time.sleep(1)
    files = sorted(glob.glob(pat))
    if len(files) < machines:
        return ["waited %d s but found %d of %d result files (race-%s.*.json): the other machine did not finish, or it ran with another --tag (the tag must be the same on every machine), or both machines have the same name and wrote one file (set CHECK_LOCK_SHARE_HOST to a different name on each)" % (wait, len(files), machines, tag)], 0, 0, 0, {"clocks": {}, "wins": {}}
    data, bad = [], []
    for f in files:
        try:
            with open(f, encoding="utf-8") as fh:
                doc = json.load(fh)
            if not isinstance(doc, dict) or not all(k in doc for k in ("host", "rounds", "won", "errors")):
                raise ValueError("not a result of this check")
            data.append(doc)
        except (OSError, ValueError) as e:
            bad.append("%s cannot be read: %s" % (os.path.basename(f), e))
    if not data:
        return bad, 0, 0, 0, {"clocks": {}, "wins": {}}
    rounds = data[0]["rounds"]
    if len(files) > machines:
        bad.append("%d result files for %d machine(s): files of an earlier run with this tag?" % (len(files), machines))
    if any(x["rounds"] != rounds for x in data):
        bad.append("the machines ran different numbers of rounds")
    total = collections.Counter(r for x in data for r in x["won"])
    for r in range(rounds):
        n = total[r]
        if n == 0:
            bad.append("round %d: nobody created the folder (errors: %s)" % (r, [e for x in data for e in x["errors"] if e[0] == r][:2]))
        elif n > 1:
            bad.append("round %d: %d winners — mkdir is NOT atomic here" % (r, n))
    for x in data:
        for e in x["errors"]:
            if not any(b.startswith("round %d:" % e[0]) for b in bad):
                bad.append("%s round %d: %s" % (x["host"], e[0], e[1]))
    clocks = {x["host"]: tuple(x.get("clock") or (0.0, 0.0)) for x in data}
    rows = []
    for r in range(rounds):
        row = []
        for x in data:
            tr = x.get("tries") or []
            off = clocks[x["host"]][0]
            if r < len(tr):
                row += [(t[0] + off, t[1] + off, x["host"]) for t in tr[r]]
        rows.append(row)
    slack = {h: c[1] for h, c in clocks.items()}
    wins = {x["host"]: len(x["won"]) for x in data}
    return bad, rounds, contested(rows, False, slack), contested(rows, True, slack), {"clocks": clocks, "wins": wins}


def inside(d, hold):
    """The command run under the lock: take the marker with 'create new'; it must not exist."""
    os.makedirs(d, exist_ok=True)
    flag = os.path.join(d, "inside.flag")
    me = "%s pid %d" % (HOST, os.getpid())
    try:
        fd = os.open(flag, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        with open(os.path.join(d, "VIOLATION-%s-%d-%d.txt" % (HOSTF, os.getpid(), time.time_ns())), "w", encoding="utf-8") as fh:
            fh.write("%s found inside.flag already taken: two runs inside at once\n" % me)
        print("VIOLATION: %s found the marker taken" % me)
        return 3
    try:
        os.write(fd, me.encode("utf-8"))
        os.close(fd)
        time.sleep(hold)
    finally:
        try:
            os.remove(flag)
        except OSError:
            pass
    return 0


def phase_b(d, a, bstart):
    ps = shutil.which("powershell") or shutil.which("pwsh")
    wrapper = a.wrapper or os.path.join(os.path.dirname(os.path.abspath(__file__)), "tests-lock.ps1")
    if a.no_wrapper:
        print("phase B: skipped (--no-wrapper)")
        return 0, 0
    if os.name != "nt" or not ps:
        print("phase B: skipped (needs Windows with PowerShell)")
        return 0, 0
    if not os.path.isfile(wrapper):
        print("phase B: skipped (no wrapper at %s; --wrapper <path to tests-lock.ps1>)" % wrapper)
        return 0, 0
    inside_dir = os.path.join(d, "inside-%s" % a.tag)
    if a.machines > 1 and bstart - time.time() > 0:       # the runs of the machines overlap on purpose: the same start for all
        time.sleep(bstart - time.time())
    codes, tails = collections.Counter(), []
    mu = threading.Lock()

    def work(i):
        for k in range(a.wrapper_rounds):
            cmd = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", wrapper, "-Who", "share-check %s-%d-%d" % (HOSTF, i, k),
                   "-Lock", "sharecheck-" + a.tag, "-LockDir", d, "-CheckSec", "0.5", "--",
                   sys.executable, os.path.abspath(__file__), "--inside", inside_dir, "--hold", str(a.hold)]
            try:
                p = subprocess.run(cmd, capture_output=True, timeout=300)
                code, err = p.returncode, (p.stderr + p.stdout).decode("utf-8", "replace").strip()[-300:]
            except subprocess.TimeoutExpired:
                code, err = "timeout", "no answer in 300 s"
            with mu:
                codes[code] += 1
                if code != 0 and len(tails) < 3:
                    tails.append("exit %s: %s" % (code, err))

    ts = [threading.Thread(target=work, args=(i,)) for i in range(a.procs)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    viol = glob.glob(os.path.join(glob.escape(inside_dir), "VIOLATION-*"))
    total = sum(codes.values())
    print("phase B: %d wrapper run(s) of tests-lock.ps1 (%d parallel x %d); exit codes: %s; overlaps found: %d"
          % (total, a.procs, a.wrapper_rounds, dict(codes), len(viol)))
    for t in tails:
        print("  " + t)
    fails = (total - codes[0]) + len(viol)
    return (1 if fails else 0), total


def _remove(d, path):
    """Remove path only when it is inside d (never the folder itself, never outside it)."""
    rd, rp = os.path.realpath(d), os.path.realpath(path)
    try:
        inside_d = os.path.commonpath([rd, rp]) == rd and rp != rd
    except ValueError:                      # another drive
        inside_d = False
    if not inside_d:
        print("refused: %s is not inside %s" % (path, d))
        return
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.remove(path)
    except OSError as e:
        print("could not remove %s: %s" % (path, e))


def clean(d, tag):
    """Remove the files of the check tag (the tag must have passed TAG_RE)."""
    for f in glob.glob(os.path.join(glob.escape(d), "race-%s.*" % tag)):
        _remove(d, f)
    _remove(d, os.path.join(d, "inside-%s" % tag))
    for f in glob.glob(os.path.join(glob.escape(d), "sharecheck-%s.lock*" % tag)):      # the lock folder and its .reap helper
        _remove(d, f)


def main():
    for _s in (sys.stdout, sys.stderr):
        if getattr(_s, "reconfigure", None):
            _s.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="Check that mkdir on a network share has exactly one winner")
    ap.add_argument("--dir", help="a folder on the share made for the check (not the live lock folder)")
    ap.add_argument("--procs", type=int, default=6, help="racers / parallel wrapper runs per machine (default 6)")
    ap.add_argument("--rounds", type=int, default=40, help="rounds of phase A (default 40)")
    ap.add_argument("--wrapper-rounds", type=int, default=4, help="wrapper runs per racer in phase B (default 4)")
    ap.add_argument("--hold", type=float, default=0.3, help="seconds the command holds the lock in phase B (default 0.3)")
    ap.add_argument("--tag", default="", help="the name of this check; the same on every machine (required with --machines 2; default for one machine: the date and time)")
    ap.add_argument("--machines", type=int, default=1, help="how many machines run the check (default 1)")
    ap.add_argument("--start-at", help="HH:MM:SS in UTC: where the rounds of phase A start (the same on every machine; required with --machines 2)")
    ap.add_argument("--start-in", type=float, default=4.0, help="seconds before the first round when --start-at is not given (default 4)")
    ap.add_argument("--wait", type=int, default=180, help="seconds to wait for the other machine's result (default 180)")
    ap.add_argument("--wrapper", help="path to tests-lock.ps1 (default: next to this script)")
    ap.add_argument("--no-wrapper", action="store_true", help="phase A only")
    ap.add_argument("--keep", action="store_true", help="keep the check's files (a one-machine run removes them)")
    ap.add_argument("--clean", metavar="TAG", help="remove the files of the check TAG and exit")
    ap.add_argument("--inside", help=argparse.SUPPRESS)
    ap.add_argument("--broken", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.inside:
        return inside(a.inside, a.hold)
    if not a.dir:
        ap.error("--dir is required")
    d = os.path.abspath(a.dir) if not a.dir.startswith("\\\\") else a.dir
    if a.clean:
        if not TAG_RE.fullmatch(a.clean):
            ap.error("--clean: a tag is 1-40 letters, digits, - and _")
        if not os.path.isdir(d):
            print("folder unavailable: %s" % d)
            return 2
        clean(d, a.clean)
        print("removed the files of the check %s" % a.clean)
        return 0
    if min(a.procs, a.rounds, a.wrapper_rounds, a.machines) < 1 or a.hold < 0 or a.start_in < 0:
        ap.error("--procs, --rounds, --wrapper-rounds and --machines must be at least 1, --hold and --start-in not negative")
    if a.machines > 1 and not a.start_at:
        ap.error("--machines %d needs --start-at HH:MM:SS (UTC), the same on every machine: otherwise the rounds do not meet" % a.machines)
    if a.machines > 1 and not a.tag:
        ap.error("--machines %d needs --tag NAME, the same on every machine: the result files are told apart by the tag, so different tags never meet" % a.machines)
    if not a.tag:
        a.tag = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d-%H%M%S")
    if not TAG_RE.fullmatch(a.tag):
        ap.error("--tag: 1-40 letters, digits, - and _ only")
    if not os.path.isdir(d):
        print("folder unavailable: %s" % d)
        return 2
    try:
        clock = share_clock(d, a.tag)
    except OSError as e:
        print("cannot write to %s: %s" % (d, e))
        return 2
    print("check-lock-share: folder %s, tag %s, %d machine(s), host %s" % (d, a.tag, a.machines, HOST))
    code, start = phase_a(d, a, clock)
    if code:
        if code == 1:                       # racers had made folders before one died or hung
            print("files of the check stay in %s: python tools/check-lock-share.py --clean %s --dir \"%s\"" % (d, a.tag, d))
        return code
    bad, rounds, real, cross, info = collect(d, a.tag, a.machines, a.wait)
    print("phase A verdict: %s" % ("PASS — exactly one winner in each of %d rounds" % rounds if not bad else "FAIL"))
    for b in bad[:10]:
        print("  " + b)
    if len(bad) > 10:
        print("  … and %d more" % (len(bad) - 10))
    weak = False
    if a.machines > 1 and len(info["clocks"]) > 1:
        offs = [c[0] for c in info["clocks"].values()]
        skew = max(offs) - min(offs)
        print("clocks against the share's file times: %s; the machines differ by %.0f ms" %
              (", ".join("%s %+.0f ms (±%.0f)" % (h, c[0] * 1000, c[1] * 1000) for h, c in sorted(info["clocks"].items())), skew * 1000))
        if skew > SKEW_WARN:
            weak = True
            print("  WARNING: the clocks differ by more than %d ms: each machine started its rounds by its own clock, so they began apart. Sync them (NTP, w32tm /resync)." % round(SKEW_WARN * 1000))
        elif all(c[0] == 0.0 for c in info["clocks"].values()):
            print("  note: every offset is exactly 0 — the share may stamp files with the client's clock, then a skew cannot be seen here: check NTP on both machines")
    if a.machines > 1 and rounds and (min(info["wins"].values()) == 0 or max(info["wins"].values()) == rounds):
        weak = True
        print("  WARNING: one machine won none (or all) of the %d rounds — the other machine came late every time, so the machines did not race: %s" %
              (rounds, ", ".join("%s %d" % (h, n) for h, n in sorted(info["wins"].items()))))
    if rounds:
        shown = cross if a.machines > 1 else real
        print("real races (mkdir calls of two racers%s overlapped in time, within %g ms by the clock): %d of %d rounds (an estimate)"
              % (" from different machines" if a.machines > 1 else "", round(TOL_NOW * 1000, 1), shown, rounds))
        if shown < max(1, rounds // 2):
            weak = True
            print("  WARNING: few rounds were a real race, so a pass says little. %s Repeat with more --procs or --rounds, a longer --start-in%s."
                  % ("Check that the clocks of the machines agree (NTP)." if a.machines > 1 else "A slow start of the processes (Windows) is the usual cause.",
                     "" if a.machines > 1 else ", and run it on two machines"))
    bcode, _ = phase_b(d, a, start + a.rounds * GAP + BSYNC)
    ok = not bad and not bcode
    print("RESULT: %s" % (("PASS (weak evidence: see the warning)" if weak else "PASS") if ok else "FAIL"))
    if a.machines == 1 and not a.keep:
        clean(d, a.tag)
    elif a.machines > 1:
        print("the files stay until both machines have the verdict: then python tools/check-lock-share.py --clean %s --dir \"%s\"" % (a.tag, d))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
