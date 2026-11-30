#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""Tests of ai-review.py (Prorab): what the child `claude` is given and what a run leaves behind.

    python tools/test-ai-review.py                    # the script next to this file
    python tools/test-ai-review.py --script FILE      # another copy (an older one, to see which checks it fails)

No model and no network: a stub named `claude` is put first on PATH; it records its arguments, the names of its environment
variables and the settings file, and answers by a scenario. Temporary repositories; git runs with an empty global
configuration. Stays in the Prorab repository, not copied into projects. Standard library only.
Exit: 0 — all checks passed; 1 — a check failed.
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True          # no __pycache__ next to the package's tools
from testkit import check, clean_env as _clean_env, drop_git_env, link_dir, link_file, rmtree, skip, summary, unlink_dir  # noqa: E402

SCRIPT = HERE / "ai-review.py"
APPROVED = "VERDICT: [APPROVED]\nBLOCKERS:\nNOTES:\n"
IN_REPO = "PROMPT-FROM-THE-REPOSITORY"         # the body of docs/REVIEWER_PROMPT.md committed in the test repository
NEXT_TO = "PROMPT-NEXT-TO-THE-SCRIPT"          # the body of a REVIEWER_PROMPT.md put next to a copy of the script
NEXT_TO_LINK = "PROMPT-NEXT-TO-A-LINK"         # the body of a REVIEWER_PROMPT.md next to a link to the script: never the one used
ADDS = "WARNING: a commit of this branch adds docs/REVIEWER_PROMPT.md"
REJECTED = "VERDICT: [REJECTED]\nBLOCKERS:\n- a.txt:1 → wrong → breaks → quote: \"one\"\nNOTES:\n"
# what a parent Claude Code session (or the user's shell) leaves in the environment and the child must not get
DROPPED = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
           "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_PID", "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN",
           "NODE_OPTIONS", "ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
KEPT = ("KEEP_ME_X", "CLAUDE_CODE_USE_SOMETHING_X", "PATH")

STUB = r'''
import json, os, sys
d = os.environ["AIR_STUB_DIR"]
with open(os.path.join(d, "scenario.json"), encoding="utf-8") as fh:
    sc = json.load(fh)
argv = sys.argv[1:]
if "--version" in argv:
    with open(os.path.join(d, "version-asked"), "a", encoding="utf-8") as fh:        # one line per call
        fh.write(json.dumps({"cwd": os.path.realpath(os.getcwd()), "files": os.listdir(".")}) + "\n")
    sys.stdout.write(sc.get("version", "2.1.329 (Claude Code)") + "\n")
    sys.exit(sc.get("version_rc", 0))
n = len([f for f in os.listdir(d) if f.startswith("call-")]) + 1
got = sys.stdin.buffer.read()
settings = None
if "--settings" in argv:
    with open(argv[argv.index("--settings") + 1], encoding="utf-8") as fh:
        settings = fh.read()
show = ("DISABLE_AUTOUPDATER", "CLAUDE_CODE_DISABLE_CLAUDE_MDS", "ANTHROPIC_API_KEY", "KEEP_ME_X")
prompt = ""
if "--system-prompt-file" in argv:
    with open(argv[argv.index("--system-prompt-file") + 1], encoding="utf-8") as fh:
        prompt = fh.read()
with open(os.path.join(d, "call-%d.json" % n), "w", encoding="utf-8") as fh:
    json.dump({"argv": argv, "env_names": sorted(os.environ), "env": {k: os.environ[k] for k in show if k in os.environ},
               "settings": settings, "stdin": len(got), "prompt": prompt[:400]}, fh)
calls = sc.get("calls") or [{}]
c = calls[min(n, len(calls)) - 1]
if c.get("mkdir_log"):
    os.makedirs(os.environ.get("AIR_TEST_LOG") or os.path.join(argv[argv.index("--add-dir") + 1], "review.log"), exist_ok=True)
sys.stderr.write(c.get("stderr", ""))
sys.stdout.write(json.dumps({"result": c.get("result", "VERDICT: [APPROVED]\nBLOCKERS:\nNOTES:\n"), "is_error": False,
                             "total_cost_usd": 0.01, "modelUsage": {"stub-model": {}}}))
sys.exit(c.get("rc", 0))
'''


def clean_env(base):
    """The caller's environment without GIT_* (started from a hook, or with GIT_DIR set, the tests must work in their own
    temporary repository and never in the caller's), ANTHROPIC* and AI_REVIEW*."""
    return _clean_env(base, ("ANTHROPIC", "AI_REVIEW"))


def base_env():
    env = clean_env(os.environ)
    env.update(PYTHONIOENCODING="utf-8", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
               GIT_AUTHOR_NAME="Dev", GIT_AUTHOR_EMAIL="dev@example.com", GIT_COMMITTER_NAME="Dev", GIT_COMMITTER_EMAIL="dev@example.com")
    return env


def git(repo, *args):
    r = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"] + list(args), cwd=str(repo),
                       env=base_env(), capture_output=True)
    if r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(args), r.stderr.decode("utf-8", "replace")))
    return r.stdout.decode("utf-8", "replace").strip()


def path_inside(path, folder):
    """True when path lies in folder (or is it), after links and letter case are normalised."""
    try:
        return os.path.commonpath([os.path.normcase(os.path.realpath(str(path))),
                                   os.path.normcase(os.path.realpath(str(folder)))]) == os.path.normcase(os.path.realpath(str(folder)))
    except ValueError:
        return False


def make_stub(tmp):
    d = tmp / "stubbin"
    d.mkdir()
    (d / "stub.py").write_text(STUB, encoding="utf-8")
    if os.name == "nt":
        (d / "claude.cmd").write_text('@"%s" "%s" %%*\r\n' % (sys.executable, d / "stub.py"), encoding="utf-8")
    else:
        (d / "claude").write_text('#!/bin/sh\nexec "%s" "%s" "$@"\n' % (sys.executable, d / "stub.py"), encoding="utf-8")
        os.chmod(str(d / "claude"), 0o755)
    return d


class Bench:
    def __init__(self, tmp, script):
        self.tmp, self.script, self.n = tmp, script, 0
        self.last_log = None
        self.stub = make_stub(tmp)
        self.cache_base = tmp / "user-cache"
        spec = importlib.util.spec_from_file_location("ai_review_bench", str(script))
        self.review_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.review_mod)
        self.repo = tmp / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "a.txt").write_text("one\n", encoding="utf-8")
        (self.repo / ".gitignore").write_text("review.log\n/tools/\n", encoding="utf-8")
        git(self.repo, "add", "--", "a.txt", ".gitignore")
        git(self.repo, "commit", "-q", "-m", "base")
        # a base without docs/REVIEWER_PROMPT.md: compared with it, a script outside the repository finds no committed prompt at
        # the base (from topic it still warns that the branch adds one — the checks that do not look at that do not mind)
        self.plain = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "REVIEWER_PROMPT.md").write_text("a prompt committed in the repository\n---\n%s\n" % IN_REPO, encoding="utf-8")
        git(self.repo, "add", "--", "docs/REVIEWER_PROMPT.md")
        git(self.repo, "commit", "-q", "-m", "the reviewer's prompt")
        self.base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "checkout", "-q", "-b", "topic")
        (self.repo / "a.txt").write_text("one\ntwo\n", encoding="utf-8")
        git(self.repo, "commit", "-q", "-am", "change")
        git(self.repo, "checkout", "-q", "-b", "big")
        for name in ("b1.txt", "b2.txt", "b3.txt"):      # three files of ~140 000 characters: three parts
            (self.repo / name).write_text("".join("%s %04d %s\n" % (name, i, "x" * 56) for i in range(2000)), encoding="utf-8")
            git(self.repo, "add", "--", name)
        git(self.repo, "commit", "-q", "-m", "big")
        git(self.repo, "checkout", "-q", "-b", "side", self.plain)      # a branch that never had docs/REVIEWER_PROMPT.md
        (self.repo / "a.txt").write_text("one\nside\n", encoding="utf-8")
        git(self.repo, "commit", "-q", "-am", "side change")
        git(self.repo, "checkout", "-q", "topic")
        self.last_log = self.repo / "review.log"

    def log_path_for(self, script):
        """Where ai-review.py should write review.log for this script copy: the repository root for a copy inside the
        repository, the user cache for a copy outside it (no trace in any git tree)."""
        real = os.path.normcase(os.path.realpath(str(script)))
        root = os.path.normcase(os.path.realpath(str(self.repo)))
        try:
            inside = os.path.commonpath([os.path.dirname(real), root]) == root
        except ValueError:
            inside = False
        if inside:
            return self.repo / "review.log"
        key = "LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME"
        old = os.environ.get(key)
        os.environ[key] = str(self.cache_base)
        try:
            return Path(self.review_mod.review_log_path(str(self.repo), True))
        finally:
            if old is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = old

    def run(self, args, scenario=None, branch="topic", extra=None, script=None, cwd=None):
        """(exit code, output, the stub's recorded calls, the capture folder). cwd — another working copy to run in."""
        self.n += 1
        cap = self.tmp / ("cap-%d" % self.n)
        cap.mkdir()
        (cap / "scenario.json").write_text(json.dumps(scenario or {}), encoding="utf-8")
        log = self.repo / "review.log"
        if log.is_dir():
            shutil.rmtree(str(log))
        if cwd is None:
            git(self.repo, "checkout", "-q", branch)
        env = base_env()
        used_script = script or self.script
        self.last_log = self.log_path_for(used_script)
        if os.name == "nt":
            env["LOCALAPPDATA"] = str(self.cache_base)
        else:
            env["XDG_CACHE_HOME"] = str(self.cache_base)
        env.update({"AIR_STUB_DIR": str(cap), "AIR_TEST_LOG": str(self.last_log),
                    "PATH": str(self.stub) + os.pathsep + env.get("PATH", ""),
                    "KEEP_ME_X": "1", "CLAUDE_CODE_USE_SOMETHING_X": "1",
                    "CLAUDECODE": "1", "CLAUDE_CODE_ENTRYPOINT": "cli", "CLAUDE_CODE_SESSION_ID": "s", "CLAUDE_CODE_CHILD_SESSION": "1",
                    "CLAUDE_CODE_SESSION_ATTENDED": "1", "CLAUDE_PID": "1", "CLAUDE_CODE_MESSAGING_SOCKET": "sock",
                    "CLAUDE_CODE_MESSAGING_TOKEN": "tok", "Node_Options": "--require=./x.js", "DISABLE_AUTOUPDATER": "0",
                    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "0", "ANTHROPIC_BASE_URL": "http://parent.invalid",
                    "ANTHROPIC_AUTH_TOKEN": "parent-fake", "ANTHROPIC_API_KEY": "parent-fake-key"})
        if os.name != "nt":
            env["NODE_OPTIONS"] = "--require=./y.js"        # both spellings at once where the names are case-sensitive
        env.update(extra or {})
        p = subprocess.run([sys.executable, str(used_script)] + args, cwd=str(cwd or self.repo), env=env, capture_output=True)
        calls = []
        for f in sorted(cap.glob("call-*.json"), key=lambda x: int(x.stem.split("-")[1])):
            calls.append(json.loads(f.read_text(encoding="utf-8")))
        return p.returncode, p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace"), calls, cap

    def log(self):
        return self.last_log.read_text(encoding="utf-8") if self.last_log.is_file() else ""


def settings_checks(script):
    spec = importlib.util.spec_from_file_location("ai_review_under_test", str(script))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    st = json.loads(mod.CLI_SETTINGS)
    deny = st["permissions"]["deny"]
    check("Read(//proc/**)" in deny, "settings: Read(//proc/**) is denied (the child's environment is readable there on Linux)")
    check(not [x for x in deny if "proc" in x and x != "Read(//proc/**)"] and not mod.denied("proc/readme.md") and not mod.denied("src/proc/a.py"),
          "settings: /proc is denied by the absolute rule only — a project's own proc/ folder stays visible, also in the diff")
    check(all(x in deny for x in ("Read(**/.git/**)", "Read(//**/.git/**)", "Read(**/.git)", "Read(//**/.git)")),
          "settings: .git is denied in four forms (the folder and a linked worktree's .git file, relative and absolute)")
    check(st.get("disableAllHooks") is True, "settings: disableAllHooks is on")
    check(mod.parse_args(["--base", "x", "--backend=api"]).backend == "api", "the command line: --backend=api (with =) is read")
    malformed = "VERDICT: [REJECTED]\nBLOCKERS:\n- a.txt:1 → wrong → breaks\nNOTES:\n"
    check(mod.status_of(malformed) == "REJECTED",
          "the verdict parser does not depend on the blocker's path:line/quote format (that format is the reviewer prompt's rule)")
    missing = "VERDICT: [REJECTED]\nBLOCKERS:\n- task.md:1 → no test for the fix → the regression survives → quote: — missing: the test\nNOTES:\n"
    check(mod.status_of(missing) == "REJECTED",
          "a missing-evidence blocker with quote: — stays a blocker for the verdict parser")
    check("path:line" in mod.FALLBACK_PROMPT and "quote: —" in mod.FALLBACK_PROMPT and "remains a blocker" in mod.FALLBACK_PROMPT
          and "no automatic demotion" in mod.FALLBACK_PROMPT and "cannot be quoted" in mod.FALLBACK_PROMPT
          and "never drop it" in mod.FALLBACK_PROMPT and "never copy a secret" in mod.FALLBACK_PROMPT.lower(),
          "the built-in reviewer prompt requires evidence for existing code, keeps unquotable and absence blockers blocking and redacts secrets")

    old_git_try, old_file, old_cwd = mod.git_try, mod.__file__, os.getcwd()
    drop_tmp = Path(tempfile.mkdtemp(prefix="air-drop-log-"))
    try:
        repo = drop_tmp / "repo"
        (repo / ".git").mkdir(parents=True)
        (repo / "tools").mkdir()
        mod.__file__ = str(repo / "tools" / "ai-review.py")
        root_log = repo / "review.log"
        root_log.write_text("RESULT: [APPROVED]\n", encoding="utf-8")
        outside_log = Path(mod.review_log_path(str(repo), True))
        outside_log.parent.mkdir(parents=True, exist_ok=True)
        outside_log.write_text("RESULT: [APPROVED]\n", encoding="utf-8")
        mod.git_try = lambda *args, **kwargs: None
        os.chdir(str(repo))
        mod.drop_old_log()
        check(not root_log.exists() and not outside_log.exists(),
              "drop_old_log with git refusing: both possible review.log places are removed, so no stale APPROVED survives")
    finally:
        os.chdir(old_cwd)
        mod.git_try = old_git_try
        mod.__file__ = old_file
        shutil.rmtree(str(drop_tmp), ignore_errors=True)


def child_checks(b):
    code, out, calls, cap = b.run(["--base", b.plain, "--backend=sub"])
    c = calls[0] if calls else {"argv": [], "env_names": [], "env": {}, "settings": ""}
    upper = {n.upper() for n in c["env_names"]}
    check(code == 0 and len(calls) == 1 and "--bare" not in c["argv"], "the subscription path (--backend=sub): exit 0 on APPROVED, one call, no --bare")
    check(not (b.repo / "review.log").exists() and b.last_log.is_file() and not path_inside(b.last_log, b.repo)
          and not path_inside(b.last_log, b.script.parent) and str(b.last_log) in out,
          "a script outside the repository, run from another git clone: review.log is written to the user cache — not into that clone, not into the repository under review — and its path is printed")
    cache_repo = b.tmp / "cache-inside-git"
    cache_repo.mkdir()
    git(cache_repo, "init", "-q")
    cache_bare = b.tmp / "cache-inside-bare-git"
    (cache_bare / "objects").mkdir(parents=True)
    (cache_bare / "refs").mkdir()
    (cache_bare / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    cache_results = []
    cache_outputs = []
    for cache_root in (cache_repo, cache_bare):
        cache_env = {"LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME": str(cache_root / "cache-base")}
        cache_code, cache_out, cache_calls, _cache_cap = b.run(["--base", b.plain, "--backend=sub"], extra=cache_env)
        cache_results.append(cache_code == 2 and not cache_calls)
        cache_outputs.append(cache_out)
    check(all(cache_results) and all("inside a git" in x and "review.log" in x for x in cache_outputs),
          "a user cache inside a git tree (working or bare): the run refuses before the reviewer is called — review.log must live outside every git tree")
    linked_cache_base = b.tmp / "linked-user-cache"
    cache_leaf = linked_cache_base / ("Prorab" if os.name == "nt" else "prorab")
    cache_leaf.mkdir(parents=True)
    review_logs_link = cache_leaf / "review-logs"
    if link_dir(review_logs_link, b.repo):
        cache_env = {"LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME": str(linked_cache_base)}
        link_code, link_out, link_calls, _cache_cap = b.run(["--base", b.plain, "--backend=sub"], extra=cache_env)
        extra_dirs = [x.name for x in b.repo.iterdir() if x.is_dir() and x.name not in (".git", "docs")]
        check(link_code == 2 and not link_calls and "goes through a link" in link_out and not extra_dirs,
              "a symlink/junction as review-logs in the user cache: the run refuses before makedirs or the reviewer can put even a folder into the repository")
    else:
        skip("review-logs cache link: no folder link can be made here")
    left = [n for n in DROPPED if n in upper]
    check(not left, "the child's environment: no session markers, messaging socket or token, NODE_OPTIONS (any case), ANTHROPIC_* %s" % left)
    check(all(n in upper for n in KEPT), "the child's environment: PATH and other variables stay (also an unrelated CLAUDE_CODE_* one)")
    check(c["env"].get("DISABLE_AUTOUPDATER") == "1" and c["env"].get("CLAUDE_CODE_DISABLE_CLAUDE_MDS") == "1",
          "the child's environment: DISABLE_AUTOUPDATER=1 and CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 whatever the parent had")
    check("--safe-mode" in c["argv"], "claude 2.1.329: --safe-mode is passed on the subscription path")
    check('"disableAllHooks": true' in (c["settings"] or "") and "//proc/**" in (c["settings"] or ""),
          "the settings file the child got has disableAllHooks and the /proc rule")
    check("isolation" in out and "--safe-mode" in out and "isolation: " in b.log() and "--safe-mode" in b.log() and "WARNING: isolation" not in out,
          "the isolation mode is printed and written to review.log")
    asked = json.loads((cap / "version-asked").read_text(encoding="utf-8").splitlines()[0]) if (cap / "version-asked").exists() else {"cwd": "?", "files": ["?"]}
    check(asked["files"] == [] and os.path.normcase(asked["cwd"]) != os.path.normcase(os.path.realpath(str(b.repo))),
          "`claude --version` is run in an empty temporary folder, not in the repository [%s]" % asked["files"][:3])
    check(asked["cwd"] != "?" and not os.path.exists(asked["cwd"]), "the temporary folder of `claude --version` is removed after the call")
    for ver, want in (("2.1.169 (Claude Code)", True), ("2.1.168 (Claude Code)", False), ("2.0.999 (Claude Code)", False),
                      ("3.0.0 (Claude Code)", True), ("2.1.169-beta (Claude Code)", False), ("something else", False), ("", False)):
        code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], {"version": ver})
        has = bool(calls) and "--safe-mode" in calls[0]["argv"]
        warned = "WARNING: isolation" in out and "plugins" in out.lower() and "plugins" in b.log().lower()
        check(code == 0 and has == want and warned == (not want) and (cap / "version-asked").exists(),
              "claude --version says %r: --safe-mode %s" % (ver, "passed" if want else "not passed, the warning about plugins is printed and logged"))
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], {"version": "2.1.329 (Claude Code)", "version_rc": 1})
    check(code == 0 and calls and "--safe-mode" not in calls[0]["argv"] and "WARNING: isolation" in out,
          "claude --version fails: the CLI is treated as an old one")
    key = b.tmp / "key.txt"
    key.write_text("file-fake-key\n", encoding="utf-8")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend=api", "--key-file", str(key)])
    c = calls[0] if calls else {"argv": [], "env_names": [], "env": {}}
    check(code == 0 and "--bare" in c["argv"] and "--safe-mode" not in c["argv"] and c["env"].get("ANTHROPIC_API_KEY") == "file-fake-key",
          "the API path (--backend=api with =): --bare, no --safe-mode; the child gets the key from the file, not the parent's ANTHROPIC_API_KEY")
    check("ANTHROPIC_BASE_URL" not in {n.upper() for n in c["env_names"]}
          and any(ln.startswith("isolation: ") and "--bare" in ln for ln in b.log().splitlines()),
          "the API path: the parent's ANTHROPIC_* do not reach the child; review.log names the mode")
    check(not (cap / "version-asked").exists() and "isolation (subscription)" not in out and "subscription —" not in b.log(),
          "the API path: `claude --version` is not asked and no subscription line is printed or logged")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "auto", "--key-file", str(key)])
    check(code == 0 and len(calls) == 1 and "--bare" in calls[0]["argv"] and not (cap / "version-asked").exists()
          and "isolation (subscription)" not in out and "subscription —" not in b.log() and "isolation (API key)" in out,
          "--backend auto with a key and an API that answers: the whole run is on the key — no `claude --version`, no subscription line")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "auto", "--key-file", str(key)],
                                  {"calls": [{"rc": 1, "stderr": "Credit balance is too low"}, {}]})
    second = calls[1] if len(calls) > 1 else {"argv": ["--bare"], "env_names": ["ANTHROPIC_API_KEY"], "env": {}}
    check(code == 0 and len(calls) == 2 and "--bare" in calls[0]["argv"] and "--bare" not in second["argv"] and "--safe-mode" in second["argv"]
          and "ANTHROPIC_API_KEY" not in second["env_names"],
          "--backend auto, the API refuses for no credit: the part is repeated on the subscription — no --bare, --safe-mode, no key in the environment")
    check(bool(calls) and calls[0]["env"].get("ANTHROPIC_API_KEY") == "file-fake-key",
          "--backend auto, the first call (on the API): the key from the file is in the child's environment, not the parent's")
    check("switching to the subscription" in out and (cap / "version-asked").exists() and out.find("switching to the subscription") < out.find("isolation (subscription)")
          and any(ln.startswith("isolation: ") and "subscription —" in ln and "--safe-mode" in ln for ln in b.log().splitlines()),
          "--backend auto: `claude --version` and the subscription's isolation line come at the switch, and review.log names the mode")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "auto", "--key-file", str(key)],
                                  {"calls": [{"rc": 1, "stderr": "Credit balance is too low"}, {}]}, branch="big")
    asks = (cap / "version-asked").read_text(encoding="utf-8").splitlines() if (cap / "version-asked").exists() else []
    check(code == 0 and len(calls) == 4 and "--bare" in calls[0]["argv"] and all("--bare" not in c["argv"] and "--safe-mode" in c["argv"] for c in calls[1:])
          and len(asks) == 1 and out.count("isolation (subscription)") == 1,
          "--backend auto, three parts, the API refuses the first: all three go on the subscription with --safe-mode, the version is asked once")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "auto", "--key-file", str(b.tmp / "no-key.txt")])
    check(code == 0 and len(calls) == 1 and "--bare" not in calls[0]["argv"] and "--safe-mode" in calls[0]["argv"] and "isolation (subscription)" in out,
          "--backend auto without a key file: the subscription from the start")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend=api", "--key-file", str(b.tmp / "no-key.txt")])
    check(code == 2 and not calls and "key file" in out, "--backend=api without a key file: exit 2, the child is not called")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend=bogus"])
    check(code == 2 and not calls, "an unknown --backend value: exit 2")


def prompt_checks(b):
    """Where the reviewer's prompt comes from: a script outside the repository reads it only next to itself."""
    def used(calls):
        return calls[0].get("prompt", "") if calls else ""

    def source(out):
        return next((ln for ln in out.splitlines() if ln.startswith("ai-review: prompt — ")), "")
    # 1) the script outside the repository (a copy with its own prompt next to it)
    out_dir = b.tmp / "ws tools"
    out_dir.mkdir()
    shutil.copy(str(b.script), str(out_dir / "ai-review.py"))
    (out_dir / "REVIEWER_PROMPT.md").write_text("the project's prompt, outside the repository\n---\n%s\n" % NEXT_TO, encoding="utf-8")
    # a prompt committed in the repository at the compared ref: a loud WARNING — but still only the prompt next to the script
    def warned(out, log):
        w = "WARNING: docs/REVIEWER_PROMPT.md"
        return w in out and w in log
    code, out, calls, cap = b.run(["--base", "main", "--backend", "sub"], script=out_dir / "ai-review.py")
    check(code == 0 and NEXT_TO in used(calls) and IN_REPO not in used(calls) and warned(out, b.log()),
          "the script outside the repository, a prompt committed at the base (--base): WARNING on the screen and in "
          "review.log, the review goes on with the prompt next to the script")
    code, out, calls, cap = b.run(["--last", "1", "--backend", "sub"], script=out_dir / "ai-review.py")
    check(code == 0 and NEXT_TO in used(calls) and IN_REPO not in used(calls) and warned(out, b.log()),
          "the script outside the repository, a prompt committed at the ref (--last 1): the same WARNING")
    # the branch adds the prompt (not at the base, at its tip): the same channel, its own words
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], script=out_dir / "ai-review.py")
    check(code == 0 and NEXT_TO in used(calls) and IN_REPO not in used(calls) and ADDS in out and ADDS in b.log()
          and "open repository" in out and "WARNING: docs/REVIEWER_PROMPT.md" not in out,
          "the script outside the repository, the branch adds docs/REVIEWER_PROMPT.md: a WARNING on the screen and in "
          "review.log, the review goes on with the prompt next to the script")
    # git itself cannot answer whether the prompt is committed (cat-file fails while every other call still works — a
    # shimmed git answers "no" is something else): not a silent pass — a NOTE on the screen and in review.log.
    # In-process: subprocess.run fails only `git cat-file --batch`; every other call runs for real.
    import contextlib, io
    spec = importlib.util.spec_from_file_location("air_note_case", str(out_dir / "ai-review.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ncap = b.tmp / "cap note"
    ncap.mkdir()
    (ncap / "scenario.json").write_text("{}", encoding="utf-8")
    git(b.repo, "checkout", "-q", "topic")
    real_run, old_env, old_cwd, old_argv = subprocess.run, dict(os.environ), os.getcwd(), sys.argv[:]

    def only_cat_file_dead(args, *a, **k):
        if "cat-file" in (args if isinstance(args, (list, tuple)) else [args]):
            raise subprocess.CalledProcessError(1, args)
        return real_run(args, *a, **k)

    env = base_env()
    if os.name == "nt":
        env["LOCALAPPDATA"] = str(b.cache_base)
    else:
        env["XDG_CACHE_HOME"] = str(b.cache_base)
    env.update({"AIR_STUB_DIR": str(ncap), "PATH": str(b.stub) + os.pathsep + env.get("PATH", "")})
    os.environ.clear()
    os.environ.update(env)
    subprocess.run, sys.argv = only_cat_file_dead, ["ai-review.py", "--base", "main", "--backend", "sub"]
    try:
        os.chdir(str(b.repo))
        with contextlib.redirect_stdout(io.StringIO()) as sout, contextlib.redirect_stderr(io.StringIO()) as serr:
            rc = mod.main()
        nout = sout.getvalue() + serr.getvalue()
    finally:
        subprocess.run, sys.argv = real_run, old_argv
        os.chdir(old_cwd)
        os.environ.clear()
        os.environ.update(old_env)
    ncalls = [json.loads(f.read_text(encoding="utf-8"))
              for f in sorted(ncap.glob("call-*.json"), key=lambda x: int(x.stem.split("-")[1]))]
    check(rc == 0 and any(NEXT_TO in c.get("prompt", "") for c in ncalls)
          and "NOTE:" in nout and "could not say" in nout and "did not run" in nout
          and "WARNING: docs/REVIEWER_PROMPT.md" not in nout and ADDS not in nout
          and "NOTE:" in b.log() and "did not run" in b.log(),
          "the script outside the repository, git cannot say whether the prompt is committed: a NOTE on the screen and in "
          "review.log (not a quiet skip, and not a WARNING — the check simply did not run), the review goes on with the "
          "prompt next to the script")
    # no prompt at the compared ref nor at the tip: the file next to the script, no WARNING
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], script=out_dir / "ai-review.py", branch="side")
    check(code == 0 and NEXT_TO in used(calls) and IN_REPO not in used(calls) and "WARNING:" not in out,
          "the script outside the repository, no prompt at the base nor at the tip: the prompt is the file next to the script, no WARNING")
    check("next to the script" in source(out) and "outside the repository" in source(out)
          and any(ln.startswith("prompt: ") and "next to the script" in ln and "outside the repository" in ln for ln in b.log().splitlines()),
          "the script outside the repository: the source of the prompt is printed and written to review.log")
    code, out, calls, cap = b.run(["--base", "main", "--backend", "sub", "--trust-working-prompt"], script=out_dir / "ai-review.py")
    check(code == 2 and not calls and "--trust-working-prompt" in out and "outside the repository" in out
          and "WARNING: docs/REVIEWER_PROMPT.md" not in out and ADDS not in out,
          "the script outside the repository: --trust-working-prompt is refused first (exit 2, before any WARNING), the reviewer is not called")
    via = b.tmp / "via link"
    if not link_dir(via, out_dir):
        skip("the script outside the repository, reached through a folder link: no link can be made here")
    else:
        try:
            code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], script=via / "ai-review.py")
            check(code == 0 and NEXT_TO in used(calls) and IN_REPO not in used(calls),
                  "the script outside the repository, reached through a folder link: still the prompt next to the script")
        finally:
            unlink_dir(via)
    other = b.tmp / "another outside folder"
    other.mkdir()
    (other / "REVIEWER_PROMPT.md").write_text("next to the link\n---\n%s\n" % NEXT_TO_LINK, encoding="utf-8")
    if not link_file(other / "ai-review.py", out_dir / "ai-review.py"):
        skip("a file link in another outside folder to the script outside the repository: no file symlink can be made here")
    else:
        code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], script=other / "ai-review.py", branch="side")
        check(code == 0 and NEXT_TO in used(calls) and NEXT_TO_LINK not in used(calls),
              "a file link in another outside folder to the script outside the repository: the prompt next to the real file")
    linked = b.tmp / "ws tools with a linked prompt"
    linked.mkdir()
    shutil.copy(str(b.script), str(linked / "ai-review.py"))
    if not link_file(linked / "REVIEWER_PROMPT.md", b.repo / "docs" / "REVIEWER_PROMPT.md"):
        skip("a REVIEWER_PROMPT.md next to the script outside that is a file link into the repository: no file symlink can be made here")
    else:
        code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], script=linked / "ai-review.py")
        check(code == 0 and IN_REPO not in used(calls) and "built-in" in source(out) and "leads into the repository" in out,
              "a REVIEWER_PROMPT.md next to the script outside that is a link into the repository: not read — the built-in prompt, and a NOTE says why")
    (out_dir / "REVIEWER_PROMPT.md").unlink()
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], script=out_dir / "ai-review.py")
    check(code == 0 and IN_REPO not in used(calls) and "built-in" in source(out),
          "the script outside the repository with no prompt next to it: the built-in prompt, never the repository's")
    # 2) the script inside the repository (tools/ is ignored there, so the working copy stays clean): as before
    in_dir = b.repo / "tools"
    in_dir.mkdir()
    try:
        shutil.copy(str(b.script), str(in_dir / "ai-review.py"))
        (in_dir / "REVIEWER_PROMPT.md").write_text("next to a script inside the repository\n---\n%s\n" % NEXT_TO, encoding="utf-8")
        code, out, calls, cap = b.run(["--base", "main", "--backend", "sub"], script=in_dir / "ai-review.py")
        check(code == 0 and IN_REPO in used(calls) and "(committed)" in source(out) and "WARNING:" not in out,
              "the script inside the repository: the prompt committed at the base, as before — no WARNING")
        code, out, calls, cap = b.run(["--base", "main", "--backend", "sub", "--trust-working-prompt"], script=in_dir / "ai-review.py")
        check(code == 0 and IN_REPO in used(calls) and "WORKING COPY" in source(out),
              "the script inside the repository: --trust-working-prompt still works")
        if os.name == "nt":
            code, out, calls, cap = b.run(["--base", "main", "--backend", "sub"], script=Path(str(in_dir / "ai-review.py").swapcase()))
            check(code == 0 and IN_REPO in used(calls), "Windows: the script inside the repository named in other letter case is still inside")
        else:
            skip("the script named in other letter case: the letter case matters on this file system")
        wt = b.tmp / "linked wt"
        git(b.repo, "worktree", "add", "-q", "--detach", str(wt), "main")
        try:
            (wt / "tools").mkdir()
            shutil.copy(str(b.script), str(wt / "tools" / "ai-review.py"))
            code, out, calls, cap = b.run(["--base", "main", "--backend", "sub"], script=wt / "tools" / "ai-review.py")
            check(code == 0 and IN_REPO in used(calls),
                  "the script in another worktree of the same repository (a fresh main): inside — the prompt committed at the base")
        finally:
            git(b.repo, "worktree", "remove", "--force", str(wt))
        into = b.tmp / "link into the repository"
        if not link_dir(into, in_dir):
            skip("a link outside the repository that leads to a script inside it: no link can be made here")
        else:
            try:
                code, out, calls, cap = b.run(["--base", "main", "--backend", "sub"], script=into / "ai-review.py")
                check(code == 0 and IN_REPO in used(calls),
                      "a link outside the repository that leads to a script inside it: the script is inside — the committed prompt")
            finally:
                unlink_dir(into)
    finally:
        shutil.rmtree(str(in_dir), ignore_errors=True)
    # 2b) a link inside the repository to the script outside it: by its real file the script is outside — the prompt next to
    # that file, never the repository's (the out_dir prompt is back for these runs)
    (out_dir / "REVIEWER_PROMPT.md").write_text("the project's prompt, outside the repository\n---\n%s\n" % NEXT_TO, encoding="utf-8")
    try:
        in_dir.mkdir()
        if not link_file(in_dir / "ai-review.py", out_dir / "ai-review.py"):
            skip("a file link inside the repository to the script outside it: no file symlink can be made here")
        else:
            code, out, calls, cap = b.run(["--base", "main", "--backend", "sub"], script=in_dir / "ai-review.py")
            check(code == 0 and NEXT_TO in used(calls) and IN_REPO not in used(calls) and "outside the repository" in source(out),
                  "a file link inside the repository to the script outside it: outside — the prompt next to the real file, not the committed one")
    finally:
        shutil.rmtree(str(in_dir), ignore_errors=True)
    if not link_dir(in_dir, out_dir):
        skip("a folder link inside the repository to the folder of the script outside it: no link can be made here")
    else:
        try:
            code, out, calls, cap = b.run(["--base", "main", "--backend", "sub"], script=in_dir / "ai-review.py")
            check(code == 0 and NEXT_TO in used(calls) and IN_REPO not in used(calls) and "outside the repository" in source(out),
                  "a folder link inside the repository to the folder of the script outside it: outside — the prompt next to the real file")
        finally:
            unlink_dir(in_dir)
    # 3) a separate clone is not a worktree: a script kept there is outside
    clone = b.tmp / "separate clone"
    git(b.tmp, "clone", "-q", str(b.repo), str(clone))
    (clone / "tools").mkdir()
    shutil.copy(str(b.script), str(clone / "tools" / "ai-review.py"))
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], script=clone / "tools" / "ai-review.py")
    check(code == 0 and IN_REPO not in used(calls) and "outside the repository" in source(out),
          "the script in a separate clone of the repository: outside — only a worktree of the repository is inside")
    # 4) a bare repository named .git with its worktrees next to it: the folder above them is no working tree
    proj = b.tmp / "bare layout"
    proj.mkdir()
    git(b.tmp, "clone", "-q", "--bare", str(b.repo), str(proj / ".git"))
    git(proj / ".git", "worktree", "add", "-q", str(proj / "work copy"), "topic")
    (proj / "ws" / "tools").mkdir(parents=True)
    shutil.copy(str(b.script), str(proj / "ws" / "tools" / "ai-review.py"))
    (proj / "ws" / "tools" / "REVIEWER_PROMPT.md").write_text("the workspace's prompt\n---\n%s\n" % NEXT_TO, encoding="utf-8")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], script=proj / "ws" / "tools" / "ai-review.py", cwd=proj / "work copy")
    check(code == 0 and NEXT_TO in used(calls) and IN_REPO not in used(calls),
          "a bare .git with worktrees beside it: a workspace next to them is outside — the prompt next to the script")
    shutil.copy(str(b.script), str(proj / "work copy" / "ai-review-copy.py"))
    code, out, calls, cap = b.run(["--base", "main", "--backend", "sub"], script=proj / "work copy" / "ai-review-copy.py", cwd=proj / "work copy")
    check(code == 0 and IN_REPO in used(calls), "a bare .git with worktrees beside it: a script inside one of the worktrees is inside")


def run_checks(b):
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], {"calls": [{"rc": 1, "stderr": "boom"}]}, branch="big")
    log = b.log()
    check(code == 1 and len(calls) == 1, "an error in part 1 of 3: exit 1, the remaining parts are not sent")
    check(log.count("NOT RUN") >= 2 and "RESULT: [ERROR]" in log and "## Part 3/3" in log, "review.log marks parts 2 and 3 as NOT RUN")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], {"calls": [{"mkdir_log": True}]})
    check(code == 1 and "review.log not written" in out, "review.log cannot be written: exit 1 even with an approving verdict")
    if b.last_log.is_dir():
        shutil.rmtree(str(b.last_log))
    target = b.repo / "review-target.log"
    lp = b.log_path_for(b.script)
    lp.parent.mkdir(parents=True, exist_ok=True)
    if lp.exists() or lp.is_symlink():
        lp.unlink()
    if link_file(lp, target):
        code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"])
        check(code == 0 and lp.is_file() and not lp.is_symlink() and not target.exists(),
              "a broken symlink as review.log: replaced, never followed into the repository")
    else:
        skip("review.log symlink: no file symlink can be made here")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub"], {"calls": [{"result": REJECTED}]})
    check(code == 1 and "RESULT: [REJECTED]" in b.log(), "a rejecting verdict: exit 1")


def noflags_checks(b):
    """No --base/--last: uncommitted changes, or on a clean working copy only the last commit (the stub stands for claude)."""
    code, out, calls, cap = b.run(["--backend", "sub"], branch="side")
    check(code == 0 and len(calls) == 1 and "reviewing ONLY: the last commit" in out and "mode: the last commit" in b.log()
          and "WARNING:" not in out, "no flags, a clean working copy: only the last commit is reviewed, and the output and review.log say so")
    (b.repo / "a.txt").write_text("one\nside\nuncommitted\n", encoding="utf-8")
    try:
        code, out, calls, cap = b.run(["--backend", "sub"], cwd=b.repo)
        check(code == 0 and len(calls) == 1 and "reviewing ONLY: uncommitted changes" in out and "mode: uncommitted changes" in b.log(),
              "no flags, a changed file: the uncommitted changes are reviewed")
    finally:
        git(b.repo, "checkout", "-q", "--", "a.txt")
    out_dir = b.tmp / "ws tools"
    code, out, calls, cap = b.run(["--backend", "sub"], script=out_dir / "ai-review.py", branch="main")
    check(code == 0 and len(calls) == 1 and NEXT_TO in calls[0].get("prompt", "") and ADDS in out and ADDS in b.log(),
          "no flags, the script outside the repository, the last commit adds docs/REVIEWER_PROMPT.md: the WARNING (the tip is HEAD, the ref HEAD~1)")


def journal_checks(b):
    j = b.tmp / "journal.tsv"
    code, out, calls, cap = b.run(["--base", "main~1", "--backend", "sub", "--journal", str(j)])
    row = j.read_text(encoding="utf-8").splitlines()[-1].split("\t") if j.is_file() else []
    check(code == 0 and len(row) == 10, "the journal line has ten columns (%d)" % len(row))
    check(len(row) >= 8 and row[1] == "APPROVED" and row[2] == git(b.repo, "rev-parse", "topic") and row[3] == "topic"
          and row[4] == "main~1" and len(row[5]) == 64 and row[6] == "FULL" and row[7] == "stub-model",
          "the first eight columns are as before: time, result, head, branch, base as typed, diff sha256, scope, models")
    check(len(row) >= 9 and row[8] == b.plain, "column 9 is the base's sha, as git rev-parse gave it")
    check(len(row) >= 10 and row[9] == "APPROVED", "column 10 is the results of the parts")
    code, out, calls, cap = b.run(["--base", b.plain, "--backend", "sub", "--journal", str(j)],
                                  {"calls": [{"result": REJECTED}, {"rc": 1, "stderr": "boom"}]}, branch="big")
    row = j.read_text(encoding="utf-8").splitlines()[-1].split("\t")
    check(code == 1 and row[1] == "ERROR" and len(row) >= 10 and row[9] == "REJECTED,ERROR,NOT RUN",
          "a run with blockers in one part and an error in another: the result word stays ERROR, the parts column shows REJECTED,ERROR,NOT RUN")
    code, out, calls, cap = b.run(["--last", "1", "--backend", "sub", "--journal", str(j)])
    row = j.read_text(encoding="utf-8").splitlines()[-1].split("\t")
    check(code == 0 and row[4] == "-" and len(row) >= 10 and row[8] == "-" and row[9] == "APPROVED", "without --base both base columns are `-`")


def main():
    global SCRIPT
    if getattr(sys.stdout, "reconfigure", None):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    argv = sys.argv[1:]
    if argv[:1] == ["--script"] and len(argv) == 2:
        SCRIPT = Path(argv[1]).resolve()
    elif argv:
        print("usage: test-ai-review.py [--script FILE]")
        return 1
    if not shutil.which("git"):
        print("git not found: nothing can be tested")
        return 1
    print("script under test: %s" % SCRIPT)
    got = clean_env({"GIT_DIR": "x", "GIT_WORK_TREE": "x", "GIT_INDEX_FILE": "x", "git_common_dir": "x", "ANTHROPIC_API_KEY": "x", "PATH": "p"})
    check(got == {"PATH": "p"}, "the tests' environment drops every GIT_* variable of the caller (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE …)")
    drop_git_env()                          # the module loaded in-process must not see them either
    tmp = Path(tempfile.mkdtemp(prefix="air-test-")).resolve()
    try:
        print("settings:")
        settings_checks(SCRIPT)
        runner_dir = tmp / "script outside the repository"
        runner_dir.mkdir()
        shutil.copy(str(SCRIPT), str(runner_dir / "ai-review.py"))
        git(runner_dir, "init", "-q")
        prompt_next = SCRIPT.parent / "REVIEWER_PROMPT.md"
        if prompt_next.is_file():
            shutil.copy(str(prompt_next), str(runner_dir / "REVIEWER_PROMPT.md"))
        b = Bench(tmp, runner_dir / "ai-review.py")
        spec = importlib.util.spec_from_file_location("ai_review_log_paths", str(runner_dir / "ai-review.py"))
        lp_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lp_mod)
        one, two = str(tmp / "repo one"), str(tmp / "repo two")
        lp1, lp2 = Path(lp_mod.review_log_path(one, True)), Path(lp_mod.review_log_path(two, True))
        check(lp1 != lp2 and lp1.name == "review.log" and lp2.name == "review.log",
              "outside review logs: two repositories using the same script do not overwrite each other's review.log")
        check('suffix=".log"' in (runner_dir / "ai-review.py").read_text(encoding="utf-8"),
              "atomic review.log temporary files end in .log, so a interrupted write is covered by the templates' *.log ignore rule")
        print("the child process:")
        child_checks(b)
        print("the reviewer's prompt:")
        prompt_checks(b)
        print("the run:")
        run_checks(b)
        print("no flags:")
        noflags_checks(b)
        print("the journal:")
        journal_checks(b)
    finally:
        rmtree(tmp)
    return summary()


if __name__ == "__main__":
    sys.exit(main())
