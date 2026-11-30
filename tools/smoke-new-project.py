#!/usr/bin/env python3
"""A smoke test of new-project.py (run from the Prorab package: python tools/smoke-new-project.py).

Checks in a temporary folder, for --lang en and ru:
  - the usual mode puts ai-review.py, install-hooks.py and REVIEWER_PROMPT.md into the repository;
  - --public-repo puts nothing into the repository (the scripts go to <workspace>/tools/, the templates to the draft
    <workspace>/templates/repo-draft/ with _github instead of .github), and the warnings about rewriting the templates are printed.
    No draft file holds the workspace path, a <workspace> placeholder or the method's name;
  - the divider line of AGENTS.md, CLAUDE.md and the PR template. In the usual mode every line of the template is in the repository's
    file exactly once, and the line itself is gone. With --public-repo every line above it is in the draft once and not in the rules
    file. The exception is AGENTS.md's signal section: it is in the rules file once and not in the draft, whether the template places
    it above or below the divider. Every other line below the divider (AGENTS.md, CLAUDE.md) is in <workspace>/agents/<project-slug>-rules.md
    once and not in the draft. The PR template's lower part is nowhere, and the draft has no docs/REVIEWER_PROMPT.md. A template with no
    divider line, or with a second one above or below the first, stops both modes before anything is written, and the message names
    the file and the number of such lines;
  - the words of the process (PROCESS_RX: the method's and the agents' names, the roles, no-trace mode, the workspace and its layout).
    None stands above the divider of a template (en and ru) outside the signal section, except inside a phrase that new-project.py
    removes from the draft (METHOD). None is in any file of the real public draft. No placeholder is substituted before either check.
    No template under templates/repo names new-project.py;
  - no placeholder of new-project.py's substitution list (<project-slug> among them) is left in the workspace, the repository or
    the draft (en and ru); --public-repo --force over a rules file the project filled in keeps the old one as a copy next to it
    and the memo names the copy (over the templates' own file — no copy);
  - --check-draft: a fresh draft, and a usual-mode repository (placeholders replaced), are errors (exit 1); a draft rewritten in other words
    passes; three long identical lines are only a warning; a missing folder is refused with exit code 2;
  - --public-repo without --repo, and a wrong --letter, are refused with exit code 2;
  - the Russian workspace gets the Russian tests-lock.ps1;
  - the hook text written by install-hooks.py names the installer's real path (quoted for sh: a space and a $ in it), or a placeholder when
    core.hooksPath points into a git working tree, this repository's or another's (the hook may be committed); `sh -n` accepts the hook
    if sh is installed (otherwise that check is printed as skip);
  - check-internal-words.py is in <workspace>/tools/ in both modes and never in the repository or the draft; the internal-words
    pre-push block of install-hooks.py holds no path of this machine (also with core.hooksPath inside the repository), is written
    once however often it is installed, and leaves the gitleaks pre-commit hook alone (the checks of the script itself and a real
    push through the hook are in test-check-internal-words.py);
  - the dashboard server (tools/pult/server.py): the coordinators' mail — the status line "Read until: YYYYMMDD-HHMM" (and the Russian one) sets
    the mark, newer files in coord/to-<project>/ are unread (a file of the marked minute — only if it arrived after the status was written),
    the placeholder from the status template is not a mark, a status file over 1 MiB is read from its end, a symlinked to-<name> is skipped,
    the revision (coord_rev) is stable until the list changes, a missing coord folder gives None;
  - check-lock-share.py (the lock folder on a network share has exactly one winner): a local race passes; a deliberately non-atomic
    mkdir is caught; two "machines" (two processes with their own host names) merge into one verdict; the marker check inside the
    lock flags a second run; on Windows with PowerShell the real wrapper also passes it; a missing --dir or folder is refused with exit code 2;
  - if PowerShell is installed: both tests-lock.ps1 parse (Windows PowerShell 5.1 is the strictest: the BOM matters), and the English and
    Russian copies have the same code: the same tokens in the same order. Only the code is compared — strings (messages, format strings,
    regular expressions, the C# in here-strings) and comments are skipped, so a change inside a string is NOT caught here;
  - hub-hook.py (the sample pre-receive hook of the central copy), in a temporary bare repository: a branch passes; main without
    -o merge-tree=<its tree>, with another tree, not forward or deleted is refused; forward with its tree passes; someone else's
    hook is not overwritten;
  - on Windows only: -MaxMin stops a sleeping command with exit code 124 and leaves no lock behind. It is skipped (printed as skip) when
    python is the WindowsApps alias: that python leaves the wrapper's job — run the test with a real python.
The last line is ALL PASSED or FAILED with the number of checks, failures and skips (testkit.py, shared with the other suites).
Exit code 0 — all passed, 1 — something failed (the list is printed).
"""
import argparse
import datetime as dt
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True          # no __pycache__ next to the package's tools
from testkit import check, drop_git_env, link_file, rmtree, skip, summary  # noqa: E402

SCRIPT = HERE / "new-project.py"
SCRIPTS = ("ai-review.py", "install-hooks.py", "REVIEWER_PROMPT.md")


MARK = "<!-- PROCESS-RULES-BELOW"
PLACEHOLDERS = ("<workspace>", "<рабочая папка>", "<Project>", "<project>", "<Проект>", "<проект>",
                "<path to the repository>", "<путь к репозиторию>")
METHOD = (" Method — Prorab.", " Методология — Prorab.",       # removed from the draft of an open repository
          " (Devin, Claude Code, reviewers)", " (Devin, Claude Code, ревьюеры)")
# The words of the process: none may stand above the divider of a repository template outside the signal section (the only
# allowed place is inside a METHOD phrase, which new-project.py removes from the draft), and none may be in any file of the
# real public draft. The list is this test's own, not new-project.py's: the code removes only the METHOD phrases, so a list
# taken from it would agree with it by construction. Groups: the method's name and the agents' names (case-sensitive: the
# tools' dot folders .devin/ and .claude/ in the protected files are not names of this project's agents); the roles and the
# words of review and hand-in; no-trace mode; the workspace and its layout (agents/, coord/, the backlog and rules files of
# the workspace, the hub, the dashboard, the internal-words list). "review", "report" and "workstation" are ordinary words.
# The words of a phrase may stand on two lines (\s+ between them): process_words matches the text whole, not line by line.
PROCESS_RX = re.compile("|".join([re.escape(w).replace(r"\ ", r"\s+") for w in (
    "prorab", "ai-review", "[approved]", "needs decision", "coordinator", "signal", "outbox", "second review", "verdict",
    "executor", "координатор", "сигнал", "второе ревью", "вердикт", "исполнител",
    "no-trace", "no trace", "without a trace", "без следа", "<workspace", "<рабочая папка", "backlog-<", "-rules.md",
    "internal words", "internal-words", "pult", "пульт", "dashboard")]
    + [r"\brounds?\b", r"\bраунд", r"(?-i:\bSTATE\b)", r"(?-i:\bDevin\b)", r"(?-i:\bClaude\s+Code\b)",
       r"\bworkspace", r"рабоч\w*\s+папк", r"(?<![.\w])agents/", r"(?<![.\w])coord/", r"\bhub\b", r"внутренн\w*\s+слов"]), re.I)


def load_new_project(name):
    """new-project.py as a module; sys.dont_write_bytecode, set at the top of this file, keeps a __pycache__ out of tools/."""
    spec = importlib.util.spec_from_file_location(name, str(SCRIPT))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# The signal section's heading prefixes: new-project.py's own tuple. If the module has no such tuple (or does not import),
# main() reports it first as a named failed check instead of a traceback here, and the checks that need the tuple fail by
# name; a module that does not import at all still stops the run later, where first_run_checks loads it again.
try:
    SIGNAL_HEADS, SIGNAL_HEADS_ERROR = tuple(load_new_project("np_signal_heads").SIGNAL_HEADS), ""
except Exception as e:      # noqa: BLE001 — any failure of the import is reported the same way
    SIGNAL_HEADS, SIGNAL_HEADS_ERROR = (), "%s: %s" % (type(e).__name__, e)


def process_words(lines, allowed=()):
    """The words of the process in these lines, matched over the lines joined (a phrase broken across two lines counts).
    A hit that lies wholly inside one of the `allowed` phrases doesn't count (the template check passes METHOD:
    new-project.py removes those phrases from the draft; the draft check passes nothing)."""
    text = "\n".join(lines)
    spans = []
    for p in allowed:
        i = text.find(p)
        while i >= 0:
            spans.append((i, i + len(p)))
            i = text.find(p, i + 1)
    return sorted({re.sub(r"\s+", " ", m.group(0).lower()) for m in PROCESS_RX.finditer(text)
                   if not any(a <= m.start() and m.end() <= b for a, b in spans)})


def parts_of(path):
    """(the lines above the divider, the lines below it) of a template; blank lines and lines the template repeats are left out."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    i = next((k for k, x in enumerate(lines) if x.startswith(MARK)), len(lines))
    once = [x for x in lines if x.strip() and lines.count(x) == 1]
    return [x for x in lines[:i] if x in once], [x for x in lines[i + 1:] if x in once]


def signal_span(lines):
    """(start, end) of AGENTS.md's signal section; the divider line ends it just as the next heading does."""
    st = next((i for i, x in enumerate(lines) if x.lower().startswith(SIGNAL_HEADS)), None)
    if st is None:
        return None
    en = next((i for i in range(st + 1, len(lines)) if lines[i].startswith("## ") or lines[i].startswith(MARK)), len(lines))
    return st, en


def times(line, result_lines, drop=()):
    """How many lines of a result are this template line (a placeholder stands for whatever replaced it)."""
    for d in drop:
        line = line.replace(d, "")
    rx = re.compile("^" + ".*".join(re.escape(x) for x in re.split("|".join(re.escape(p) for p in PLACEHOLDERS), line)) + "$")
    return sum(1 for x in result_lines if rx.match(x))


def lines_at(path):
    return Path(path).read_text(encoding="utf-8").splitlines() if Path(path).is_file() else []


def closed_pult_url():
    """A loopback URL that is overwhelmingly unlikely to be a real dashboard: tests must never write to the user's running one."""
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return "http://127.0.0.1:%d" % sock.getsockname()[1]
    finally:
        sock.close()


def run(args, input_text=None):
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PRORAB_PULT_URL=closed_pult_url())
    p = subprocess.run([sys.executable, str(SCRIPT)] + args, input=input_text.encode("utf-8") if input_text is not None else None,
                       capture_output=True, env=env)
    return p.returncode, p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")


SUBST_NAMES = ("<Project>", "<project>", "<Проект>", "<проект>", "<project-slug>")        # new-project.py replaces these
SUBST_WS = ("<workspace>", "<рабочая папка>")
SUBST_REPO = ("<path to the repository>", "<путь к репозиторию>")                     # only in the workspace's files
TEXT_EXT = {".md", ".yml", ".yaml", ".txt", ".json", ".gitignore"}                     # the files new-project.py substitutes in


def left_placeholders(root, keys):
    """[(file, placeholder)]: the files new-project.py substitutes in that still hold one of `keys`."""
    return [(p.relative_to(root).as_posix(), k) for p, t in texts(root)
            if p.suffix in TEXT_EXT or p.name.startswith(".") or p.suffix == "" for k in keys if k in t]


def texts(root):
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and ".git" not in p.parts:
            try:
                yield p, p.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                pass


PS_PARSE = r'''param([string]$Path)
$e = $null; $t = $null
[void][System.Management.Automation.Language.Parser]::ParseFile($Path, [ref]$t, [ref]$e)
if ($e.Count) { $e | ForEach-Object { "line $($_.Extent.StartLineNumber): $($_.Message)" }; exit 1 }
exit 0
'''
PS_TOK = r'''param([string]$A, [string]$B)
function T($p) {
    $e = $null
    $src = [IO.File]::ReadAllText($p, [Text.Encoding]::UTF8)
    [System.Management.Automation.PSParser]::Tokenize($src, [ref]$e) |
        Where-Object { $_.Type -notin 'Comment', 'String', 'NewLine', 'LineContinuation' } |
        ForEach-Object { [pscustomobject]@{ Text = "$($_.Type):$($_.Content)"; Line = $_.StartLine } }
}
# position by position: Compare-Object would only compare the sets of tokens, not their order
$ta = @(T $A); $tb = @(T $B)
for ($i = 0; $i -lt [Math]::Max($ta.Count, $tb.Count); $i++) {
    $x = if ($i -lt $ta.Count) { $ta[$i] } else { $null }
    $y = if ($i -lt $tb.Count) { $tb[$i] } else { $null }
    if ($null -eq $x -or $null -eq $y -or $x.Text -cne $y.Text) {
        "token $i differs: first copy line $(if ($x) { $x.Line } else { 'end' }) '$(if ($x) { $x.Text })'; second copy line $(if ($y) { $y.Line } else { 'end' }) '$(if ($y) { $y.Text })'"
        exit 1
    }
}
exit 0
'''


def run_limited(cmd, env, limit=120):
    """subprocess.run with a time limit: a hang becomes a failed check (None), not a traceback."""
    try:
        return subprocess.run(cmd, capture_output=True, env=env, timeout=limit)
    except subprocess.TimeoutExpired:
        return None


def hooks_checks(tmp):
    """install-hooks.py: the hook names the installer's real path, quoted for sh; with a hooks folder inside the repository — a placeholder."""
    if not shutil.which("git"):
        skip("install-hooks checks: git not found")
        return
    d = tmp / "hk dir $x"                      # a space and a dollar in the installer's path
    d.mkdir()
    shutil.copy(HERE / "install-hooks.py", d / "install-hooks.py")
    spec = importlib.util.spec_from_file_location("install_hooks_smoke", str(d / "install-hooks.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sh = shutil.which("sh")
    check("tools/gitleaks" not in mod.HOOK_BLOCK and "prorab.gitleaks" in mod.HOOK_BLOCK,
          "gitleaks hook: the binary is looked for in the clone's prorab.gitleaks setting or PATH, never in tools/gitleaks of the repository")
    check(not mod._inside(mod.gitleaks_cache_dir(), str(tmp)),
          "gitleaks cache: the download folder is outside the repository being connected")
    want = str(d / "install-hooks.py").replace("\\", "/").replace("$", "\\$")
    saved = {k: os.environ.get(k) for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "GIT_CEILING_DIRECTORIES")}
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull    # this machine's own core.hooksPath must not leak into the cases
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    os.environ["GIT_CEILING_DIRECTORIES"] = str(tmp.parent)   # git does not look for a repository above the temp folder: it may itself lie inside one
    try:
        def make(name, hooks_path=None, hook_before=None):
            r = tmp / name
            r.mkdir()
            subprocess.run(["git", "init", "-q", str(r)], check=True, capture_output=True)
            if hooks_path:
                subprocess.run(["git", "-C", str(r), "config", "core.hooksPath", hooks_path], check=True, capture_output=True)
            if hook_before is not None:                  # an existing hook (hooks_path is relative to the repository; none — git's own folder)
                hdir = r / (hooks_path or ".git/hooks")
                hdir.mkdir(parents=True, exist_ok=True)
                with open(str(hdir / "pre-commit"), "w", encoding="utf-8", newline="\n") as f:
                    f.write(hook_before)
            root = os.path.abspath(mod._git(str(r), "rev-parse", "--show-toplevel")[1])
            _, hook = mod.install(root)
            text = Path(hook).read_text(encoding="utf-8")
            syntax = None if sh is None else subprocess.run([sh, "-n", hook], capture_output=True).returncode == 0
            return text, syntax

        def syntax_ok(syntax, what):
            if syntax is None:
                skip("%s: sh not found" % what)
            else:
                check(syntax, what)
        text, syntax = make("hk-plain")
        check('(python \\"%s\\")' % want in text, "hook text: the installer's real path, quoted for sh (a space and a $ in it)")
        syntax_ok(syntax, "hook text: sh -n accepts the hook")
        text, syntax = make("hk-inrepo", ".githooks")
        check("(python <path to install-hooks.py>)" in text and "hk dir" not in text,
              "core.hooksPath inside the repository: a placeholder, no path of this machine in the hook")
        syntax_ok(syntax, "hook with the placeholder: sh -n accepts it")
        other = tmp / "hk-dotfiles"                 # another repository that holds the hooks folder
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True, capture_output=True)
        text, syntax = make("hk-other-repo", str(other / "hooks"))
        check("(python <path to install-hooks.py>)" in text and "hk dir" not in text,
              "core.hooksPath inside another repository: a placeholder too")
        syntax_ok(syntax, "hook in another repository: sh -n accepts it")
        broken = tmp / "hk-broken"                  # git refuses here for a reason other than "not a repository": the safe answer is the placeholder
        broken.mkdir()
        (broken / ".git").write_text("garbage\n", encoding="utf-8")
        text, _ = make("hk-broken-hooks", str(broken / "hooks"))
        check("(python <path to install-hooks.py>)" in text and "hk dir" not in text,
              "git refuses to say whether the hooks folder is in a repository: a placeholder (the safe default)")
        old_block = mod.HOOK_BLOCK.replace("@INSTALLER@", 'python \\"/old path/install-hooks.py\\"')
        text, syntax = make("hk-reinstall", ".githooks", hook_before="#!/bin/sh\necho user-line\n" + old_block)
        check("/old path/" not in text and "(python <path to install-hooks.py>)" in text and text.count(mod.BEGIN_MARK) == 1 and "echo user-line" in text,
              "a re-install over an old block with a real path: the block is replaced by the placeholder, the user's line stays")
        check(text.count(mod.BEGIN_MARK) == 1 and text.index(mod.BEGIN_MARK) < text.index("echo user-line"),
              "a re-install: the block stays before the user's line (an early exit of a neighbouring gate must not skip the secrets scan)")
        syntax_ok(syntax, "re-installed hook: sh -n accepts it")
        text, syntax = make("hk-default-folder", hook_before="#!/bin/sh\necho user-line\n")
        check('(python \\"%s\\")' % want in text and "echo user-line" in text and text.index(mod.BEGIN_MARK) < text.index("echo user-line"),
              "an existing hook in git's default hooks folder: the block goes before the user's line, with the real path")
        syntax_ok(syntax, "hook in the default folder: sh -n accepts it")
        if mod._in_work_tree(str(tmp)):
            skip("core.hooksPath outside every repository: git ignored GIT_CEILING_DIRECTORIES and the temp folder is inside a git working tree")
        else:
            text, syntax = make("hk-outside", str(tmp / "hk-global-hooks"))
            check('(python \\"%s\\")' % want in text, "core.hooksPath outside every repository: the real path again")
            syntax_ok(syntax, "hook with the real path: sh -n accepts it")
        # the binary path is this clone's git config, not the hook text; --no-gitleaks is an explicit no-secrets-hook setup
        r = tmp / "hk-gl-config"
        r.mkdir()
        subprocess.run(["git", "init", "-q", str(r)], check=True, capture_output=True)
        root = os.path.abspath(mod._git(str(r), "rev-parse", "--show-toplevel")[1])
        fake_gl = str(tmp / "hk cached gitleaks" / "gitleaks.exe")
        mod.install(root, fake_gl)
        got = mod._git(root, "config", "--local", "--get", "prorab.gitleaks")[1]
        want_gl = fake_gl.replace("\\", "/") if os.sep == "\\" else fake_gl
        hook_text = (Path(mod.hooks_dir(root)) / "pre-commit").read_text(encoding="utf-8")
        check(got.replace("\\", "/") == want_gl.replace("\\", "/") and fake_gl not in hook_text,
              "gitleaks install: the binary path goes to the clone's prorab.gitleaks config, not into the hook")
        inside_gl = Path(root) / "gitleaks.exe"
        inside_gl.write_text("not a binary\n", encoding="utf-8")
        old_which = mod.shutil.which
        try:
            mod.shutil.which = lambda name: str(inside_gl) if name == "gitleaks" else old_which(name)
            try:
                mod.ensure_gitleaks(root)
                inside_err = ""
            except RuntimeError as e:
                inside_err = str(e)
        finally:
            mod.shutil.which = old_which
        check("inside the repository" in inside_err, "gitleaks on PATH inside the repository: refused as repository-controlled")
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        hook_file = Path(mod.hooks_dir(root)) / "pre-commit"
        before = hook_file.read_text(encoding="utf-8")
        q = subprocess.run([sys.executable, str(d / "install-hooks.py"), "--no-gitleaks"], cwd=str(r), env=env, capture_output=True)
        qout = q.stdout.decode("utf-8", "replace") + q.stderr.decode("utf-8", "replace")
        check(q.returncode == 0 and "--no-gitleaks" in qout,
              "install-hooks --no-gitleaks: exit 0, the deliberate skip is printed")
        check(hook_file.read_text(encoding="utf-8") == before,
              "install-hooks --no-gitleaks: an existing pre-commit hook is not rewritten")
        r2 = tmp / "hk-no-gitleaks"
        r2.mkdir()
        subprocess.run(["git", "init", "-q", str(r2)], check=True, capture_output=True)
        q = subprocess.run([sys.executable, str(d / "install-hooks.py"), "--no-gitleaks"], cwd=str(r2), env=env, capture_output=True)
        check(q.returncode == 0 and not (Path(mod.hooks_dir(os.path.abspath(str(r2)))) / "pre-commit").exists(),
              "install-hooks --no-gitleaks in a fresh clone: no pre-commit hook is written")
        if sys.platform == "win32":
            old_which, old_cache, old_stdin = mod.shutil.which, mod.gitleaks_cache_dir, sys.stdin
            cache = tmp / "hk missing cache"
            try:
                mod.shutil.which = lambda name: None if name == "gitleaks" else old_which(name)
                mod.gitleaks_cache_dir = lambda: str(cache)
                sys.stdin = io.StringIO("n\n")
                import contextlib
                with contextlib.redirect_stdout(io.StringIO()) as asked:
                    try:
                        mod.ensure_gitleaks(root)
                        err = ""
                    except RuntimeError as e:
                        err = str(e)
                check("? [y/N]" in asked.getvalue() and "not confirmed" in err and "--no-gitleaks" in err and not cache.exists(),
                      "gitleaks missing, no --no-gitleaks: the installer stops with a question and downloads nothing on refusal")
            finally:
                mod.shutil.which, mod.gitleaks_cache_dir, sys.stdin = old_which, old_cache, old_stdin
        else:
            skip("gitleaks missing on Windows: the download question is Windows-only (other platforms are told to install it or use --no-gitleaks)")
        # the internal-words pre-push block: a constant text, the paths live in the clone's git config
        words = tmp / "hk words dir" / "words.txt"
        words.parent.mkdir()
        words.write_text("# an invented word\nzorblax\n", encoding="utf-8")
        script = str(HERE / "check-internal-words.py")
        for name, hooks_path in (("hk-iw-plain", None), ("hk-iw-inrepo", ".githooks")):
            r = tmp / name
            r.mkdir()
            subprocess.run(["git", "init", "-q", str(r)], check=True, capture_output=True)
            if hooks_path:
                subprocess.run(["git", "-C", str(r), "config", "core.hooksPath", hooks_path], check=True, capture_output=True)
            root = os.path.abspath(mod._git(str(r), "rev-parse", "--show-toplevel")[1])
            mod.install(root)
            before = (Path(mod.hooks_dir(root)) / "pre-commit").read_text(encoding="utf-8")
            mod.install_words(root, str(words), script)
            _, hook, _ = mod.install_words(root, str(words), script)
            text = Path(hook).read_text(encoding="utf-8")
            where = "core.hooksPath inside the repository" if hooks_path else "git's default hooks folder"
            check(Path(hook).name == "pre-push" and Path(hook).parent == Path(mod.hooks_dir(root)) and text.count(mod.IW_BEGIN_MARK) == 1,
                  "internal-words block, %s: written once into pre-push, however often it is installed" % where)
            check("hk words dir" not in text and "hk dir" not in text and str(tmp).replace("\\", "/") not in text.replace("\\", "/")
                  and text == mod.IW_HEADER + mod.IW_BLOCK,
                  "internal-words block, %s: the constant text, no path of this machine in the hook" % where)
            got = mod._git(root, "config", "--local", "--get", "internalwords.list")[1]
            check(got.replace("\\", "/") == os.path.abspath(str(words)).replace("\\", "/"), "internal-words block, %s: the list's path is in the clone's git config" % where)
            check((Path(mod.hooks_dir(root)) / "pre-commit").read_text(encoding="utf-8") == before,
                  "internal-words block, %s: the gitleaks pre-commit hook is left as it was" % where)
            syntax_ok(None if sh is None else subprocess.run([sh, "-n", hook], capture_output=True).returncode == 0,
                      "internal-words block, %s: sh -n accepts the hook" % where)
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def hub_hook_checks(tmp):
    """tools/hub-hook.py, the sample pre-receive hook of the central copy, in a temporary bare repository: a branch passes; main —
    created or moved only forward and only with -o merge-tree=<its tree>; never deleted."""
    if not shutil.which("git"):
        skip("hub hook: git not found")
        return
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", GIT_TERMINAL_PROMPT="0", PYTHONIOENCODING="utf-8")

    def g(cwd, *args):
        p = subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false"] + list(args), cwd=str(cwd), env=env, capture_output=True)
        return p.returncode, p.stdout.decode("utf-8", "replace").strip(), p.stderr.decode("utf-8", "replace")

    def hh(*args):
        p = subprocess.run([sys.executable, str(HERE / "hub-hook.py")] + list(args), env=env, capture_output=True)
        return p.returncode, p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")

    def commit(name):
        (w / name).write_text(name + "\n", encoding="utf-8")
        g(w, "add", "--", name)
        g(w, "commit", "-q", "-m", name)
        return g(w, "rev-parse", "HEAD")[1], g(w, "rev-parse", "HEAD^{tree}")[1]

    def hub_main():
        return g(hub, "rev-parse", "--verify", "--quiet", "refs/heads/main")[1]
    root = tmp / "hub hook"
    hub, w = root / "hub.git", root / "work"
    w.mkdir(parents=True)
    g(root, "init", "-q", "--bare", "-b", "main", str(hub))
    g(w, "init", "-q", "-b", "main")
    g(w, "remote", "add", "hub", str(hub))
    commit("root")
    g(w, "push", "-q", "hub", "main")                       # main exists before the hook, as on a real central copy
    code, out = hh("--install", str(hub))
    hook = hub / "hooks" / "pre-receive"
    check(code == 0 and hook.is_file() and b"\r" not in hook.read_bytes() and g(hub, "config", "--get", "receive.advertisePushOptions")[1] == "true",
          "hub hook: --install writes hooks/pre-receive with LF line endings and sets receive.advertisePushOptions [%s]" % out.strip()[-120:])
    sh = shutil.which("sh")
    if sh:
        check(subprocess.run([sh, "-n", str(hook)], capture_output=True).returncode == 0, "hub hook: sh -n accepts the hook")
    else:
        skip("hub hook: sh -n — sh is not on PATH (git brings its own sh for the pushes below)")
    g(w, "checkout", "-q", "-b", "topic")
    head, tree = commit("topic")
    code, _, err = g(w, "push", "hub", "topic")
    check(code == 0 and g(hub, "rev-parse", "topic")[1] == head, "hub hook: a push of a branch goes through [%s]" % err.strip()[-120:])
    g(w, "checkout", "-q", "main")
    g(w, "merge", "-q", "--ff-only", "topic")
    before = hub_main()
    code, _, err = g(w, "push", "hub", "main")
    check(code != 0 and "merge-tree" in err and hub_main() == before, "hub hook: main without the merge text's sign is refused [%s]" % err.strip()[-120:])
    code, _, err = g(w, "push", "-o", "merge-tree=" + g(w, "rev-parse", "HEAD~1^{tree}")[1], "hub", "main")
    check(code != 0 and "names the tree" in err and hub_main() == before, "hub hook: main with the sign of another tree is refused [%s]" % err.strip()[-120:])
    code, _, err = g(w, "push", "-o", "merge-tree=" + tree, "hub", "main")
    check(code == 0 and hub_main() == head, "hub hook: main forward with -o merge-tree=<its tree> goes through [%s]" % err.strip()[-160:])
    commit("forward")
    code, _, err = g(w, "push", "hub", "HEAD:refs/heads/MAIN")
    check(code != 0 and "merge-tree" in err and hub_main() == head,
          "hub hook: main in other letter case (refs/heads/MAIN — the same file on Windows or a share) needs the sign too [%s]" % err.strip()[-120:])
    g(w, "reset", "-q", "--hard", "HEAD~1")
    g(w, "reset", "-q", "--hard", "HEAD~1")
    _, tree2 = commit("rewritten")
    code, _, err = g(w, "push", "--force", "-o", "merge-tree=" + tree2, "hub", "main")
    check(code != 0 and "only forward" in err and hub_main() == head, "hub hook: main not forward (a force push), even with the sign, is refused [%s]" % err.strip()[-120:])
    code, _, err = g(w, "push", "-o", "merge-tree=" + tree, "hub", ":main")
    check(code != 0 and "deleting" in err and hub_main() == head, "hub hook: deleting main, even with the sign, is refused [%s]" % err.strip()[-120:])
    code, _, err = g(w, "push", "hub", ":topic")
    check(code == 0 and not g(hub, "rev-parse", "--verify", "--quiet", "refs/heads/topic")[1], "hub hook: deleting another branch goes through")
    # main created on an empty central copy: only with the option, and it must name the pushed commit's tree
    empty = root / "empty.git"
    g(root, "init", "-q", "--bare", str(empty))
    code, out = hh("--install", str(empty))
    check(code == 0, "hub hook: --install on an empty central copy works [%s]" % out.strip()[-120:])
    w2 = root / "work empty"
    w2.mkdir()
    g(w2, "init", "-q", "-b", "main")
    g(w2, "remote", "add", "hub", str(empty))
    (w2 / "first").write_text("first\n", encoding="utf-8")
    g(w2, "add", "--", "first")
    g(w2, "commit", "-q", "-m", "first")
    ehead, etree = g(w2, "rev-parse", "HEAD")[1], g(w2, "rev-parse", "HEAD^{tree}")[1]
    nom = lambda: g(empty, "rev-parse", "--verify", "--quiet", "refs/heads/main")[1] == ""
    code, _, err = g(w2, "push", "hub", "main")
    check(code != 0 and "merge-tree" in err and nom(), "hub hook: creating main without the sign is refused [%s]" % err.strip()[-120:])
    code, _, err = g(w2, "push", "-o", "merge-tree=" + "0" * 40, "hub", "main")
    check(code != 0 and "names the tree" in err and nom(),
          "hub hook: creating main with the sign of another tree is refused [%s]" % err.strip()[-120:])
    code, _, err = g(w2, "push", "-o", "merge-tree=" + etree, "hub", "main")
    check(code == 0 and g(empty, "rev-parse", "main")[1] == ehead,
          "hub hook: creating main with -o merge-tree=<its tree> goes through [%s]" % err.strip()[-160:])
    decoy = root / "decoy.git"
    g(root, "init", "-q", "--bare", str(decoy))
    p = subprocess.run([sys.executable, str(HERE / "hub-hook.py"), "--install", str(hub)], capture_output=True,
                       env=dict(env, GIT_DIR=str(decoy)))
    check(p.returncode == 0 and not (decoy / "hooks" / "pre-receive").exists() and g(decoy, "config", "--get", "receive.advertisePushOptions")[1] == "",
          "hub hook: installing again over its own hook works, and a GIT_DIR of the caller does not send it into another repository")
    other = root / "other.git"
    g(root, "init", "-q", "--bare", str(other))
    foreign = other / "hooks" / "pre-receive"
    foreign.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    p = subprocess.run([sys.executable, str(HERE / "hub-hook.py"), "--install", str(other)], env=env, capture_output=True)
    check(p.returncode == 1 and b"pre-receive" in p.stderr and p.stdout == b""
          and foreign.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n",
          "hub hook: someone else's pre-receive hook is not overwritten, --install refuses on stderr (not stdout) and names it")
    linked = root / "linked.git"
    g(root, "init", "-q", "--bare", str(linked))
    prey = root / "prey-target.sh"
    prey.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    lref = linked / "hooks" / "pre-receive"
    if not link_file(lref, prey):
        skip("hub hook: --install over a link at hooks/pre-receive — no file link can be made here")
    else:
        try:
            p = subprocess.run([sys.executable, str(HERE / "hub-hook.py"), "--install", str(linked)], env=env, capture_output=True)
            check(p.returncode == 1 and b"link" in p.stderr and p.stdout == b""
                  and lref.is_symlink() and prey.read_text(encoding="utf-8") == "#!/bin/sh\nexit 0\n",
                  "hub hook: --install over a link at hooks/pre-receive is refused on stderr — the write would land in its target")
        finally:
            os.unlink(str(lref))
    p = subprocess.run([sys.executable, str(HERE / "hub-hook.py"), "--install", str(w)], env=env, capture_output=True)
    check(p.returncode == 1 and b"bare" in p.stderr and p.stdout == b"",
          "hub hook: a working copy (not a bare repository) is refused — on stderr")
    redirected = root / "redirected.git"
    g(root, "init", "-q", "--bare", str(redirected))
    g(redirected, "config", "core.hooksPath", str(root / "elsewhere"))
    p = subprocess.run([sys.executable, str(HERE / "hub-hook.py"), "--install", str(redirected)], env=env, capture_output=True)
    check(p.returncode == 1 and b"core.hooksPath" in p.stderr and p.stdout == b""
          and not (redirected / "hooks" / "pre-receive").exists() and not (root / "elsewhere").exists(),
          "hub hook: core.hooksPath is set — git would not run hooks/pre-receive: --install refuses on stderr and writes nothing")
    p = subprocess.run([sys.executable, str(HERE / "hub-hook.py"), "--print"], env=env, capture_output=True)
    check(p.returncode == 0 and p.stdout.startswith(b"#!/bin/sh") and b"merge-tree=" in p.stdout and b"\r" not in p.stdout,
          "hub hook: --print shows the hook's text, with LF line endings on every system")
    gcfg = root / "global with hooksPath"
    gcfg.write_text("[core]\n\thooksPath = %s\n" % (root / "global hooks").as_posix(), encoding="utf-8")
    third = root / "third.git"
    g(root, "init", "-q", "--bare", str(third))
    p = subprocess.run([sys.executable, str(HERE / "hub-hook.py"), "--install", str(third)], capture_output=True,
                       env=dict(env, GIT_CONFIG_GLOBAL=str(gcfg)))
    check(p.returncode == 1 and b"core.hooksPath" in p.stderr and p.stdout == b"" and not (third / "hooks" / "pre-receive").exists(),
          "hub hook: a core.hooksPath in the caller's global configuration is seen too — --install refuses (on stderr)")


def powershell_checks(tmp):
    """The lock scripts: they parse, the two copies share their code, and (Windows) -MaxMin really stops a command."""
    en, ru = HERE / "tests-lock.ps1", HERE.parent / "ru" / "tools" / "tests-lock.ps1"
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if not ps:
        skip("PowerShell checks: powershell/pwsh not found")
        return
    base = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"]
    (tmp / "parse.ps1").write_text(PS_PARSE, encoding="utf-8")
    (tmp / "tok.ps1").write_text(PS_TOK, encoding="utf-8")
    for f in (en, ru):
        r = subprocess.run(base + [str(tmp / "parse.ps1"), str(f)], capture_output=True)
        check(r.returncode == 0, "%s parses in %s %s" % (f.relative_to(HERE.parent), Path(ps).name, r.stdout.decode("utf-8", "replace")[:200]))
    r = subprocess.run(base + [str(tmp / "tok.ps1"), str(en), str(ru)], capture_output=True)
    check(r.returncode == 0, "tests-lock.ps1 en and ru: the same code token by token, in the same order (strings and comments are not compared) %s" % r.stdout.decode("utf-8", "replace")[:300])
    locks = tmp / "locks"
    locks.mkdir(exist_ok=True)
    env = dict(os.environ, PRORAB_LOCKDIR=str(locks))
    # bad numbers are refused with exit 2 before the lock is touched (so on any OS): below the bound, NaN, infinity
    for f in (en, ru):
        for opt, val in (("-CheckSec", "0.1"), ("-CheckSec", "NaN"), ("-StaleMin", "NaN"), ("-BeatSec", "Infinity"), ("-PollSec", "nan"), ("-StaleMin", "-Infinity"), ("-PollSec", "NaN"), ("-StaleMin", "Infinity"),
                         ("-LegacyStaleMin", "NaN"), ("-LegacyStaleMin", "Infinity"), ("-MaxMin", "Infinity"), ("-MaxMin", "-Infinity"), ("-MaxMin", "NaN")):
            r = run_limited(base + [str(f), "-Who", "smoke test", opt, val, "--", sys.executable, "-c", "pass"], env, limit=60)
            check(r is not None and r.returncode == 2, "%s %s %s is refused with exit 2 (got %s)" % (f.relative_to(HERE.parent), opt, val, r.returncode if r else "a hang"))
    if os.name != "nt":
        skip("-MaxMin run: the lock needs Windows")
        return
    if "windowsapps" in sys.executable.lower():
        skip("-MaxMin run: python is the WindowsApps alias, which leaves the wrapper's job (the wrapper handles only `python` by name) — run the test with a real python")
        return
    t0 = time.time()
    r = run_limited(base + [str(en), "-Who", "smoke test", "-MaxMin", "0.05", "--", sys.executable, "-c", "import time; time.sleep(60)"], env)
    if r is None:
        check(False, "-MaxMin 0.05: the wrapper did not return in 120 s — the command left the job (python from WindowsApps does that: run the test with a real python)")
        return
    check(r.returncode == 124 and time.time() - t0 < 40, "-MaxMin 0.05 stops a sleeping command: exit 124 in %.0f s (got %s)" % (time.time() - t0, r.returncode))
    check(not any(locks.iterdir()), "-MaxMin: the lock is released after the stop")
    check(b"released, code 124" in r.stderr, "-MaxMin: the line about releasing the lock says code 124")
    r = run_limited(base + [str(en), "-Who", "smoke test", "-MaxMin", "0.0", "--", sys.executable, "-c", "pass"], env)
    check(r is not None and r.returncode == 0, "-MaxMin 0.0 means no limit: a quick command exits 0 (got %s)" % (r.returncode if r else "a hang"))
    r = run_limited(base + [str(en), "-Who", "smoke test", "-MaxMin", "0.001", "--", sys.executable, "-c", "pass"], env)
    check(r is not None and r.returncode == 2, "-MaxMin 0.001 (below the lower bound) is refused with exit 2 (got %s)" % (r.returncode if r else "a hang"))
    lock_wait_check(base, en, env, locks, tmp)


def pult_checks(tmp):
    """The coordinators' mail of the dashboard server: scan_coord() on a workspace made by new-project.py."""
    prev = os.environ.get("PULT_COORD")
    os.environ.pop("PULT_COORD", None)
    try:
        spec = importlib.util.spec_from_file_location("pult_server_smoke", HERE / "pult" / "server.py")
        srv = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(srv)
    except Exception as e:  # noqa: BLE001 - any failure to import is a failed check
        check(False, "pult/server.py imports (%s)" % e)
        return
    finally:
        if prev is not None:
            os.environ["PULT_COORD"] = prev
        shutil.rmtree(HERE / "pult" / "__pycache__", ignore_errors=True)
    for lang in ("en", "ru"):
        ws, repo = tmp / lang / "pult-ws", tmp / lang / "pult-repo"
        repo.mkdir(parents=True, exist_ok=True)
        code, _ = run(["--name", "Demo", "--workspace", str(ws), "--repo", str(repo), "--letter", "d", "--lang", lang])
        check(code == 0, "pult mail (%s): a workspace is made" % lang)
        srv.COORD = ws / "coord"
        got = srv.scan_coord()
        check(got is not None and [(c["project"], c["files"], c["mark"], c["count"]) for c in got] == [("demo", 0, None, 0)],
              "pult mail (%s): a new workspace has an empty inbox and no mark (the template placeholder is not a mark) %s" % (lang, got))
        inbox = ws / "coord" / "to-demo"
        for n in ("20261110-0900-a-one.md", "20261112-1000-a-two.md", "20261116-1800-a-three.md", "notes.txt", ".gitkeep"):
            (inbox / n).write_text("x\n", encoding="utf-8")
        got = srv.scan_coord()
        check(got is not None and got[0]["files"] == 3 and got[0]["mark"] is None and got[0]["count"] == 0,
              "pult mail (%s): messages and no mark - not counted as unread, other file names are ignored %s" % (lang, got))
        status = ws / "coord" / "status" / "demo.md"
        word = "Read until" if lang == "en" else "Прочитано до"
        # both line endings: a status file saved on Windows has CRLF (the first version of the scan did not find the mark there)
        for eol, line in [(e, l) for e in ("\n", "\r\n") for l in ("%s: 20261112-1000" % word, "- %s: `20261112-1000`" % word, "> %s: 20261112-1000  " % word)]:
            status.write_bytes(("# Status%s%s%s%s" % (eol, eol, line, eol)).encode("utf-8"))
            got = srv.scan_coord()
            check(got is not None and got[0]["mark"] == "20261112-1000" and got[0]["count"] == 1 and got[0]["unread"] == ["20261116-1800-a-three.md"],
                  "pult mail (%s): the mark %r with line ending %r leaves only the newer file unread %s" % (lang, line, eol, got))
        status.write_bytes(("%s: 20261116-1800\r\n" % word).encode("utf-8"))
        got = srv.scan_coord()
        check(got is not None and got[0]["count"] == 0 and got[0]["unread"] == [], "pult mail (%s): the mark on the last file - nothing unread %s" % (lang, got))
        status.write_bytes(("%s: 20261101-0000\r\n%s: 20261112-1000\r\n" % (word, word)).encode("utf-8"))
        got = srv.scan_coord()
        check(got is not None and got[0]["mark"] == "20261112-1000", "pult mail (%s): the last mark line wins (CRLF) %s" % (lang, got))
        status.write_text("%s: 20261101-0000\n%s: 20261112-1000\n" % (word, word), encoding="utf-8")
        got = srv.scan_coord()
        check(got is not None and got[0]["mark"] == "20261112-1000", "pult mail (%s): the last mark line wins %s" % (lang, got))
        digest = srv.build_digest({}, 1, [], time.time(), None, got)
        check(("20261116-1800-a-three.md" in digest) and ("demo" in digest), "pult mail (%s): the unread file is in the digest" % lang)
    # a hand-made coord folder: the same-minute rule, the size cap, symlinks, the revision, the digest without a mark
    coord = tmp / "pult-coord"
    (coord / "to-x").mkdir(parents=True)
    (coord / "status").mkdir()
    srv.COORD = coord
    msg = coord / "to-x" / "20261116-1800-a-three.md"
    msg.write_text("x\n", encoding="utf-8")
    status = coord / "status" / "x.md"
    status.write_text("Read until: 20261116-1800\n", encoding="utf-8")
    now = time.time()
    os.utime(msg, (now - 100, now - 100))
    os.utime(status, (now - 50, now - 50))
    got = srv.scan_coord()
    check(got is not None and got[0]["count"] == 0, "pult mail: a file of the marked minute that is older than the status file counts as read %s" % got)
    os.utime(msg, (now, now))
    got = srv.scan_coord()
    check(got is not None and got[0]["count"] == 1 and got[0]["unread"] == [msg.name],
          "pult mail: a file of the marked minute that arrived after the status file was written counts as unread %s" % got)
    big = "".join("line %d of a long status file\n" % i for i in range(60000))      # over 1 MiB
    check(len(big.encode("utf-8")) > srv.MAIL_STATUS_MAX, "pult mail: the test status file is over the size cap")
    status.write_text(big + "- Read until: 20261116-1800\n", encoding="utf-8")
    os.utime(msg, (now - 100, now - 100))
    got = srv.scan_coord()
    check(got is not None and got[0]["mark"] == "20261116-1800", "pult mail: the mark at the end of a status file over the size cap is read %s" % got)
    status.write_text("Read until: 20261116-1800\n" + big, encoding="utf-8")
    got = srv.scan_coord()
    check(got is not None and got[0]["mark"] is None, "pult mail: only the end of a status file over the size cap is read (a mark at its start is not) %s" % got)
    status.write_bytes((big + "- Read until: 20261116-1800\n").replace("\n", "\r\n").encode("utf-8"))
    got = srv.scan_coord()
    check(got is not None and got[0]["mark"] == "20261116-1800", "pult mail: the mark at the end of a CRLF status file over the size cap is read %s" % got)
    status.write_text("Read until: 20261116-1800\n", encoding="utf-8")
    try:
        os.symlink(str(coord / "to-x"), str(coord / "to-link"), target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError):
        skip("pult mail: symlinks cannot be made here")
    else:
        check([c["project"] for c in srv.scan_coord()] == ["x"], "pult mail: a symlink to-<name> is not followed")
    old_every, old_mail = srv.MAIL_EVERY, dict(srv._mail)
    srv.MAIL_EVERY = 0
    try:
        srv._mail["at"] = 0.0
        srv.check_coord()
        first = srv._mail["cur"]
        srv._mail["at"] = 0.0
        srv.check_coord()
        check(first[1] and srv._mail["cur"] == first, "pult mail: the revision is the same while nothing changes %s" % (first,))
        (coord / "to-x" / "20261117-0900-a-four.md").write_text("x\n", encoding="utf-8")
        srv._mail["at"] = 0.0
        srv.check_coord()
        check(srv._mail["cur"][1] != first[1] and srv._mail["cur"][0][0]["count"] == 1, "pult mail: a new file changes the revision %s" % (srv._mail["cur"],))
    finally:
        srv.MAIL_EVERY = old_every
        srv._mail.clear()
        srv._mail.update(old_mail)
    status.write_text("# no mark here\n", encoding="utf-8")
    got = srv.scan_coord()
    digest = srv.build_digest({}, 1, [], time.time(), None, got)
    check(got is not None and got[0]["mark"] is None and "Read until" in digest and "status/x.md" in digest,
          "pult mail: files and no mark - the digest says which line is missing")
    srv.COORD = tmp / "no-such-coord"
    check(srv.scan_coord() is None, "pult mail: no coord folder - None (the card stays hidden)")
    # steps: "ask ... steps" marks the card, so its texts open one at a time on the page
    ops = srv.compact_to_ops('ask zz001 "Steps card" when=now steps\nask zz002 "Plain card" when=now\nend\n', {})
    by = {o.get("path"): o.get("data", {}) for o in ops}
    check(by.get("asks/zz001", {}).get("steps") is True and "steps" not in by.get("asks/zz002", {"steps": 1}),
          "pult steps: 'ask ... steps' sets steps on the card, a card without the flag gets none %s" % by)
    ops = srv.compact_to_ops('ask zz003 "Steps" when=now\nask zz004 "T" steps=0\nend\n', {})
    by = {o.get("path"): o.get("data", {}) for o in ops}
    check(by.get("asks/zz003", {}).get("title") == "Steps" and "steps" not in by.get("asks/zz003", {"steps": 1})
          and by.get("asks/zz004", {}).get("steps") == {"__delete__": True},
          "pult steps: a quoted \"Steps\" is the title, not the flag; steps=0 takes the mode off %s" % by)
    ops = srv.compact_to_ops('ask zz005 "T" steps=false\nask zz006 "T" steps=NO\nask zz007 "T" steps=\nask zz008 "T" steps=OFF\nend\n', {})
    by = {o.get("path"): o.get("data", {}) for o in ops}
    check(by.get("asks/zz005", {}).get("steps") == {"__delete__": True} and by.get("asks/zz006", {}).get("steps") == {"__delete__": True}
          and by.get("asks/zz007", {}).get("steps") == {"__delete__": True} and by.get("asks/zz008", {}).get("steps") == {"__delete__": True},
          "pult steps: steps=false/no/off in any case takes the mode off too %s" % by)
    digest = srv.build_digest({"asks": {"z1": {"title": "T", "pastes": [{"label": "x", "ok_at": "2026-11-17T08:00:00Z"},
                                                                       {"label": "y", "agent": "g1", "sent_at": "2026-11-17T09:00:00Z"}]}},
                               "agents": {"g1": {"name": "G"}}}, 1, [], dt.datetime(2026, 11, 17, 12, tzinfo=dt.timezone.utc).timestamp())
    check("done 08:00Z" in digest and "sent 09:00Z" in digest, "pult digest: a text with ok_at shows as done HH:MM")
    toks = srv._tokens('paste a1 - "x y" \'once\' once key="a b" C:\\dir\\f')
    check([str(t) for t in toks] == ["paste", "a1", "-", "x y", "once", "once", "key=a b", "C:\\dir\\f"]
          and [t.quoted for t in toks] == [False, False, False, True, True, False, True, False],
          "pult: words split like before (quotes joined, backslashes kept) and remember their quotes %s" % [str(t) for t in toks])
    docs = {"asks": {"zz9": {"title": "T", "steps": True, "done": False, "pastes": [
        {"label": "1", "text": "a", "ok_at": "t"}, {"label": "2", "text": "b", "ok_at": "t"}, {"label": "3", "text": "c", "ok_at": "t"},
        {"label": "4", "text": "d", "agent": "g1", "sent_at": "t"}]}}, "agents": {"g1": {"name": "G"}}}
    ops = srv.compact_to_ops('paste zz9 - "2" <<<\nb2\n>>>\nend\n', docs)
    ps = ops[0]["data"]["pastes"] if ops else []
    check([("ok_at" in p, "sent_at" in p) for p in ps] == [(True, False), (False, False), (False, False), (False, False)],
          "pult steps: a step written again clears its own marks and those of every step after it, not before it %s" % ps)
    # the page treats when=сейчас exactly like when=now (the card opens, the summary counts it):
    # the real pattern is pulled out of index.html and run as a regex, the way the page runs it
    page = (HERE / "pult" / "index.html").read_text(encoding="utf-8")
    pats = re.findall(r'/\^\(([^)]*)\)/i\.test\(a\.when \|\| ""\)', page)
    check(len(pats) == 2 and len(set(pats)) == 1, "pult page: the same is-now pattern is in the card and in the summary count %s" % pats)
    rx = re.compile("^(%s)" % (pats[0] if pats else "$^"), re.I)
    got = [bool(rx.match(w)) for w in ("now", "Now 18:00", "сейчас", "Сейчас, после чая", "later", "не сейчас")]
    check(got == [True, True, True, True, False, False],
          "pult page: when=сейчас behaves like when=now — a prefix, any case; a non-prefix doesn't match %s" % got)
    inbox_checks(srv, tmp)
    js_checks()


def inbox_checks(srv, tmp):
    """One inbox file — one state save (state.json.bak stays the state from before the file, not a half-written mark); a file
    over MAX_BODY is refused with a result that names the size."""
    idata = tmp / "pult-inbox"
    inbox, done, data = idata / "inbox", idata / "inbox" / "done", idata / "data"
    for d in (inbox, done, data):
        d.mkdir(parents=True, exist_ok=True)
    old = {k: getattr(srv, k) for k in ("INBOX", "DONE", "DATA", "STATE_FILE", "STATE_BAK", "LOG_FILE", "DIGEST_FILE")}
    srv.INBOX, srv.DONE, srv.DATA = inbox, done, data
    srv.STATE_FILE, srv.STATE_BAK = data / "state.json", data / "state.json.bak"
    srv.LOG_FILE, srv.DIGEST_FILE = idata / "server.log", data / "digest.md"
    old_state = json.loads(json.dumps(srv.state))               # the state is JSON — a deep copy for the restore
    try:
        srv._stuck.clear()
        srv.state.clear()
        srv.state.update({"version": 7, "updated": None, "docs": {}, "inbox_done": [], "inbox_last": None})
        srv.save_state()                                        # state.json v7, no .bak yet
        f = inbox / "20261117-0900-demo-card.txt"
        f.write_text('ask zz101 "Card" when=now\nend\n', encoding="utf-8")
        old_t = time.time() - 60                                # past the 1 s settle time
        os.utime(f, (old_t, old_t))
        srv._inbox_one(f)
        bak = json.loads((data / "state.json.bak").read_text(encoding="utf-8"))
        check(bak.get("version") == 7 and bak.get("inbox_last") is None,
              "pult inbox: one file — one save: state.json.bak is the state from before the file (v7, no mark) %s" % bak.get("version"))
        cur = json.loads((data / "state.json").read_text(encoding="utf-8"))
        check(cur.get("version") == 8 and cur.get("inbox_done") == [f.name]
              and (cur.get("inbox_last") or {}).get("file") == f.name and (cur.get("inbox_last") or {}).get("ok"),
              "pult inbox: the applied ops and the inbox mark land in the same save %s" % cur.get("version"))
        res = json.loads((done / (f.stem + ".result.json")).read_text(encoding="utf-8"))
        check(res.get("ok") and res.get("state_version") == 8, "pult inbox: the result file names the new version %s" % res.get("state_version"))
        for name in ("20261117-0901-demo-big.json", "20261117-0902-demo-big.txt"):
            f = inbox / name
            f.write_bytes(b"x" * (srv.MAX_BODY + 1))
            os.utime(f, (old_t, old_t))
            srv._inbox_one(f)
            res = json.loads((done / (f.stem + ".result.json")).read_text(encoding="utf-8"))
            check(res.get("ok") is False and "too big" in (res.get("error") or "") and str(srv.MAX_BODY) in (res.get("error") or ""),
                  "pult inbox: a %s file over MAX_BODY is refused with the size in the result %s" % (f.suffix, res.get("error")))
        cur = json.loads((data / "state.json").read_text(encoding="utf-8"))
        check(cur.get("inbox_done") == ["20261117-0900-demo-card.txt"],
              "pult inbox: a refused file is not remembered as applied (a corrected file under the same name still applies)")
    finally:
        for k, v in old.items():
            setattr(srv, k, v)
        srv._stuck.clear()
        srv.state.clear()
        srv.state.update(old_state)


def js_checks():
    """The page's completion rule for a steps card (node, if installed): "Sent" on a session's text doesn't close the card while an
    owner's step is still open."""
    node = shutil.which("node")
    if not node:
        skip("pult page: node not found (the steps completion rule is not run)")
        return
    page = (HERE / "pult" / "index.html").read_text(encoding="utf-8")
    funcs = []
    for n in ("stepsDone", "closesOnSend", "passPatch", "rawPaste"):
        funcs.append(re.search(r"  function %s\([^\n]*\}\n" % n, page)      # a one-line function
                     or re.search(r"  function %s\([\s\S]*?\n  \}\n" % n, page))   # or a multi-line one ended by } at the same indent
    if not all(funcs):
        check(False, "pult page: stepsDone, closesOnSend, passPatch and rawPaste are on the page")
        return
    js = "".join(f.group(0) for f in funcs) + """
const T = (ok, what) => console.log((ok ? "ok " : "FAIL ") + what);
const own = { label: "1" }, sent = { label: "2", agent: "g1", sent_at: "t" }, unsent = { label: "2", agent: "g1" }, passed = { label: "3", ok_at: "t" };
T(!closesOnSend({ steps: true }, [passed, sent, own]), "Sent on a session text keeps a steps card open while an owner step is open");
T(closesOnSend({ steps: true }, [passed, sent, passed]), "the last block through closes a steps card");
T(!closesOnSend({}, [own, sent]) && closesOnSend({}, [passed, sent]), "a usual card closes on Sent only once its owner's texts are marked too");
T(!closesOnSend({}, [own, unsent]), "a usual card with an unsent session text stays open");
T(!stepsDone([]), "a steps card with no steps is not done by itself");
T(passPatch({ pastes: [own, passed] }, 0, true, "T").done === true, "Done on the last open text closes a usual card");
const p = passPatch({ pastes: [own, { label: "2" }] }, 0, true, "T");
T(p.pastes[0].ok_at === "T" && p.done === undefined, "Done on the first of two texts marks only the text");
T(passPatch({ steps: true, pastes: [own, unsent] }, 0, true, "T").done === undefined, "a steps card stays open while a session text is unsent");
const p4 = passPatch({ done: true, done_at: "d", pastes: [passed] }, 0, false, "T");
T(p4.done === false && p4.done_at.__delete__ === true && p4.pastes[0].ok_at === undefined, "undo on a closed card reopens it and clears the mark");
const p5 = passPatch({ done: false, pastes: [passed] }, 0, false, "T");
T(!("done" in p5) && !("done_at" in p5) && p5.pastes[0].ok_at === undefined, "undo on an open card clears only the mark");
"""
    r = subprocess.run([node, "-e", js], capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [x for x in r.stdout.splitlines() if x.startswith(("ok ", "FAIL "))]
    check(r.returncode == 0 and len(lines) == 10 and all(x.startswith("ok ") for x in lines),
          "pult page: the completion rules (node) %s" % (lines or r.stderr.strip()[-200:]))


def plural_checks():
    """new-project.py: the form for the number — Russian 1/21, 2–4, 5–20; English one for 1 only."""
    spec = importlib.util.spec_from_file_location("np_smoke", str(SCRIPT))
    np_ = importlib.util.module_from_spec(spec)
    keep, sys.dont_write_bytecode = sys.dont_write_bytecode, True     # no __pycache__ next to the package's tools
    try:
        spec.loader.exec_module(np_)
    finally:
        sys.dont_write_bytecode = keep
    ru, en = np_.MSG["ru"]["cd_w"], np_.MSG["en"]["cd_w"]
    got = [np_._plural(n, ru, True) for n in (1, 3, 5, 11, 21, 22, 25)] + [np_._plural(n, en, False) for n in (1, 3, 21)]
    want = [ru[0], ru[1], ru[2], ru[2], ru[0], ru[1], ru[2], en[0], en[2], en[2]]
    check(got == want, "check-draft: plural forms by language (21 → «длинная строка», 21 long lines) %s" % got)


def share_checks(tmp):
    """tools/check-lock-share.py: the checker itself on a local folder (the share is only the owner's to test)."""
    script = str(HERE / "check-lock-share.py")

    def go(args, env=None, timeout=180):
        try:
            p = subprocess.run([sys.executable, script] + args, capture_output=True, timeout=timeout,
                               env=dict(os.environ, PYTHONIOENCODING="utf-8", **(env or {})))
        except subprocess.TimeoutExpired:           # a hang is a failed check, not a traceback
            return 124, "no answer in %s s" % timeout
        return p.returncode, (p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")).replace("\r\n", "\n")      # Windows ends lines with CRLF

    d = tmp / "share-check"
    d.mkdir()
    code, out = go(["--dir", str(d), "--procs", "4", "--rounds", "10", "--start-in", "3", "--no-wrapper"])
    m = re.search(r"real races \(.*?\): (\d+) of (\d+) rounds", out)
    check(code == 0 and re.search(r"^RESULT: PASS", out, re.M) is not None, "check-lock-share: a local race has exactly one winner per round [%s]" % out.strip().splitlines()[-2:])
    check(m is not None and int(m.group(1)) > 0, "check-lock-share: the rounds that were a real race are counted and there were some [%s]" % (m.group(0) if m else out.strip()[-200:]))
    check(not list(d.iterdir()), "check-lock-share: a one-machine run removes its files")
    code, out = go(["--dir", str(d), "--procs", "1", "--rounds", "4", "--start-in", "2", "--no-wrapper"])
    check(code == 0 and "WARNING" in out and "PASS (weak" in out, "check-lock-share: a run in which nobody raced is a weak pass with a warning [%s]" % out.strip().splitlines()[-3:])
    code, out = go(["--dir", str(d), "--procs", "4", "--rounds", "10", "--start-in", "5", "--no-wrapper", "--broken"])    # late-starting racers on Windows still meet in the later rounds
    check(code == 1 and "NOT atomic" in out, "check-lock-share: a non-atomic mkdir is caught (exit 1)")
    # --clean and --tag take letters, digits, - and _ only; nothing outside the check's own names is removed
    other = d / "race-other.keep.d"
    other.mkdir()
    (d / "inside-victim").mkdir()
    for bad in ("*", "/../..", "..", "a b", "x" * 41):
        code, out = go(["--clean", bad, "--dir", str(d)])
        check(code == 2 and other.exists() and (d / "inside-victim").exists(), "check-lock-share: --clean %r is refused and nothing is removed (exit %s)" % (bad, code))
    code, out = go(["--dir", str(d), "--tag", "a/b", "--no-wrapper"])
    check(code == 2, "check-lock-share: --tag with a slash is refused")
    shutil.rmtree(other)
    shutil.rmtree(d / "inside-victim")
    # files of an earlier run with the same tag are not merged into a new one
    (d / "race-lo.m1.json").write_text("{}", encoding="utf-8")
    code, out = go(["--dir", str(d), "--tag", "lo", "--no-wrapper", "--start-in", "2"])
    check(code == 2 and "--clean lo" in out, "check-lock-share: leftovers of the same tag are refused with the --clean line [%s]" % out.strip()[-120:])
    code, out = go(["--clean", "lo", "--dir", str(d)])
    check(code == 0 and not (d / "race-lo.m1.json").exists(), "check-lock-share: --clean removes the leftovers")
    # a folder with brackets in its name (glob wildcards)
    br = tmp / "share [x] 1"
    br.mkdir()
    code, out = go(["--dir", str(br), "--procs", "3", "--rounds", "6", "--start-in", "3", "--no-wrapper"])
    check(code == 0 and "PASS" in out and not list(br.iterdir()), "check-lock-share: a folder name with [ ] works [%s]" % out.strip().splitlines()[-2:])
    # --start-at that has just passed means tomorrow: more than an hour away, refused; and a moment after midnight set before it is today's next
    past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=60)).strftime("%H:%M:%S")
    code, out = go(["--dir", str(d), "--start-at", past, "--no-wrapper"])
    check(code == 2 and "more than an hour" in out, "check-lock-share: --start-at that has passed is tomorrow, over an hour away: refused [%s]" % out.strip()[-100:])
    spec = importlib.util.spec_from_file_location("cls_under_test", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    fake_now = dt.datetime(2026, 11, 17, 23, 59, 58, tzinfo=dt.timezone.utc)

    class FakeDT:
        timezone = dt.timezone

        class datetime(dt.datetime):
            @classmethod
            def now(cls, tz=None):
                return fake_now

    class FakeTime:
        time = staticmethod(lambda: fake_now.timestamp())

    mod.dt, mod.time = FakeDT, FakeTime
    got, err = mod.start_moment(argparse.Namespace(start_at="00:00:05", start_in=4.0))
    check(err is None and abs(got - dt.datetime(2026, 11, 18, 0, 0, 5, tzinfo=dt.timezone.utc).timestamp()) < 1,
          "check-lock-share: 00:00:05 set at 23:59:58 UTC is the next day's, 7 s away [%s %s]" % (got, err))
    got, err = mod.start_moment(argparse.Namespace(start_at="23:59:59", start_in=4.0))
    check(got is None and "more than an hour" in err, "check-lock-share: a moment 1 s away is too close, so tomorrow, so refused [%s]" % err)
    (d / "in").mkdir()
    code, out = go(["--inside", str(d / "in"), "--hold", "0.05"])
    check(code == 0 and not (d / "in" / "inside.flag").exists(), "check-lock-share: the marker is taken and released")
    (d / "in" / "inside.flag").write_text("x", encoding="utf-8")
    code, out = go(["--inside", str(d / "in"), "--hold", "0.05"])
    check(code == 3 and any(x.name.startswith("VIOLATION-") for x in (d / "in").iterdir()), "check-lock-share: a taken marker is a violation (exit 3)")
    # two machines on one: their own host names, the same moment
    two = tmp / "share-check-2"
    two.mkdir()
    at = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=20)).strftime("%H:%M:%S")      # a slow start of a child must not lose the moment
    args = ["--dir", str(two), "--tag", "two", "--machines", "2", "--start-at", at, "--procs", "3", "--rounds", "8", "--no-wrapper"]
    procs = [subprocess.Popen([sys.executable, script] + args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              env=dict(os.environ, PYTHONIOENCODING="utf-8", CHECK_LOCK_SHARE_HOST=h)) for h in ("m1", "m2")]
    outs = []
    for p in procs:
        try:
            outs.append((p.communicate(timeout=180)[0].decode("utf-8", "replace").replace("\r\n", "\n"), p.returncode))
        except subprocess.TimeoutExpired:
            for q in procs:
                q.kill()
            outs = [("no answer in 180 s", 124)] * 2
            break
    check(all(c == 0 and "RESULT: PASS" in o for o, c in outs), "check-lock-share: two machines merge into one PASS verdict [%s]" % [c for _, c in outs])
    mm = [re.search(r"from different machines.*?\): (\d+) of (\d+) rounds", o) for o, _ in outs]
    check(all(x is not None and int(x.group(1)) > 0 for x in mm), "check-lock-share: the rounds with a race between the machines are counted, and there were some [%s]" % [x.group(0) if x else None for x in mm])
    check(all("clocks against the share's file times" in o for o, _ in outs), "check-lock-share: the machines' clocks are measured against the share and printed")
    check(not any(x.name.endswith(".tmp") for x in two.iterdir()), "check-lock-share: no half-written result file is left")
    code, _ = go(["--clean", "two", "--dir", str(two)])
    check(code == 0 and not list(two.iterdir()), "check-lock-share: --clean removes the files of a two-machine run")
    # the merge puts the times of every machine on the share's clock: a measured skew is corrected, an unmeasured one shows as no race
    spec = importlib.util.spec_from_file_location("check_lock_share_smoke", HERE / "check-lock-share.py")
    cls = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cls)
    shutil.rmtree(HERE / "__pycache__", ignore_errors=True)
    sk = tmp / "share-skew"
    sk.mkdir()

    def put(tag, host, won, shift, clock):
        doc = {"host": host, "tag": tag, "rounds": 4, "won": won, "errors": [], "clock": clock,
               "tries": [[[100.0 + r + shift, 100.001 + r + shift]] for r in range(4)]}
        (sk / ("race-%s.%s.json" % (tag, host))).write_text(json.dumps(doc), encoding="utf-8")
    put("m", "A", [0, 1, 2, 3], 0.0, [0.0, 0.0005])
    put("m", "B", [], 0.3, [-0.3, 0.0005])          # B's clock runs 0.3 s fast; the share's file times say so
    bad, rounds, real, cross, info = cls.collect(str(sk), "m", 2, 1)
    check(not bad and cross == 4 and info["wins"] == {"A": 4, "B": 0}, "check-lock-share: a measured clock skew is corrected, the rounds were a race [%s %s]" % (bad, cross))
    put("n", "A", [0, 1, 2, 3], 0.0, [0.0, 0.0005])
    put("n", "B", [], 0.3, [0.0, 0.0005])           # the same skew that was not measured
    bad, rounds, real, cross, info = cls.collect(str(sk), "n", 2, 1)
    check(not bad and cross == 0, "check-lock-share: a skew that was not measured is no race: the count says 0, not 4 [%s]" % cross)
    (sk / "race-q.A.json").write_text("{", encoding="utf-8")
    (sk / "race-q.B.json").write_text("{}", encoding="utf-8")
    try:
        bad, rounds, real, cross, info = cls.collect(str(sk), "q", 2, 1)
    except Exception as e:  # noqa: BLE001 - a traceback is the failure this checks for
        bad = ["raised %r" % e]
    check(bool(bad) and any("cannot be read" in b for b in bad), "check-lock-share: an unreadable result file is a problem in the verdict, not a traceback [%s]" % bad[:2])
    code, out = go(["--dir", str(two), "--machines", "2", "--start-at", at, "--no-wrapper"])      # without --tag the two machines would write files that never meet
    check(code == 2 and "--tag" in out and not list(two.iterdir()), "check-lock-share: two machines without --tag are refused with exit 2 [%s]" % out.strip()[-120:])
    code, _ = go(["--no-wrapper"])
    check(code == 2, "check-lock-share: no --dir is refused with exit 2")
    code, _ = go(["--dir", str(tmp / "no-such-share-folder")])
    check(code == 2, "check-lock-share: a missing folder is refused with exit 2")
    ps = shutil.which("powershell") or shutil.which("pwsh")
    if os.name == "nt" and ps and "windowsapps" in sys.executable.lower():
        skip("check-lock-share: the wrapper phase with python from WindowsApps (it leaves the wrapper's job) — run the test with a real python")
    elif os.name == "nt" and ps:
        wd = tmp / "share-check-w"
        wd.mkdir()
        code, out = go(["--dir", str(wd), "--procs", "3", "--rounds", "6", "--wrapper-rounds", "2", "--start-in", "4",
                        "--wrapper", str(HERE / "tests-lock.ps1")], timeout=600)
        check(code == 0 and "phase B: 6 wrapper run(s)" in out, "check-lock-share: the real wrapper passes the marker check [%s]" % out.strip().splitlines()[-3:])
    else:
        skip("check-lock-share: the wrapper phase needs Windows with PowerShell")


def lock_wait_check(base, en, env, locks, tmp):
    """Two runs on one lock (Windows): the second waits for the first and takes the freed lock within seconds (the lock is checked every
    -CheckSec, 3 s by default — not once a minute), and the 'busy' message comes once, not at every check.
    The holder runs until a signal file appears, so there is no race between its sleep and the waiter's start."""
    import threading
    signal = tmp / "lock-wait-release.signal"
    holder_code = "import os,sys,time; [time.sleep(0.2) for _ in range(1500) if not os.path.exists(sys.argv[1])]"
    first = subprocess.Popen(base + [str(en), "-Who", "smoke holder", "--", sys.executable, "-c", holder_code, str(signal)],
                             env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    waiter = None
    try:
        def held():
            return any((d / "owner.txt").exists() for d in locks.iterdir())
        t0 = time.time()
        while time.time() - t0 < 30 and not held():
            time.sleep(0.2)
        if not held():
            check(False, "lock wait: the first run did not take the lock in 30 s")
            return
        waiter = subprocess.Popen(base + [str(en), "-Who", "smoke waiter", "--", sys.executable, "-c", "pass"],
                                  env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        lines = []
        def read_lines():
            for ln in iter(waiter.stderr.readline, b""):
                lines.append(ln)
        reader = threading.Thread(target=read_lines, daemon=True)
        reader.start()
        t0 = time.time()
        while time.time() - t0 < 60 and not any(b"waiting (message every" in ln for ln in list(lines)):
            time.sleep(0.2)
        if not any(b"waiting (message every" in ln for ln in list(lines)):
            check(False, "lock wait: the second run did not report that it is waiting in 60 s")
            return
        time.sleep(7)                                   # two or more checks (every 3 s) while the lock is still held
        check(waiter.poll() is None, "lock wait: the second run keeps waiting while the first holds the lock")
        signal.write_text("go\n", encoding="utf-8")      # the holder ends
        t1 = time.time()
        try:
            waiter.wait(timeout=90)
        except subprocess.TimeoutExpired:
            check(False, "lock wait: the second run did not finish in 90 s after the first ended — it did not take the freed lock")
            return
        reader.join(5)
        waited = time.time() - t1
        check(waiter.returncode == 0 and waited < 25,
              "lock wait: the second run took the freed lock: exit %s, %.0f s after the release (checked every 3 s; once a minute would take longer)" % (waiter.returncode, waited))
        busy = sum(ln.count(b"waiting (message every") for ln in lines)
        check(busy == 1, "lock wait: the 'busy' message came once, not at every check (got %d)" % busy)
    finally:
        try:
            signal.write_text("go\n", encoding="utf-8")
        except OSError:
            pass
        for pr in (first, waiter):
            if pr is not None and pr.poll() is None:
                pr.kill()
            if pr is not None:
                pr.wait()
        if waiter is not None and waiter.stderr:
            waiter.stderr.close()


def first_run_input(ws, repo, letter="d", history_answer=None, lang="en"):
    """The full answer sequence of the interactive first run (English tokens are accepted in both languages)."""
    rows = [lang, "Demo", str(ws), str(repo) if repo else "", "Windows", "Windows, Linux", letter]
    if history_answer is not None:
        rows.append(history_answer)
    rows += ["yes", "no", "unknown", "yes", "no", "unknown", "yes", "no", "unknown", "owner"]
    rows += ["Claude Code", "Devin", "ask"]
    return "\n".join(rows) + "\n"


class PultStub:
    """A miniature running dashboard: /api/state and the merge of meta/board through /api/ops."""

    def __init__(self):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        outer = self
        self.docs = {"meta": {}}
        self.version = 1
        self.updated = "2026-11-27T15:00:00.000Z"
        self.inbox_last = None
        self.root = None

        class H(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _json(self, obj, code=200):
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path.split("?", 1)[0] == "/api/state":
                    body = {"ok": True, "version": outer.version, "updated": outer.updated,
                            "inbox_last": outer.inbox_last, "docs": outer.docs}
                    if outer.root is not None:
                        body["paths"] = {"root": outer.root}
                    self._json(body)
                else:
                    self._json({"ok": False}, 404)

            def do_POST(self):
                if self.path.split("?", 1)[0] != "/api/ops" or self.headers.get("X-Pult") != "1":
                    self._json({"ok": False}, 403)
                    return
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode("utf-8"))
                for op in body.get("ops") or []:
                    if op.get("op") == "merge" and op.get("path") == "meta/board":
                        board = outer.docs.setdefault("meta", {}).setdefault("board", {})
                        if int(op.get("ifVersion") or 0) != int(board.get("_v") or 0):
                            self._json({"ok": False, "error": "version"}, 409)
                            return
                        board.update(op.get("data") or {})
                        board["_v"] = int(board.get("_v") or 0) + 1
                self._json({"ok": True, "version": 2, "results": []})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = "http://127.0.0.1:%d" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


def letter_evidence_checks(tmp, npmod):
    """Who owns a project letter on the dashboard: one reader of the dashboard's evidence, reading the files the way the
    dashboard server does. Whatever is unclear is a refusal before anything is written (also with --force), and the old
    dashboard format (meta/board.project without meta/board.projects) is refused for any name, never migrated."""
    print("new-project.py project letter evidence")
    OFF = "http://127.0.0.1:9"
    UNCLEAR, OLD, TAKEN, OFFLINE = "cannot be read for certain", "old dashboard format", "already taken", "is not running"

    def snapshot(root):
        return sorted((p.relative_to(root).as_posix(), p.stat().st_size if p.is_file() else -1) for p in root.rglob("*"))

    def put(path, value):
        """bytes and str go in as they are (a str is the raw file text), anything else as JSON."""
        if isinstance(value, bytes):
            path.write_bytes(value)
        else:
            path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def make(tag, state=None, inbox=(), archive=None, bak=None):
        """A workspace that holds dashboard data only: state.json, top-level inbox files (name, content), archive.jsonl."""
        ws = tmp / ("ev-" + tag)
        (ws / "pult" / "data").mkdir(parents=True)
        (ws / "pult" / "inbox").mkdir()
        if state is not None:
            put(ws / "pult" / "data" / "state.json", state)
        if bak is not None:
            put(ws / "pult" / "data" / "state.json.bak", bak)
        for name, value in inbox:
            put(ws / "pult" / "inbox" / name, value)
        if archive is not None:
            put(ws / "pult" / "data" / "archive.jsonl", archive)
        return ws

    def refused(ws, args, marker, what, url=OFF, why=""):
        """Exit 1 with the expected message (and reason), no traceback, and the workspace byte-for-byte as it was."""
        before = snapshot(ws) if ws.is_dir() else None
        code, out = run(["--workspace", str(ws), "--pult-url", url] + args)
        check(code == 1 and marker in out and why in out and "Traceback" not in out
              and (snapshot(ws) if ws.is_dir() else None) == before, what)
        return out

    def board(**kw):
        return {"docs": {"meta": {"board": kw}}}

    def merge(data):
        return {"op": "merge", "path": "meta/board", "data": data}

    def live(tag, docs, archive=None):
        """A running dashboard stub confirmed as the workspace's own: state.json mirrors what it serves."""
        stub = PultStub()
        stub.docs = json.loads(json.dumps(docs))
        ws = make(tag, state={"version": stub.version, "updated": stub.updated, "inbox_last": stub.inbox_last, "docs": docs},
                  archive=archive)
        stub.root = str(ws)
        return stub, ws

    def refused_live(tag, docs, args, marker, what, archive=None):
        stub, ws = live(tag, docs, archive)
        try:
            before = json.loads(json.dumps(stub.docs))
            refused(ws, args, marker, what, url=stub.url)
            check(stub.docs == before, what + " — and the running dashboard is not written to")
            letter, name = args[args.index("--letter") + 1], args[args.index("--name") + 1]
            err = ""
            try:
                npmod.write_project_to_pult(stub.url, letter, name, ws=ws)
            except RuntimeError as e:
                err = str(e)
            check(marker in err and stub.docs == before, what + " — write_project_to_pult itself refuses too")
        finally:
            stub.close()

    demo = ["--name", "Demo", "--letter"]
    old_seed = ("20261127-120100-l-seed.json", {"ops": [merge({"project": "Demo"})]})
    archived = json.dumps({"at": "2026-11-27T12:00:00.000Z", "kind": "asks", "id": "ka001", "doc": {"done": True}}) + "\n"

    # a damaged state.json next to an old seed: unclear, not "my own letter"
    ws = make("broken-state-old-seed", state="{broken", inbox=[old_seed])
    refused(ws, demo + ["d"], UNCLEAR, "a damaged state.json with an old seed in the inbox: unclear, refused — not taken for the project's own letter",
            why="pult/data/state.json: cannot be read")
    refused(ws, demo + ["d", "--force"], UNCLEAR, "a damaged state.json with an old seed in the inbox: refused with --force too")
    ws = make("projects-and-old-seed", state=board(projects={"d": "Other"}), inbox=[old_seed])
    refused(ws, demo + ["d"], UNCLEAR, "projects in state.json and an old seed naming this project: unclear, another project's letter is not its own",
            why="already has a state")
    refused(ws, demo + ["e"], UNCLEAR, "projects in state.json and an old seed naming this project: a free letter is refused too until the dashboard applies the seed")

    # state.json and inbox files with a BOM: read as the server reads them
    bom = b"\xef\xbb\xbf"
    ws_bom = make("bom-state", state=bom + json.dumps(board(projects={"x": "Other"})).encode("utf-8"))
    refused(ws_bom, demo + ["x"], TAKEN, "state.json with a BOM is read like the server reads it: its letter is seen as taken")
    ws = make("bom-inbox", inbox=[("20261127-120000-y-seed.json", bom + json.dumps({"ops": [merge({"projects": {"y": "Other"}})]}).encode("utf-8"))])
    refused(ws, demo + ["y"], TAKEN, "an inbox file with a BOM is read like the server reads it: its letter is seen as taken")

    # one letter, two names in two sources: nobody wins
    ws = make("two-names", state=board(projects={"d": "Other"}),
              inbox=[("20261127-120000-d-seed.json", {"ops": [merge({"projects": {"d": {"name": "Demo"}}})]})])
    refused(ws, demo + ["d"], UNCLEAR, "one letter named differently in state.json and in the inbox: unclear, the last source does not win",
            why="already has a state")
    refused(ws, ["--name", "Other", "--letter", "d"], UNCLEAR, "one letter named differently in state.json and in the inbox: refused for the other name as well")
    ws = make("two-names-inbox", inbox=[("1-seed.json", {"ops": [merge({"projects": {"d": "Other"}})]}),
                                        ("2-seed.json", {"ops": [merge({"projects": {"d": {"name": "Demo"}}})]})])
    for name in ("Demo", "Other"):
        refused(ws, ["--name", name, "--letter", "d"], UNCLEAR,
                "one letter named differently in two inbox files (no state): unclear for %s, neither file wins" % name, why="second place")

    # the archive takes letters and must be readable, whatever the board looks like
    ws = make("archive-only", state=board(projects={"a": "Alpha"}), archive=archived)
    refused(ws, demo + ["k"], TAKEN, "a letter whose records live only in archive.jsonl is taken (the board has projects)")
    refused_live("archive-only-live", board(projects={"a": "Alpha"})["docs"], demo + ["k"], TAKEN,
                 "running dashboard: a letter whose records live only in archive.jsonl is taken", archive=archived)
    for tag, text in (("broken-archive-line", '{"kind":"asks","id":"la001","doc":{}} trailing-corruption\n'),
                      ("archive-null", "null\n"), ("archive-no-id", '{"kind":"asks"}\n'), ("archive-not-utf8", b"\xff\xfe\n")):
        ws = make(tag, state=board(projects={"a": "Alpha"}), archive=text)
        refused(ws, demo + ["k"], UNCLEAR, "a damaged archive.jsonl (%s): unclear, refused" % tag)
    refused_live("broken-archive-live", board(projects={"a": "Alpha"})["docs"], demo + ["k"], UNCLEAR,
                 "running dashboard: a damaged archive.jsonl is unclear, refused", archive="{broken\n")

    # an inbox file may be a bare list of operations, as the server accepts it
    ws = make("inbox-list", inbox=[("20261127-120000-y.json", [merge({"projects": {"y": "Other"}})]),
                                   ("20261127-120100-z.json", [{"op": "set", "path": "/asks/za001/", "data": {"text": "z"}}])])
    out = refused(ws, demo + ["y"], TAKEN, "an inbox file that is a bare list of operations: its project letter is seen")
    check("AttributeError" not in out, "an inbox file that is a bare list of operations: no AttributeError")
    refused(ws, demo + ["z"], TAKEN, "a letter used by a record id in an unapplied inbox operation is taken")

    # structure the server would not take either: unclear, no crash
    q_seed = merge({"projects": {"q": "Q"}})
    for tag, kw in (
            ("state-null", dict(state="null")), ("state-list", dict(state="[]")), ("state-string", dict(state='"x"')),
            ("state-not-utf8", dict(state=b"\xff\xfe{}")), ("state-nan", dict(state='{"docs": {"log": {"x": {"n": NaN}}}}')),
            ("state-only-bak", dict(bak=board(projects={"d": "Other"}))),
            ("docs-null", dict(state={"docs": None})), ("docs-list", dict(state={"docs": []})),
            ("meta-list", dict(state={"docs": {"meta": []}})), ("meta-null", dict(state={"docs": {"meta": None}})),
            ("board-null", dict(state={"docs": {"meta": {"board": None}}})), ("board-list", dict(state={"docs": {"meta": {"board": []}}})),
            ("projects-list", dict(state=board(projects=[]))), ("projects-null", dict(state=board(projects=None))),
            ("profiles-string", dict(state=board(project_profiles="x"))), ("asks-list", dict(state={"docs": {"asks": ["da001"]}})),
            ("inbox-null", dict(inbox=[("a.json", "null")])), ("inbox-empty-list", dict(inbox=[("a.json", "[]")])),
            ("inbox-no-ops", dict(inbox=[("a.json", {})])), ("inbox-ops-number", dict(inbox=[("a.json", {"ops": 5})])),
            ("inbox-op-not-object", dict(inbox=[("a.json", {"ops": [q_seed, 5]})])),
            ("inbox-list-op-not-object", dict(inbox=[("a.json", [q_seed, "x"])])),
            ("inbox-unknown-op", dict(inbox=[("a.json", {"ops": [{"op": "rename", "path": "asks/da001"}]})])),
            ("inbox-bad-path", dict(inbox=[("a.json", {"ops": [{"op": "set", "path": "asks/da001/x", "data": {}}]})])),
            ("inbox-board-set", dict(inbox=[("a.json", {"ops": [{"op": "set", "path": "meta/board", "data": {"projects": {}}}]})])),
            ("inbox-board-delete", dict(inbox=[("a.json", {"ops": [{"op": "delete", "path": "meta/board"}]})])),
            ("inbox-board-data-string", dict(inbox=[("a.json", {"ops": [merge("x")]})])),
            ("inbox-projects-list", dict(inbox=[("a.json", {"ops": [merge({"projects": ["q"]})]})])),
            ("inbox-projects-deleted", dict(inbox=[("a.json", {"ops": [merge({"projects": {"__delete__": True}})]})])),
            ("inbox-broken-json", dict(inbox=[("a.json", "{broken")])), ("inbox-not-utf8", dict(inbox=[("a.json", b"\xff\xfe{}")])),
            ("inbox-text-commands", dict(inbox=[("a.txt", 'raw {"op":"merge","path":"meta/board","data":{"projects":{"q":"Q"}}}\n')]))):
        ws = make(tag, **kw)
        refused(ws, demo + ["d"], UNCLEAR, "dashboard data the server would not take either (%s): unclear, refused, no crash" % tag)
    ws = make("inbox-op-not-object-force", inbox=[("a.json", {"ops": [q_seed, 5]})])
    refused(ws, demo + ["d", "--force"], UNCLEAR, "an inbox operation that is not an object: refused with --force too")
    refused_live("docs-asks-list-live", {"meta": {}, "asks": ["da001"]}, demo + ["d"], UNCLEAR,
                 "running dashboard: docs the reader cannot take are unclear, refused")

    # an inbox file names a project only when the server is sure to apply it, and meta/board.projects has one source
    seed_d = {"ops": [dict(merge({"projects": {"d": {"name": "Demo"}}}), ifVersion=0),
                      {"op": "add", "collection": "log", "data": {"text": "seed"}}]}
    log_line = {"op": "add", "collection": "log", "data": {"text": "x"}}
    for tag, why, kw in (
            ("doomed-seed", "already has a state", dict(state=board(_v=2, projects={"a": "Alpha"}), inbox=[("1-seed.json", seed_d)])),
            ("doomed-seed-old-format", "already has a state", dict(state=board(_v=2, project="Demo"), inbox=[("1-seed.json", seed_d)])),
            ("seed-already-applied", "already has a state", dict(state={"inbox_done": ["1-seed.json"], "docs": {}}, inbox=[("1-seed.json", seed_d)])),
            ("projects-second-source-same-name", "already has a state",
             dict(state=board(_v=1, projects={"d": "Demo"}), inbox=[("1.json", {"ops": [merge({"projects": {"d": "Demo"}})]})])),
            ("update-of-missing-board", "not there yet",
             dict(inbox=[("1.json", {"ops": [{"op": "update", "path": "meta/board", "data": {"projects": {"d": "Demo"}}}]})])),
            ("update-before-the-board", "not there yet",
             dict(inbox=[("1.json", {"ops": [{"op": "update", "path": "meta/board", "data": {"note": "x"}}]}), ("2-seed.json", seed_d)])),
            ("seed-wrong-version", "ifVersion 5", dict(inbox=[("1-seed.json", {"ops": [dict(merge({"projects": {"d": "Demo"}}), ifVersion=5)]})])),
            ("seed-version-true", "ifVersion True", dict(inbox=[("1-seed.json", {"ops": [dict(merge({"projects": {"d": "Demo"}}), ifVersion=True)]})])),
            ("second-seed-wrong-version", "ifVersion 0",
             dict(inbox=[("1-seed.json", seed_d), ("2-seed.json", {"ops": [dict(merge({"paused": {}}), ifVersion=0)]})])),
            ("board-next-to-records", "next to other operations",
             dict(inbox=[("1.json", {"ops": [merge({"projects": {"d": "Demo"}}), {"op": "set", "path": "asks/da001", "data": {"after": ["zz"]}}]})])),
            ("board-next-to-versioned-add", "next to other operations",
             dict(inbox=[("1.json", {"ops": [merge({"projects": {"d": "Demo"}}), dict(log_line, ifVersion=0)]})])),
            ("board-next-to-bad-collection", "next to other operations",
             dict(inbox=[("1.json", {"ops": [merge({"projects": {"d": "Demo"}}), dict(log_line, collection="lo g")]})])),
            ("board-next-to-other-collection", "next to other operations",
             dict(inbox=[("1.json", {"ops": [merge({"projects": {"d": "Demo"}}), dict(log_line, collection="asks")]})])),
            ("board-next-to-bad-add-data", "next to other operations",
             dict(inbox=[("1.json", {"ops": [merge({"projects": {"d": "Demo"}}), dict(log_line, data="x")]})])),
            ("projects-replaced-by-next-seed", "second place",
             dict(inbox=[("1-seed.json", seed_d), ("2-seed.json", {"ops": [merge({"projects": {"e": "Echo"}})]})])),
            ("profiles-replaced-by-next-file", "second place",
             dict(inbox=[("1-seed.json", {"ops": [merge({"projects": {"d": "Demo"}, "project_profiles": {"d": {}}})]}),
                         ("2.json", {"ops": [merge({"project_profiles": {"e": {}}})]})])),
            ("seed-too-big", "bigger than", dict(inbox=[("1-seed.json", json.dumps(seed_d) + " " * 1000001)])),
            ("name-not-a-string", "", dict(inbox=[("1-seed.json", {"ops": [merge({"projects": {"d": {"name": 5}}})]})])),
            ("board-version-string", "usable version", dict(state=board(_v="2", projects={"d": "Demo"}))),
            ("board-version-true", "usable version", dict(state=board(_v=True, projects={"d": "Demo"}))),
            ("board-version-null", "usable version", dict(state=board(_v=None, projects={"d": "Demo"})))):
        ws = make(tag, **kw)
        name = "5" if tag == "name-not-a-string" else "Demo"
        refused(ws, ["--name", name, "--letter", "d"], TAKEN if tag == "name-not-a-string" else UNCLEAR,
                "an inbox file or a board the server would not apply as read (%s): refused, not the project's own letter" % tag, why=why)
    ws = make("own-seed-pending", inbox=[("1-seed.json", seed_d)])
    code, out = run(demo + ["d", "--workspace", str(ws), "--pult-url", OFF])
    check(code == 0 and (ws / "agents").is_dir() and len(list((ws / "pult" / "inbox").glob("*.json"))) == 1,
          "the project's own first seed still waiting in the inbox (no state yet): the rerun passes and adds no second seed")
    for tag, state, version in (("merge-pending-right-version", board(_v=2, paused={}), 2), ("merge-pending-empty-state", {}, 0)):
        ws = make(tag, state=state, inbox=[("1.json", {"ops": [dict(merge({"projects": {"d": "Demo"}}), ifVersion=version)]})])
        refused(ws, demo + ["d"], UNCLEAR,
                "a merge of the board waiting next to an existing state, even at the board's very version (%s): unclear until the dashboard applies it" % tag)
    refused(make("other-seed-pending", inbox=[("1-seed.json", {"ops": [dict(merge({"projects": {"d": "Other"}}), ifVersion=0)]})]),
            demo + ["d"], TAKEN, "a first seed still waiting that names another project: the letter is taken")
    for tag, rel in (("workspace-is-a-file", "."), ("pult-is-a-file", "pult"), ("pult-data-is-a-file", "pult/data"),
                     ("pult-inbox-is-a-file", "pult/inbox")):
        ws = tmp / ("ev-" + tag)
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text("x", encoding="utf-8")
        refused(ws, demo + ["d"], UNCLEAR, "a file where a folder is kept (%s): unclear, refused before anything is written, no crash" % rel,
                why="is not a folder")

    # a refusal leaves the repository alone as well
    ws = make("unclear-with-repo", state="{broken")
    repo_dir = tmp / "ev-unclear-with-repo-repo"
    repo_dir.mkdir()
    refused(ws, demo + ["d", "--repo", str(repo_dir), "--force"], UNCLEAR, "unclear dashboard data with --repo and --force: refused")
    check(not list(repo_dir.iterdir()), "unclear dashboard data with --repo and --force: nothing is written to the repository either")

    # the copies of the server's rules follow the server
    server_text = (HERE / "pult" / "server.py").read_text(encoding="utf-8")
    rules = {k: re.search(rx, server_text, re.M) for k, rx in (
        ("ops", r'^OPS = \((.+)\)$'), ("name", r'^NAME_RE = re\.compile\(r"(.+)"\)$'),
        ("proj", r'^_PROJ_RE = re\.compile\(r"(.+)"\)$'), ("body", r'^MAX_BODY = ([\d_]+)$'))}
    check(all(rules.values())
          and tuple(re.findall(r'"(\w+)"', rules["ops"].group(1))) == npmod.PULT_OPS
          and rules["name"].group(1) == npmod.PULT_NAME_RE.pattern and rules["proj"].group(1) == npmod.PULT_PROJECT_ID_RE.pattern
          and int(rules["body"].group(1).replace("_", "")) == npmod.PULT_MAX_BODY,
          "the reader's copies of the server's rules (operations, path names, the project letter of an id, the body limit) match server.py")

    # the old dashboard format: refused for any name and any letter, nothing migrated
    old_docs = {"meta": {"board": {"project": "Demo"}}, "asks": {"la001": {}}, "briefs": {"lb012": {}}}
    for lang, marker in (("en", OLD), ("ru", "старый формат пульта")):
        ws = make("old-format-" + lang, state={"docs": old_docs})
        for name, letter in (("Demo", "l"), ("Demo", "x"), ("Other", "l"), ("Other", "x")):
            out = refused(ws, ["--name", name, "--letter", letter, "--lang", lang], marker,
                          "old dashboard format in state.json (%s): %s under letter %s is refused, nothing is migrated" % (lang, name, letter))
            check("meta/board.projects" in out and "README" in out,
                  "old dashboard format (%s, %s/%s): the message says what to add and where to read about it" % (lang, name, letter))
    ws = make("old-format-seed", inbox=[old_seed])
    refused(ws, demo + ["l"], OLD, "an old seed alone in the inbox: old dashboard format, refused — no migrate seed is added")
    refused(ws, demo + ["l", "--force"], OLD, "an old seed alone in the inbox: refused with --force too")
    ws = make("old-format-archived", state=board(project="Demo"), archive=archived.replace("ka001", "la001"))
    refused(ws, demo + ["l"], OLD, "old dashboard format whose records are all archived: refused, the archive does not make the letter its own")
    ws = make("old-format-two-names", state=board(project="Other"), inbox=[old_seed])
    refused(ws, demo + ["x"], UNCLEAR, "old dashboard format in state.json and an old seed still waiting: refused, unclear until the dashboard applies the seed")
    ws = make("old-format-bad-keys", state=board(project="Demo", projects={"zz": {}, "D": "Demo"}))
    refused(ws, demo + ["d"], OLD, "meta/board.projects without a single letter key is still the old dashboard format")
    for name, letter in (("Demo", "l"), ("Demo", "x"), ("Other", "l"), ("Other", "x")):
        refused_live("old-format-live-%s-%s" % (name.lower(), letter), old_docs, ["--name", name, "--letter", letter], OLD,
                     "running dashboard in the old format: %s under letter %s is refused, nothing is migrated" % (name, letter))

    # the new format with the old key left in place: projects decide
    ws = make("new-format-old-key", state=board(project="Demo", projects={"l": {"name": "Demo", "coord": "demo"}}))
    refused(ws, ["--name", "Other", "--letter", "l"], TAKEN, "projects next to a leftover project key: the letter belongs to the name in projects")
    refused(ws, demo + ["x"], OFFLINE, "projects next to a leftover project key: the old name gives no right to another letter")
    code, out = run(demo + ["l", "--workspace", str(ws), "--pult-url", OFF])
    check(code == 0 and (ws / "agents").is_dir() and not list((ws / "pult" / "inbox").glob("*.json")),
          "projects next to a leftover project key: the project's own letter and name pass, and no seed is added")

    # a confirmed running dashboard with files still waiting in the inbox
    stub, ws = live("pending-live", board(projects={"a": "Alpha"})["docs"])
    try:
        put(ws / "pult" / "inbox" / "20261127-120400-x-ask.json", {"ops": [{"op": "set", "path": "asks/xa001", "data": {"text": "x"}}]})
        before, err = json.loads(json.dumps(stub.docs)), ""
        try:
            npmod.write_project_to_pult(stub.url, "n", "Next", ws=ws)
        except RuntimeError as e:
            err = str(e)
        check("unapplied dashboard files" in err and stub.docs == before,
              "write_project_to_pult itself fails closed while any top-level inbox JSON/TXT is still unapplied")
    finally:
        stub.close()

    # the running dashboard's answer is evidence of its own, whatever the workspace files say
    ws = make("running-evidence-alone", state={"docs": {}})
    real_read = npmod.read_own_running_pult
    try:
        for docs, marker, what in (({"meta": {"board": {"projects": {"q": "Other"}}}}, TAKEN, "a letter taken"),
                                   ({"meta": {"board": {"project": "Demo"}}}, OLD, "the old format"),
                                   ({"meta": []}, UNCLEAR, "unclear docs")):
            npmod.read_own_running_pult = lambda url, ws_, docs=docs: {"ok": True, "docs": docs}
            err = ""
            try:
                npmod.write_project_to_pult(OFF, "q", "Demo", ws=ws)
            except RuntimeError as e:
                err = str(e)
            check(marker in err, "write_project_to_pult: %s only in the running dashboard's answer is refused" % what)
    finally:
        npmod.read_own_running_pult = real_read

    # the reader itself
    ev = npmod.workspace_pult_evidence(ws_bom)
    check(ev.letters == {"x"} and ev.names == {"x": "Other"} and not ev.unclear and not ev.old_format,
          "workspace_pult_evidence: letters, names and no doubts for a readable state.json with a BOM")
    empty = make("empty")
    ev = npmod.workspace_pult_evidence(empty)
    check(not ev.letters and not ev.names and not ev.unclear and not ev.old_format and not ev.pending,
          "workspace_pult_evidence: a workspace without dashboard data is empty and clear")
    ev = npmod.workspace_pult_evidence(tmp / "ev-no-such-workspace")
    check(not ev.letters and not ev.unclear, "workspace_pult_evidence: a workspace that does not exist yet is empty and clear")
    ws = make("all-sources", state={"docs": {"meta": {"board": {"_v": 3, "projects": {"a": "Alpha", "h": {"name": "Eta"}, "zz": "skip"},
                                                                 "project_profiles": {"b": {}}}},
                                             "asks": {"ca001": {}, "fix-login": {}, "devin1": {}}, "agents": {"dg01": {}},
                                             "streams": {"es1": {}}, "briefs": {"fb012": {}}, "log": {"ga001": {}}}},
              inbox=[("1.json", {"ops": [{"op": "update", "path": "agents/jg02", "data": {}},
                                         {"op": "delete", "path": "asks/ma003"},
                                         {"op": "add", "collection": "log", "data": {"text": "na001"}}]}),
                     ("2.json", [{"op": "set", "path": "log/xa001", "data": {}}, {"op": "set", "path": "meta/ya001", "data": {}}]),
                     ("empty.txt", "\n")],
              archive=archived + json.dumps({"kind": "log", "id": "wa001", "doc": {}}) + "\n")
    ev = npmod.workspace_pult_evidence(ws)
    check(ev.letters == set("abcdefhjkm") and ev.names == {"a": "Alpha", "h": "Eta"} and not ev.unclear and ev.pending,
          "workspace_pult_evidence: taken letters are projects, project_profiles, record ids in docs, in inbox operations and in the archive")
    ws = make("first-seeds", inbox=[("1-seed.json", {"ops": [dict(merge({"projects": {"p": {"name": "Pi"}}}), ifVersion=0),
                                                             {"op": "add", "collection": "log", "data": {"text": "seed"}}]}),
                                    ("2.json", [{"op": "update", "path": "meta/board", "data": {"note": "x"}},
                                                dict(merge({"project_profiles": {"r": {}}, "paused": {}}), ifVersion=2)])])
    ev = npmod.workspace_pult_evidence(ws)
    check(ev.letters == {"p", "r"} and ev.names == {"p": "Pi"} and ev.owns("p", "Pi") and not ev.owns("r", "Pi") and not ev.unclear,
          "workspace_pult_evidence: with no state yet, board merges sure to apply (versions in step) are read from the inbox")
    seed_text = json.dumps({"ops": [merge({"projects": {"p": "Pi"}})]})
    ws = make("seed-at-the-limit", inbox=[("1-seed.json", seed_text + " " * (npmod.PULT_MAX_BODY - len(seed_text)))])
    ev = npmod.workspace_pult_evidence(ws)
    check((ws / "pult" / "inbox" / "1-seed.json").stat().st_size == npmod.PULT_MAX_BODY and ev.owns("p", "Pi") and not ev.unclear,
          "workspace_pult_evidence: an inbox file of exactly the server's size limit is read, as the server reads it")
    ws = make("inbox-file-names", inbox=[(".hidden-seed.json", seed_text), ("notes.md", "x"), ("1-seed.json.bak", "{broken"),
                                         ("2.jsonx", "{broken")])
    (ws / "pult" / "inbox" / "done").mkdir()
    put(ws / "pult" / "inbox" / "done" / "0-seed.json", {"ops": [merge({"projects": {"o": "Old"}})]})
    ev = npmod.workspace_pult_evidence(ws)
    listed = sorted(list((ws / "pult" / "inbox").glob("*.json")) + list((ws / "pult" / "inbox").glob("*.txt")))
    check([x.name for x in listed] == [".hidden-seed.json"] and ev.owns("p", "Pi") and ev.letters == {"p"} and not ev.unclear,
          "workspace_pult_evidence: the inbox files are the ones the server's own glob picks (a dot-name counts; other suffixes and done/ do not)")
    (ws / "pult" / "inbox" / "folder.json").mkdir()
    ev = npmod.workspace_pult_evidence(ws)
    check([d[:2] for d in ev.unclear] == [("pult/inbox/folder.json", "why_read")],
          "workspace_pult_evidence: a folder named like an inbox file is picked by the glob and cannot be read: unclear")
    ws = make("inbox-folded-suffix", state={"docs": {}}, inbox=[("6.jſon", seed_text)])
    listed = list((ws / "pult" / "inbox").glob("*.json"))
    ev = npmod.workspace_pult_evidence(ws)
    check(ev.pending == bool(listed) and bool(ev.unclear) == bool(listed),
          "workspace_pult_evidence: a name only the system's own glob takes for *.json (a folded long s) is read exactly when the server would read it")
    ws = make("inbox-not-listable", inbox=[("1-seed.json", seed_text)])
    real_listdir = os.listdir

    def no_listing(path):
        if Path(str(path)).name == "inbox":
            raise PermissionError(13, "Permission denied", str(path))
        return real_listdir(path)
    os.listdir = no_listing
    try:
        ev = npmod.workspace_pult_evidence(ws)
    finally:
        os.listdir = real_listdir
    check(ev.pending and [d[:2] for d in ev.unclear] == [("pult/inbox", "why_read")] and npmod.letter_refusal([ev], "d", "Demo")[0] == "unclear",
          "workspace_pult_evidence: an inbox folder that cannot be listed is unclear, not an empty inbox")
    ev = npmod.running_pult_evidence({"asks": {"qa001": {}, "devin1": {}}, "agents": {"xa01": {}}}, empty)
    check(ev.letters == {"q", "x"} and not ev.unclear,
          "running_pult_evidence: project-shaped ids count by the server's rule, free-form single-project ids do not")
    for bad in (None, [], "x", {"meta": None}, {"meta": {"board": []}}, {"asks": None}):
        check(bool(npmod.running_pult_evidence(bad, empty).unclear), "running_pult_evidence: %r is unclear, not a crash" % (bad,))
    clear, doubt, old = npmod.PultEvidence(), npmod.PultEvidence(), npmod.PultEvidence()
    clear.add_docs({"meta": {"board": {"projects": {"d": "Demo", "e": {"name": ""}}}}}, "t")
    doubt.add_docs({"meta": {"board": {"projects": {"d": "Demo"}}}, "asks": 5}, "t")
    old.add_docs({"meta": {"board": {"project": "Demo"}}}, "t")
    check(npmod.letter_refusal([clear], "d", "Demo") is None and npmod.letter_refusal([clear], "f", "Demo") is None
          and npmod.letter_refusal([clear], "d", "Other")[0] == "taken" and npmod.letter_refusal([clear], "e", "Demo")[0] == "taken"
          and npmod.letter_refusal([clear, doubt], "d", "Demo")[0] == "unclear" and npmod.letter_refusal([old, clear], "d", "Demo")[0] == "old_format"
          and npmod.letter_refusal([old, doubt], "f", "Demo")[0] == "unclear",
          "letter_refusal: one decision — unclear first, then the old format, then a letter taken under another (or no) name")


def first_run_checks(tmp):
    """Interactive first run: every question, the project letter checks, the running-dashboard write, and no-trace history."""
    print("new-project.py first run")
    code, out = run(["--help"])
    help_text = " ".join(out.split())
    check(code == 0 and "connect an existing project without a trace" in help_text,
          "--help: --public-repo says it connects an existing project without a trace")
    check((HERE.parent / "tools" / "REVIEWER_PROMPT.md").read_bytes() == (HERE.parent / "templates" / "repo" / "docs" / "REVIEWER_PROMPT.md").read_bytes()
          and (HERE.parent / "ru" / "tools" / "REVIEWER_PROMPT.md").read_bytes() == (HERE.parent / "ru" / "templates" / "repo" / "docs" / "REVIEWER_PROMPT.md").read_bytes(),
          "reviewer prompts: the live and template copies are byte-for-byte identical in each language")
    for rel, en in (("tools/REVIEWER_PROMPT.md", True), ("ru/tools/REVIEWER_PROMPT.md", False),
                    ("templates/repo/docs/REVIEWER_PROMPT.md", True), ("ru/templates/repo/docs/REVIEWER_PROMPT.md", False)):
        prompt_text = (HERE.parent / rel).read_text(encoding="utf-8")
        need = ("- path:line → problem → what breaks → quote:", "A blocker about existing code", "quote: —",
                "remains a BLOCKER", "no automatic demotion", "cannot be quoted", "never drop it or demote it", "never copy a secret") if en else (
                "- path:line → проблема → что сломается → quote:", "Блокер про существующий код", "quote: —",
                "остаётся БЛОКЕРОМ", "Автоматического понижения", "нельзя процитировать", "не выбрасывай", "не копируй секрет")
        check(all(x in prompt_text for x in need),
              "reviewer prompt %s: evidence for existing code, unquotable and absence blockers stay blockers, secrets redacted" % rel)
    code, out = run(["--help"])
    langs = next((ln for ln in out.splitlines() if "--lang" in ln), "")
    check(code == 0 and "en" in langs and "ru" in langs, "first run: the language list comes from the package folders (en and ru are offered)")

    npmod = load_new_project("new_project_smoke")

    check("sets up the workspace" in npmod.IMSG["en"]["title"] and "in usual mode" in npmod.IMSG["en"]["title"]
          and "repository check finds no git history" in npmod.IMSG["en"]["title"]
          and "missing method files are added" in npmod.IMSG["en"]["title"]
          and "repository with history" in npmod.IMSG["en"]["title"]
          and "confirmed as this workspace's own" in npmod.IMSG["en"]["title"]
          and "nothing outside the workspace is installed" not in npmod.IMSG["en"]["title"]
          and "настроит рабочую папку" in npmod.IMSG["ru"]["title"] and "в обычном режиме" in npmod.IMSG["ru"]["title"]
          and "проверка репозитория не находит git-истории" in npmod.IMSG["ru"]["title"]
          and "недостающие файлы метода добавляются" in npmod.IMSG["ru"]["title"]
          and "репозиторий с историей" in npmod.IMSG["ru"]["title"]
          and "пульт подтверждён как пульт этой рабочей папки" in npmod.IMSG["ru"]["title"]
          and "ничего вне рабочей папки не ставится" not in npmod.IMSG["ru"]["title"],
          "first-run banner: the English and Russian text says what is written to the workspace, repository and dashboard")

    def moved_signal(text, above):
        lines = text.splitlines()
        span = signal_span(lines)
        if span is None:        # SIGNAL_HEADS finds no signal section: the caller reports it by name
            return None, ""
        st, en = span
        sec = lines[st:en]
        rest = lines[:st] + lines[en:]
        div = next(i for i, x in enumerate(rest) if x.startswith(MARK))
        at = div if above else div + 1
        return "\n".join(rest[:at] + sec + [""] + rest[at:]) + "\n", "\n".join(sec).strip("\n") + "\n"

    for lang2 in ("en", "ru"):
        original = (HERE.parent / ("templates" if lang2 == "en" else "ru/templates") / "repo" / "AGENTS.md").read_text(encoding="utf-8")
        for above in (True, False):
            src = tmp / ("signal-above" if above else "signal-below") / lang2
            dst = tmp / ("signal-above-out" if above else "signal-below-out") / lang2
            src.mkdir(parents=True)
            variant, section = moved_signal(original, above)
            if variant is None:
                check(False, "signal move: SIGNAL_HEADS %s finds the signal section of the %s template (%s the divider)" %
                      (SIGNAL_HEADS, lang2, "above" if above else "below"))
                continue
            check(variant.count(MARK) == 1 and section.lower().startswith(SIGNAL_HEADS) and MARK not in section,
                  "signal move: the variant keeps exactly one divider line outside the captured section (%s, %s)" %
                  (lang2, "above" if above else "below"))
            (src / "AGENTS.md").write_text(variant, encoding="utf-8")
            process = npmod.repo_templates(npmod.Copier(False, {}), src, dst, True)
            draft_text = (dst / "AGENTS.md").read_text(encoding="utf-8")
            rules_text = "\n".join(process)
            # Line by line too: a section cut off early would leave its tail in the draft, and "section not in draft_text"
            # fails only when the whole section is there. Lines of 20+ characters are unique in the template (checked in main()).
            draft_lines = set(draft_text.splitlines())
            leak = [x[:50] for x in section.splitlines() if len(x.strip()) >= 20 and x in draft_lines]
            check(not leak, "public mode: no line of the signal section is left in the draft (%s, %s the divider) %s" %
                  (lang2, "above" if above else "below", leak[:2]))
            check(section not in draft_text
                  and not any(x.lower().startswith(SIGNAL_HEADS) for x in draft_text.splitlines())
                  and not any(x.startswith(MARK) for x in draft_text.splitlines()),
                  "public mode: no signal section or divider line is in the draft (%s, %s the divider)" %
                  (lang2, "above" if above else "below"))
            check(section in rules_text,
                  "public mode: the whole signal section is in the rules file (%s, %s the divider)" %
                  (lang2, "above" if above else "below"))

    stub = PultStub()
    ws, repo = tmp / "first-ws", tmp / "first-repo"
    repo.mkdir()
    try:
        code, out = run(["--interactive", "--pult-url", stub.url], first_run_input(ws, repo))
        check(code == 0, "interactive first run: exit 0")
        check(npmod.IMSG["en"]["title"] in out, "interactive first run: the banner is printed")
        check(out.find("Language / Язык") >= 0 and out.find("Language / Язык") < out.find("Project name"),
              "interactive first run: language is the first question")
        for q in (
                "Is there code that goes through automatic review?",
                "Is the repository public, or will it become public?",
                "Is there code with administrator rights, rollback, data deletion or an emergency mode?",
                "Is there a stand or a lab with real systems?",
                "Do agents touch live systems (servers, databases, app stores, mailouts)?",
                "Is there an interface the owner accepts by eye?",
                "Is there more than one project and coordinator?",
                "Does the coordinator have a command line, or does it write files through a bridge?",
                "Do executors work in several clones or worktrees, on another machine?",
                "Who watches the quota: the owner, or the coordinator with thresholds?"):
            check(q in out, "interactive first run asks: " + q)
        for q in ("Work machine", "Product platforms", "Project letter", "Which environment is the coordinator?",
                  "Which environment is the executor?", "Share feedback"):
            check(q in out, "interactive first run asks: " + q)
        profile = ws / "agents" / "demo-profile.md"
        text = profile.read_text(encoding="utf-8") if profile.is_file() else ""
        check(profile.is_file() and "Working machine: Windows" in text and "Product platforms: Windows, Linux" in text
              and "Coordinator: Claude Code" in text and "Executor: Devin" in text and "Share feedback: ask" in text
              and "no rule modules" in text and "nothing was installed" in text,
              "interactive first run: the profile file records machine, platforms, all answers, agent environments and feedback; nothing is installed")
        want_answers = ["yes", "no", "unknown", "yes", "no", "unknown", "yes", "no", "unknown", "owner"]
        lines = text.splitlines()
        check(all("%d. %s — %s" % (i, npmod.PROFILE_QS["en"][i - 1], want_answers[i - 1]) in lines for i in range(1, 11)),
              "interactive first run: every profile answer is recorded against its own question in order")
        seeds = list((ws / "pult" / "inbox").glob("*-seed.json"))
        seed = json.loads(seeds[0].read_text(encoding="utf-8")) if seeds else {}
        board = ((seed.get("ops") or [{}])[0].get("data") or {})
        seed_project = (board.get("projects") or {}).get("d")
        seed_project = seed_project if isinstance(seed_project, dict) else {}
        check(seeds and (seed.get("ops") or [{}])[0].get("ifVersion") == 0
              and seed_project.get("name") == "Demo" and seed_project.get("coord") == "demo"
              and re.fullmatch(r"#[0-9a-f]{6}", str(seed_project.get("color") or "")) and "project_profiles" in board
              and "project" not in board,
              "interactive first run: the seed writes the letter as the dashboard's full project record (name, coord, color) and the profile, without the legacy project key")
        projects = ((stub.docs.get("meta") or {}).get("board") or {}).get("projects") or {}
        profiles = ((stub.docs.get("meta") or {}).get("board") or {}).get("project_profiles") or {}
        d_project = projects.get("d")
        d_name = d_project.get("name") if isinstance(d_project, dict) else d_project
        check(d_name != "Demo" and not profiles,
              "an unconfirmed running dashboard: the first project waits in this workspace's seed, nothing is written across workspaces")

        if shutil.which("git"):
            for git_lang, want_git_unknown in (("en", "git cannot answer"), ("ru", "git не может ответить")):
                broken_interactive_repo = tmp / ("broken-interactive-repo-" + git_lang)
                broken_interactive_repo.mkdir()
                (broken_interactive_repo / ".git").write_text("garbage\n", encoding="utf-8")
                broken_interactive_ws = tmp / ("broken-interactive-ws-" + git_lang)
                code, out_git = run(["--interactive", "--pult-url", stub.url],
                                    first_run_input(broken_interactive_ws, broken_interactive_repo, lang=git_lang))
                check(code == 1 and want_git_unknown in out_git.lower() and "KeyError" not in out_git and "Traceback" not in out_git
                      and not broken_interactive_ws.exists(),
                      "interactive first run: a broken .git is a clean fail-closed git-unknown message, not a traceback (%s)" % git_lang)

        def mirror_stub_state(folder):
            state = folder / "pult" / "data" / "state.json"
            state.parent.mkdir(parents=True, exist_ok=True)
            state.write_text(json.dumps({"version": stub.version, "updated": stub.updated, "inbox_last": stub.inbox_last,
                                         "docs": json.loads(json.dumps(stub.docs))}, ensure_ascii=False), encoding="utf-8")
            stub.root = str(folder)

        own_ws = tmp / "confirmed-pult-ws"
        mirror_stub_state(own_ws)
        done_seed = own_ws / "pult" / "inbox" / "done" / "20261127-150000-c-seed.json"
        done_seed.parent.mkdir(parents=True, exist_ok=True)
        done_seed.write_text(json.dumps({"ops": []}), encoding="utf-8")
        code, out = run(["--name", "Confirmed", "--workspace", str(own_ws), "--letter", "c", "--pult-url", stub.url])
        projects = ((stub.docs.get("meta") or {}).get("board") or {}).get("projects") or {}
        confirmed_project = projects.get("c")
        confirmed_project = confirmed_project if isinstance(confirmed_project, dict) else {}
        check(code == 0 and confirmed_project.get("name") == "Confirmed" and confirmed_project.get("coord") == "confirmed"
              and re.fullmatch(r"#[0-9a-f]{6}", str(confirmed_project.get("color") or "")),
              "a running dashboard whose version, updated stamp and docs match this workspace's state: the full project record (name, coord, color) is written")

        backfill_ws = tmp / "confirmed-pult-backfill-ws"
        stub.docs.setdefault("asks", {})["aa100"] = {}
        mirror_stub_state(backfill_ws)
        stub.docs["asks"]["aa100"]["created_at"] = stub.updated
        code, out = run(["--name", "Backfill", "--workspace", str(backfill_ws), "--letter", "e", "--pult-url", stub.url])
        projects = ((stub.docs.get("meta") or {}).get("board") or {}).get("projects") or {}
        backfill_project = projects.get("e")
        backfill_project = backfill_project if isinstance(backfill_project, dict) else {}
        check(code == 0 and backfill_project.get("name") == "Backfill",
              "the dashboard's load-time created_at backfill does not falsify ownership of this workspace's state")

        foreign_ws = tmp / "foreign-pult-ws"
        mirror_stub_state(foreign_ws)
        foreign_state = foreign_ws / "pult" / "data" / "state.json"
        foreign_data = json.loads(foreign_state.read_text(encoding="utf-8"))
        foreign_data["updated"] = "2026-11-27T15:00:01.000Z"
        foreign_state.write_text(json.dumps(foreign_data), encoding="utf-8")
        before = json.loads(json.dumps(stub.docs))
        code, out = run(["--name", "Foreign", "--workspace", str(foreign_ws), "--letter", "f", "--pult-url", stub.url])
        projects = ((stub.docs.get("meta") or {}).get("board") or {}).get("projects") or {}
        check(code == 1 and projects.get("f") is None and json.loads(json.dumps(stub.docs)) == before and not (foreign_ws / "agents").exists(),
              "a running dashboard that cannot be confirmed as this workspace's own is treated as offline: no cross-workspace write")

        copied_ws = tmp / "copied-pult-ws"
        mirror_stub_state(copied_ws)
        stub.root = str(own_ws)       # the server still runs from the original workspace; only the state file was copied
        before = json.loads(json.dumps(stub.docs))
        code, out = run(["--name", "Copied", "--workspace", str(copied_ws), "--letter", "z", "--pult-url", stub.url])
        projects = ((stub.docs.get("meta") or {}).get("board") or {}).get("projects") or {}
        check(code == 1 and projects.get("z") is None and json.loads(json.dumps(stub.docs)) == before and not (copied_ws / "agents").exists(),
              "an exact copied state in another folder is not ownership: the server's workspace path must match before any write")

        owned_bad = []
        old_cwd = os.getcwd()
        try:
            for label, bad_root in (("missing", None), ("empty", ""), ("not-a-string", 0)):
                bad_ws = tmp / ("bad-root-" + label + "-ws")
                mirror_stub_state(bad_ws)
                stub.root = bad_root
                os.chdir(str(bad_ws))
                if npmod.read_own_running_pult(stub.url, bad_ws) is not None:
                    owned_bad.append(label)
        finally:
            os.chdir(old_cwd)
        check(not owned_bad,
              "dashboard paths.root missing, empty or not a string: never ownership even when the process cwd matches the workspace (%s)" %
              ",".join(owned_bad))

        pending_ws = tmp / "pending-seed-confirmed-ws"
        mirror_stub_state(pending_ws)
        pending_inbox = pending_ws / "pult" / "inbox"
        pending_inbox.mkdir(parents=True, exist_ok=True)
        (pending_inbox / "20261127-150100-p-seed.json").write_text(json.dumps({"ops": [
            {"op": "merge", "path": "meta/board", "data": {"projects": {"p": "Pending"}}}]}), encoding="utf-8")
        before = json.loads(json.dumps(stub.docs))
        code, out = run(["--name", "Next", "--workspace", str(pending_ws), "--letter", "n", "--pult-url", stub.url])
        projects = ((stub.docs.get("meta") or {}).get("board") or {}).get("projects") or {}
        check(code == 1 and projects.get("n") is None and json.loads(json.dumps(stub.docs)) == before and not (pending_ws / "agents").exists(),
              "even a confirmed dashboard does not get a second live project write while an earlier seed is still pending")

        stub.docs.setdefault("asks", {})["qa001"] = {}
        mirror_stub_state(own_ws)
        try:
            npmod.write_project_to_pult(stub.url, "q", "Demo", ws=own_ws)
            id_conflict = ""
        except RuntimeError as e:
            id_conflict = str(e)
        q_project = ((stub.docs.get("meta") or {}).get("board") or {}).get("projects", {}).get("q")
        q_name = q_project.get("name") if isinstance(q_project, dict) else q_project
        check("already taken" in id_conflict and q_name != "Demo",
              "running dashboard: a letter used only in a project-shaped record id is still a conflict and is not overwritten")
        try:
            npmod.write_project_to_pult(stub.url, "q", "Demo", ws=foreign_ws)
            foreign_err = ""
        except RuntimeError as e:
            foreign_err = str(e)
        check("cannot be confirmed" in foreign_err,
              "write_project_to_pult itself refuses a dashboard that cannot be confirmed as the workspace's own")

        ws2 = tmp / "taken-ws"
        mirror_stub_state(ws2)
        code, out = run(["--name", "Other", "--workspace", str(ws2), "--letter", "c", "--pult-url", stub.url])
        check(code == 1 and "already taken" in out and not (ws2 / "agents").exists(),
              "project letter taken on the confirmed running dashboard: refusal before anything is written")
    finally:
        stub.close()

    ws3 = tmp / "taken-ws-state"
    state = ws3 / "pult" / "data" / "state.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"docs": {"meta": {"board": {"projects": {"x": "Other"}}},
                                          "asks": {"xa001": {}}, "agents": {"xg01": {}}}}), encoding="utf-8")
    code, out = run(["--name", "Demo", "--workspace", str(ws3), "--letter", "x", "--pult-url", "http://127.0.0.1:9"])
    check(code == 1 and "already taken" in out and not (ws3 / "agents").exists(),
          "project letter taken in the workspace dashboard state: refusal before anything is written")

    ws_seed = tmp / "taken-ws-seed"
    seed_dir = ws_seed / "pult" / "inbox"
    seed_dir.mkdir(parents=True)
    (seed_dir / "20261127-120000-y-seed.json").write_text(json.dumps({"ops": [
        {"op": "merge", "path": "meta/board", "data": {"projects": {"y": "Other"}}}]}), encoding="utf-8")
    code, out = run(["--name", "Demo", "--workspace", str(ws_seed), "--letter", "y", "--pult-url", "http://127.0.0.1:9"])
    check(code == 1 and "already taken" in out and not (ws_seed / "agents").exists(),
          "project letter taken in a workspace seed not yet applied by the dashboard: refusal before anything is written")

    letter_evidence_checks(tmp, npmod)

    if not shutil.which("git"):
        skip("existing repository with history: git not found")
        return
    genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t",
                GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

    def git(cwd, *args):
        return subprocess.run(["git", "-C", str(cwd)] + list(args), env=genv, capture_output=True)

    def git_status(repo):
        r = git(repo, "status", "--porcelain=v1", "--untracked-files=all")
        return r.stdout.decode("utf-8", "replace")

    hist = tmp / "history-repo"
    hist.mkdir()
    git(hist, "init", "-q")
    (hist / "code.txt").write_text("code\n", encoding="utf-8")
    git(hist, "add", "code.txt")
    git(hist, "commit", "-q", "-m", "existing")
    before = git_status(hist)
    ws4 = tmp / "history-ws-refused"
    code, out = run(["--name", "Demo", "--workspace", str(ws4), "--repo", str(hist), "--letter", "h"])
    check(code == 1 and "already has commits" in out and "--public-repo" in out and not ws4.exists() and git_status(hist) == before,
          "--repo with history without --public-repo: stop before anything is written; the repository is unchanged")

    ws5 = tmp / "history-ws-public"
    code, out = run(["--name", "Demo", "--workspace", str(ws5), "--repo", str(hist), "--letter", "h", "--public-repo"])
    check(code == 0 and not (hist / "tools").exists() and not (hist / "AGENTS.md").exists() and git_status(hist) == before,
          "--repo with history in no-trace mode: exit 0, nothing in the repository, git status unchanged")

    ws_force_foreign = tmp / "history-ws-force-refused"
    before_force_foreign = git_status(hist)
    code, out = run(["--name", "Demo", "--workspace", str(ws_force_foreign), "--repo", str(hist), "--letter", "h", "--force"])
    check(code == 1 and "already has commits" in out and "--public-repo" in out and not ws_force_foreign.exists()
          and git_status(hist) == before_force_foreign,
          "a foreign repository with history stays refused even with --force: the refusal names --public-repo and nothing is written")

    for refresh_lang in ("en", "ru"):
        deployed_ws = tmp / ("deployed-ws-" + refresh_lang)
        deployed_repo = tmp / ("deployed-repo-" + refresh_lang)
        deployed_repo.mkdir()
        git(deployed_repo, "init", "-q")
        code, out = run(["--name", "Demo", "--workspace", str(deployed_ws), "--repo", str(deployed_repo), "--letter", "d", "--lang", refresh_lang])
        check(code == 0, "usual mode first bootstrap before a root commit succeeds (%s)" % refresh_lang)
        git(deployed_repo, "add", "-A")
        git(deployed_repo, "commit", "-q", "-m", "bootstrapped")
        agents_file = deployed_repo / "AGENTS.md"
        reviewer_file = deployed_repo / "docs" / "REVIEWER_PROMPT.md"
        missing_budget = deployed_ws / "agents" / "model-budget.md"
        agents_file.write_bytes(agents_file.read_bytes() + b"\noutdated local edit\n")
        reviewer_file.write_bytes(reviewer_file.read_bytes() + b"\noutdated reviewer edit\n")
        missing_budget.unlink()
        code, out = run(["--name", "Demo", "--workspace", str(deployed_ws), "--repo", str(deployed_repo), "--letter", "d", "--lang", refresh_lang, "--force"])
        refusal = "nothing was written" if refresh_lang == "en" else "ничего не записано"
        check(code == 1 and "AGENTS.md" in out and "docs/REVIEWER_PROMPT.md" in out and refusal in out
              and b"outdated local edit" in agents_file.read_bytes() and not missing_budget.exists(),
              "usual mode --force in a bootstrapped repository: uncommitted template files are listed and refused before anything is written (%s)" % refresh_lang)
        protected = {
            "docs/backlog.md": b"the project's own backlog\n",
            "docs/PRODUCT_SPEC.md": b"the project's own specification\n",
            ".gitignore": b"the-project's-own-ignore\n",
        }
        for rel, data in protected.items():
            (deployed_repo / rel).write_bytes(data)
        git(deployed_repo, "add", "-A")
        git(deployed_repo, "commit", "-q", "-m", "project files and local template edits")
        code, out = run(["--name", "Demo", "--workspace", str(deployed_ws), "--repo", str(deployed_repo), "--letter", "d", "--lang", refresh_lang, "--force"])
        overwritten_word = "overwritten" if refresh_lang == "en" else "перезапис"
        check(code == 0 and b"outdated local edit" not in agents_file.read_bytes()
              and all((deployed_repo / rel).read_bytes() == data for rel, data in protected.items()),
              "usual mode --force refreshes a clean bootstrapped repository and never rewrites its backlog, spec or .gitignore (%s)" % refresh_lang)
        check(any(overwritten_word in line and "AGENTS.md" in line for line in out.splitlines()),
              "usual mode --force: the output names overwritten repository files (%s)" % refresh_lang)
        (deployed_repo / ".gitignore").unlink()
        git(deployed_repo, "add", "-A")
        git(deployed_repo, "commit", "-q", "-m", "remove gitignore")
        code, out = run(["--name", "Demo", "--workspace", str(deployed_ws), "--repo", str(deployed_repo), "--letter", "d", "--lang", refresh_lang, "--force"])
        check(code == 0 and (deployed_repo / ".gitignore").is_file()
              and (deployed_repo / ".gitignore").read_bytes() != protected[".gitignore"],
              "usual mode --force creates a missing protected project file without keeping the deleted custom one (%s)" % refresh_lang)

        enclosing = tmp / ("enclosing-" + refresh_lang)
        enclosing.mkdir()
        git(enclosing, "init", "-q")
        sub_repo = enclosing / "проект"
        shutil.copytree(deployed_repo, sub_repo, ignore=shutil.ignore_patterns(".git"))
        git(enclosing, "add", "-A")
        git(enclosing, "commit", "-q", "-m", "project in a subdirectory")
        sub_agents = sub_repo / "AGENTS.md"
        sub_agents.write_bytes(sub_agents.read_bytes() + b"\noutdated subdirectory edit\n")
        sub_ws = tmp / ("subdirectory-ws-" + refresh_lang)
        code, out = run(["--name", "Demo", "--workspace", str(sub_ws), "--repo", str(sub_repo), "--letter", "e", "--lang", refresh_lang, "--force"])
        check(code == 1 and "AGENTS.md" in out and b"outdated subdirectory edit" in sub_agents.read_bytes() and not sub_ws.exists(),
              "usual mode --force in a repository subdirectory: an uncommitted template file is refused before anything is written, even with a non-ASCII prefix (%s)" % refresh_lang)

        reviewer_before_link = reviewer_file.read_bytes()
        reviewer_file.unlink()
        try:
            os.link(deployed_repo / "docs" / "backlog.md", reviewer_file)
            linked = True
        except OSError:
            linked = False
            reviewer_file.write_bytes(reviewer_before_link)
        if linked:
            git(deployed_repo, "add", "-A")
            git(deployed_repo, "commit", "-q", "-m", "hard-linked reviewer prompt")
            backlog_before = (deployed_repo / "docs" / "backlog.md").read_bytes()
            code, out = run(["--name", "Demo", "--workspace", str(deployed_ws), "--repo", str(deployed_repo), "--letter", "d", "--lang", refresh_lang, "--force"])
            check(code == 0 and (deployed_repo / "docs" / "backlog.md").read_bytes() == backlog_before
                  and reviewer_file.read_bytes() != backlog_before,
                  "usual mode --force replaces a hard-linked template file without overwriting the protected file sharing its content (%s)" % refresh_lang)
            git(deployed_repo, "add", "-A")
            git(deployed_repo, "commit", "-q", "-m", "refresh after hard link")
        else:
            skip("os.link cannot make a hard link here")

        fail_ws = tmp / ("pult-fail-ws-" + refresh_lang)
        old_argv, old_stdout = sys.argv, sys.stdout
        old_read, old_write = npmod.read_own_running_pult, npmod.write_project_to_pult
        sys.argv = ["new-project.py", "--name", "Demo", "--workspace", str(fail_ws), "--repo", str(deployed_repo),
                    "--letter", "d", "--lang", refresh_lang, "--force", "--pult-url", "http://127.0.0.1:9"]
        npmod.read_own_running_pult = lambda *args, **kwargs: {"version": 1, "docs": {}}
        npmod.write_project_to_pult = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("test failure"))
        sys.stdout = io.StringIO()
        try:
            fail_code = npmod.main()
            fail_out = sys.stdout.getvalue()
        finally:
            sys.argv, sys.stdout = old_argv, old_stdout
            npmod.read_own_running_pult, npmod.write_project_to_pult = old_read, old_write
        err_word = "could not be written" if refresh_lang == "en" else "не удалось записать"
        over_at, err_at = fail_out.find(overwritten_word), fail_out.find(err_word)
        check(fail_code == 1 and over_at >= 0 and err_at > over_at,
              "usual mode --force: overwritten repository files are named even when the running-dashboard write fails (%s)" % refresh_lang)

    link_root = tmp / "copier-link-root"
    (link_root / "docs").mkdir(parents=True)
    link_target = link_root / "docs" / "backlog.md"
    link_target.write_text("the project's own backlog\n", encoding="utf-8")
    link_path = link_root / "AGENTS.md"
    if link_file(link_path, link_target):
        npmod.Copier(True, {}, unlink_first=(link_root,)).text(link_path, "replacement\n")
        check(not link_path.is_symlink() and link_path.read_text(encoding="utf-8") == "replacement\n"
              and link_target.read_text(encoding="utf-8") == "the project's own backlog\n",
              "Copier replaces a symlink itself under unlink_first instead of overwriting its target")
    else:
        skip("Windows cannot make a file symlink here")

    child = hist / "missing-child"
    ws_child = tmp / "history-ws-child"
    before_child = git_status(hist)
    code, out = run(["--name", "Demo", "--workspace", str(ws_child), "--repo", str(child), "--letter", "c"])
    check(code == 1 and "already has commits" in out and not ws_child.exists() and not child.exists() and git_status(hist) == before_child,
          "--repo naming a missing folder inside a repository with history: the parent's history is fail-closed, nothing is written")
    empty_git = tmp / "history-empty-git"
    empty_git.mkdir()
    git(empty_git, "init", "-q")
    check(not npmod.repo_has_history(empty_git), "repo_has_history: an empty repository with no commits is not 'history'")
    broken_git = tmp / "history-broken-git"
    broken_git.mkdir()
    (broken_git / ".git").write_text("garbage\n", encoding="utf-8")
    check(npmod.repo_has_history(broken_git), "repo_has_history: git's refusal is fail-closed, not 'no history'")

    ws6, repo6 = tmp / "history-ws-interactive", tmp / "history-repo-interactive"
    repo6.mkdir()
    git(repo6, "init", "-q")
    (repo6 / "code.txt").write_text("code\n", encoding="utf-8")
    git(repo6, "add", "code.txt")
    git(repo6, "commit", "-q", "-m", "existing")
    before6 = git_status(repo6)
    code, out = run(["--interactive", "--pult-url", "http://127.0.0.1:9"], first_run_input(ws6, repo6, "i", "yes"))
    check(code == 0 and "no-trace mode" in out and not (repo6 / "tools").exists() and git_status(repo6) == before6
          and (ws6 / "templates" / "repo-draft" / "AGENTS.md").is_file(),
          "interactive first run with repository history: the no-trace question is asked; yes means nothing in the repository and an unchanged status")
    ws7 = tmp / "history-ws-interactive-no"
    code, out = run(["--interactive", "--pult-url", "http://127.0.0.1:9"], first_run_input(ws7, repo6, "i", "no"))
    check(code == 1 and "Continue in no-trace mode" in out and "Stopped before anything was written" in out
          and not ws7.exists() and git_status(repo6) == before6,
          "interactive first run with repository history: answering no stops before anything is written, with the question and refusal printed")

    orphan = tmp / "history-orphan"
    orphan.mkdir()
    git(orphan, "init", "-q")
    (orphan / "code.txt").write_text("code\n", encoding="utf-8")
    git(orphan, "add", "code.txt")
    git(orphan, "commit", "-q", "-m", "existing")
    git(orphan, "checkout", "-q", "--orphan", "orphan")
    check(npmod.repo_has_history(orphan), "repo_has_history: an orphan HEAD does not hide existing commits")
    saved_git = {k: os.environ.get(k) for k in ("GIT_DIR", "GIT_WORK_TREE")}
    os.environ["GIT_DIR"] = str(hist / ".git")
    os.environ["GIT_WORK_TREE"] = str(hist)
    try:
        check(not npmod.repo_has_history(empty_git), "repo_has_history: GIT_DIR/GIT_WORK_TREE of the caller do not redirect the check")
    finally:
        for k, v in saved_git.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    ws_nested = tmp / "history-ws-nested"
    code, out = run(["--name", "Demo", "--workspace", str(ws_nested), "--repo", str(ws_nested / "agents"), "--letter", "n", "--public-repo"])
    check(code == 1 and not (ws_nested / "agents").exists(),
          "--public-repo with the repository inside the workspace: refused before workspace files can land in the repository")

    offline_ws = tmp / "offline-shared-ws"
    offline_repo = tmp / "offline-repo-a"
    offline_repo.mkdir()
    code, out = run(["--name", "One", "--workspace", str(offline_ws), "--repo", str(offline_repo), "--letter", "a"])
    check(code == 0, "offline dashboard, first project: the seed is written")
    offline_repo_b = tmp / "offline-repo-b"
    offline_repo_b.mkdir()
    code, out = run(["--name", "Two", "--workspace", str(offline_ws), "--repo", str(offline_repo_b), "--letter", "b"])
    check(code == 1 and "dashboard" in out and not (offline_ws / "agents" / "two-profile.md").exists(),
          "offline dashboard, second project in the same workspace: refusal instead of losing its letter or overwriting the pending seed")

    ru_ws, ru_repo = tmp / "first-ws-ru", tmp / "first-repo-ru"
    ru_repo.mkdir()
    code, out = run(["--interactive"], first_run_input(ru_ws, ru_repo, "r", lang="ru"))
    check(code == 0 and "- Language: ru" in (ru_ws / "agents" / "demo-profile.md").read_text(encoding="utf-8")
          and "Правила для всех агентов" in (ru_repo / "AGENTS.md").read_text(encoding="utf-8"),
          "interactive first run in Russian: the chosen language drives the templates and the profile")

    eof_ws, eof_repo = tmp / "eof-ws", tmp / "eof-repo"
    eof_input = "\n".join(["en", "Demo", str(eof_ws), str(eof_repo), "Windows", "Windows, Linux", "e",
                           "yes", "no", "unknown", "yes", "no", "unknown", "yes", "no", "unknown", "owner", "Claude Code", "Devin"]) + "\n"
    code, out = run(["--interactive"], eof_input)
    check(code == 1 and not eof_ws.exists(), "interactive first run: EOF is not a silent acceptance of the remaining defaults")
    code, out = run(["--interactive"], "")
    check(code == 1 and "Traceback" not in out and "input" in out.lower(),
          "interactive first run: EOF at the language question is a clean refusal, not a traceback")


def main():
    drop_git_env()          # started from a hook, or with GIT_DIR set, the smoke must work in its temporary folders, not in the caller's repository
    check(bool(SIGNAL_HEADS) and not SIGNAL_HEADS_ERROR,
          "new-project.py gives SIGNAL_HEADS, the signal heading prefixes this test takes from it %s" % SIGNAL_HEADS_ERROR)
    tmp = Path(tempfile.mkdtemp(prefix="prorab-smoke-")).resolve()
    try:
        first_run_checks(tmp)
        for lang in ("en", "ru"):
            print("--lang", lang)
            ph = "<workspace>" if lang == "en" else "<рабочая папка>"
            # 1) the usual mode
            ws, repo = tmp / lang / "n-ws", tmp / lang / "n-repo"
            repo.mkdir(parents=True)
            code, out = run(["--name", "Demo", "--workspace", str(ws), "--repo", str(repo), "--letter", "d", "--lang", lang])
            check(code == 0, "usual mode: exit 0")
            check("--allow-empty" not in out, "usual mode: a folder that is not a repository gets no root-commit advice (the nogit warning covers it)")
            if shutil.which("git"):
                old = tmp / lang / "old-repo"
                old.mkdir(parents=True)
                genv = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t", GIT_CONFIG_GLOBAL=os.devnull)
                subprocess.run(["git", "-C", str(old), "init", "-q"], env=genv, capture_output=True)
                subprocess.run(["git", "-C", str(old), "commit", "-q", "--allow-empty", "-m", "existing"], env=genv, capture_output=True)
                code, o2 = run(["--name", "Demo", "--workspace", str(tmp / lang / "old-ws"), "--repo", str(old), "--lang", lang, "--public-repo"])
                check(code == 0 and "--allow-empty" not in o2, "a repository that already has commits gets no empty-root-commit advice")
                fresh = tmp / lang / "fresh-repo"
                fresh.mkdir(parents=True)
                subprocess.run(["git", "-C", str(fresh), "init", "-q"], env=genv, capture_output=True)
                code, o3 = run(["--name", "Demo", "--workspace", str(tmp / lang / "fresh-ws"), "--repo", str(fresh), "--lang", lang])
                s4 = "4. In the repository" if lang == "en" else "4. В репозитории"
                check(code == 0 and "--allow-empty" in o3 and "branch -M main" in o3 and s4 in o3 and o3.index("--allow-empty") < o3.index(s4),
                      "a repository after git init with no commits gets the root commit step (with git branch -M main), before the first commit of the templates")
                broken = tmp / lang / "broken-repo"
                broken.mkdir(parents=True)
                (broken / ".git").write_text("garbage\n", encoding="utf-8")   # git answers with a code other than 1: not "no commits"
                code, o5 = run(["--name", "Demo", "--workspace", str(tmp / lang / "broken-ws"), "--repo", str(broken), "--lang", lang])
                want_git_unknown = "git cannot answer" if lang == "en" else "git не может ответить"
                check(code == 1 and not (tmp / lang / "broken-ws").exists() and want_git_unknown in o5.lower(),
                      "a folder with a broken .git is fail-closed with its own git-unknown message: the usual mode stops before anything is written")
            check(all((repo / "tools" / n).exists() for n in SCRIPTS), "usual mode: the scripts are in the repository")
            trepo = HERE.parent / ("templates" if lang == "en" else "ru/templates") / "repo"
            for name, res in (("AGENTS.md", "AGENTS.md"), ("CLAUDE.md", "CLAUDE.md"), ("_github/pull_request_template.md", ".github/pull_request_template.md")):
                top, low = parts_of(trepo / name)
                got = lines_at(repo / res)
                bad = [x[:50] for x in top + low if times(x, got) != 1]
                check(len(top) >= 3 and len(low) >= 2 and not bad and not [x for x in got if x.startswith(MARK)],
                      "usual mode: %s — every line of the template is in the repository once, the divider line is gone %s" % (name, bad[:2]))
            check(not list((ws / "agents").glob("*-rules.md")) and (repo / "docs" / "REVIEWER_PROMPT.md").is_file(),
                  "usual mode: no rules file in the workspace, docs/REVIEWER_PROMPT.md is in the repository")
            for tl in ("templates", "ru/templates"):
                for name in ("AGENTS.md", "CLAUDE.md", "_github/pull_request_template.md"):
                    whole = lines_at(HERE.parent / tl / "repo" / name)
                    div = next((k for k, x in enumerate(whole) if x.startswith(MARK)), len(whole))
                    span = signal_span(whole) if name == "AGENTS.md" else None
                    above = [x for k, x in enumerate(whole[:div]) if not (span and span[0] <= k < span[1])]
                    hit = process_words(above, METHOD)
                    check(not hit, "the template %s/repo/%s: no word of the process above the divider outside the signal section "
                          "(no substitution; only a METHOD phrase, which the draft loses, may hold one) %s" % (tl, name, hit))
                    twice = sorted({x[:40] for x in whole if len(x.strip()) >= 20 and whole.count(x) > 1})
                    check(not twice, "the template %s/repo/%s: no line of 20+ characters is there twice (such a line would escape the once-only checks) %s" % (tl, name, twice))
                internals = ["%s: %s" % (p.name, x.strip()[:50]) for p, t in texts(HERE.parent / tl / "repo") for x in t.splitlines() if "new-project" in x]
                check(not internals, "the templates %s/repo name no package internals (new-project.py): in the usual mode a whole "
                      "template goes into the repository %s" % (tl, internals[:2]))
            check((ws / "tools" / "tests-lock.ps1").exists() and (ws / "tools" / "check-lock-share.py").exists(),
                  "usual mode: tests-lock.ps1 and check-lock-share.py are in the workspace")
            check((ws / "tools" / "check-internal-words.py").is_file() and not any(repo.rglob("check-internal-words.py")),
                  "usual mode: check-internal-words.py is in <workspace>/tools/ and not in the repository")
            wsr = (ws / "README.md").read_text(encoding="utf-8") if (ws / "README.md").exists() else ""
            check("-internal-words.txt` " in wsr and "demo-internal-words" not in wsr,
                  "usual mode: the workspace README names the per-project list with a placeholder the bootstrap does not replace")
            lock = (ws / "tools" / "tests-lock.ps1").read_text(encoding="utf-8") if (ws / "tools" / "tests-lock.ps1").exists() else ""
            check(("время" in lock) == (lang == "ru"), "tests-lock.ps1 is in the language of --lang")
            instr = ws / "templates" / "texts" / "coordinator-instructions.md"
            it = instr.read_text(encoding="utf-8") if instr.exists() else ""
            check(instr.exists() and str(ws).replace("\\", "/") in it and str(repo).replace("\\", "/") in it
                  and "<workspace>" not in it and "<path to the repository>" not in it
                  and "<рабочая папка>" not in it and "<путь к репозиторию>" not in it,
                  "coordinator-instructions.md: the workspace and repository placeholders are replaced at bootstrap (the rest are for the owner)")
            check("tools/REVIEWER_PROMPT.md" in out and "coordinator-instructions.md" in out,
                  "usual mode: the memo names the fallback reviewer prompt and the chat instructions file to fill in")
            left = left_placeholders(ws, SUBST_NAMES + SUBST_WS + SUBST_REPO) + left_placeholders(repo, SUBST_NAMES + SUBST_WS)
            check(not left, "usual mode: no placeholder of the substitution list (<project-slug> among them) is left in the workspace or the repository %s" % left[:3])
            sibling = "port to <sibling-project>" if lang == "en" else "перенести в <соседний-проект>"
            check(sibling in "\n".join(lines_at(repo / "AGENTS.md")),
                  "usual mode: the sibling project's mark in AGENTS.md keeps its placeholder — it is not the project's own name")
            sib = "<sibling-project>" if lang == "en" else "<соседний-проект>"
            cmsg = "\n".join(lines_at(ws / "templates" / "texts" / "coord-message.md"))
            check(sib in cmsg and "demo" in cmsg and cmsg.index(sib) < cmsg.index("demo"),
                  "usual mode: coord-message.md keeps %s — the addressee is another coordinator's mailbox, not this "
                  "project's (the sender got the slug)" % sib)
            crd = "\n".join(lines_at(ws / "coord" / "README.md"))
            check(sib in crd and "to-demo" in crd,
                  "usual mode: coord/README.md keeps the sibling placeholder and still got this project's own box (to-demo)")
            filled = {rel: (ws / rel).read_bytes() + b"\nfilled in by the project\n"
                      for rel in ("agents/internal-words.txt", "agents/model-budget.md", "coord/shared.md",
                                  "templates/texts/coordinator-instructions.md", "pult/README.md")}
            for rel, data in filled.items():
                (ws / rel).write_bytes(data)
            (repo / "AGENTS.md").write_bytes((repo / "AGENTS.md").read_bytes() + b"\nchanged in the repository\n")     # git keeps that history
            code, forced = run(["--name", "Demo", "--workspace", str(ws), "--repo", str(repo), "--letter", "d", "--lang", lang, "--force"])
            kept = {rel: sorted((ws / rel).parent.glob("%s.before-force-*%s" % (Path(rel).stem, Path(rel).suffix))) for rel in filled}
            mine = [rel for rel in filled if not rel.startswith("pult/")]
            check(code == 0 and all(len(kept[rel]) == 1 and kept[rel][0].read_bytes() == filled[rel] and kept[rel][0].name in forced for rel in mine),
                  "usual mode, --force over files the project filled in (the word list, model-budget.md, coord/shared.md, a text sample): "
                  "each is kept as a copy next to it, and the memo names every copy %s" % {r: [k.name for k in v] for r, v in kept.items()})
            check(not kept["pult/README.md"] and not list((ws / "agents").glob("numbers.before-force-*"))
                  and not [p for p in repo.rglob("*before-force*")],
                  "usual mode, --force: no copy of the dashboard's files, of a file nobody changed, or of anything in the repository (git keeps its history)")
            for copy in [k for v in kept.values() for k in v]:
                os.unlink(str(copy))
            inner = tmp / lang / "ws with its repo"
            (inner / "repo").mkdir(parents=True)
            run(["--name", "Demo", "--workspace", str(inner), "--repo", str(inner / "repo"), "--lang", lang])
            (inner / "repo" / "AGENTS.md").write_bytes((inner / "repo" / "AGENTS.md").read_bytes() + b"\nchanged\n")
            code, _ = run(["--name", "Demo", "--workspace", str(inner), "--repo", str(inner / "repo"), "--lang", lang, "--force"])
            check(code == 0 and not list((inner / "repo").rglob("*before-force*")),
                  "usual mode, a repository inside the workspace: --force makes no copy in the repository either")
            nest = tmp / lang / "repo holding a ws"
            nest.mkdir()
            code, nout = run(["--name", "Demo", "--workspace", str(nest / "ws"), "--repo", str(nest), "--lang", lang])
            check(code == 2 and "inside" in nout and not (nest / "ws").exists() and not any(nest.iterdir()),
                  "usual mode, a workspace inside the repository: refused (exit 2) before anything is written")
            nest2 = tmp / lang / "Cased Repo"
            if os.name == "nt":
                nest2.mkdir()
                code, nout = run(["--name", "Demo", "--workspace", str(nest2).swapcase() + "\\ws", "--repo", str(nest2), "--lang", lang])
                check(code == 2 and "inside" in nout and not any(nest2.iterdir()),
                      "usual mode, Windows: a workspace inside the repository named in other letter case is still refused")
            else:
                skip("a workspace inside the repository in other letter case: the letter case matters on this file system")
            # 2) the public mode
            ws, repo = tmp / lang / "p-ws secret", tmp / lang / "p-repo"
            repo.mkdir(parents=True)
            code, out = run(["--name", "Demo", "--workspace", str(ws), "--repo", str(repo), "--letter", "d", "--lang", lang, "--public-repo"])
            check(code == 0, "public mode: exit 0")
            check(not any(repo.rglob("*")), "public mode: nothing of the package is in the repository")
            check(all((ws / "tools" / n).exists() for n in SCRIPTS), "public mode: the scripts are in <workspace>/tools/")
            check((ws / "tools" / "check-internal-words.py").is_file() and not any((ws / "templates").rglob("check-internal-words.py")),
                  "public mode: check-internal-words.py is in <workspace>/tools/ and not in the draft")
            check('install-hooks.py" --internal-words "%s"' % (ws / "agents" / "internal-words.txt").as_posix() in out,
                  "public mode: the memo gives the command that installs the internal-words pre-push hook, with the list's path")
            draft = ws / "templates" / "repo-draft"
            want = [".gitignore", "AGENTS.md", "CLAUDE.md", "_github/pull_request_template.md", "_github/workflows/backlog-check.yml",
                    "docs/PRODUCT_SPEC.md", "docs/backlog.md", "docs/bugs/_TEMPLATE.md"]
            check(all((draft / w).is_file() for w in want) and not (draft / ".github").exists(),
                  "public mode: the draft holds the templates, with _github and not .github")
            head3 = lines_at(draft / "AGENTS.md")[2:3]
            check(head3 in (["Rules for all agents."], ["Правила для всех агентов."]) and all(w in "\n".join(lines_at(tmp / lang / "n-repo" / "AGENTS.md")[:4]) for w in ("Devin", "Prorab")),
                  "public mode: the draft's AGENTS.md names neither the method nor the agents in its first line; the usual-mode file keeps both %s" % head3)
            agents_draft = (draft / "AGENTS.md").read_text(encoding="utf-8")
            check("Devin" not in agents_draft and "Claude Code" not in agents_draft,
                  "public mode: the draft's AGENTS.md does not name the example product agents anywhere (%s)" % lang)
            code, again = run(["--name", "Demo", "--workspace", str(ws), "--repo", str(repo), "--letter", "d", "--lang", lang, "--public-repo"])
            check(code == 0 and (ws / "agents" / "demo-rules.md").as_posix() in again and ("left as it is" in again or "оставлен как есть" in again),
                  "public mode, a second run without --force: the memo says the rules file was already there and was left as it is")
            left = left_placeholders(ws, SUBST_NAMES + SUBST_WS + SUBST_REPO) + left_placeholders(ws / "templates" / "repo-draft", SUBST_NAMES + SUBST_WS)
            check(not left, "public mode: no placeholder of the substitution list (<project-slug> among them) is left in the workspace or the draft %s" % left[:3])
            rules_file = ws / "agents" / "demo-rules.md"
            fresh_rules = rules_file.read_bytes()
            filled = fresh_rules + "\n## The project's own rule\n- filled in by the coordinator\n".encode("utf-8")
            rules_file.write_bytes(filled)
            rewritten = (draft / "AGENTS.md").read_bytes() + b"\nthe project's own words\n"
            (draft / "AGENTS.md").write_bytes(rewritten)
            code, forced = run(["--name", "Demo", "--workspace", str(ws), "--repo", str(repo), "--letter", "d", "--lang", lang, "--public-repo", "--force"])
            copies = sorted((ws / "agents").glob("demo-rules.before-force-*.md"))
            forced_first = forced
            check(code == 0 and len(copies) == 1 and copies[0].read_bytes() == filled and rules_file.read_bytes() == fresh_rules
                  and copies[0].name in forced,
                  "public mode, --force over a filled rules file: the file is the templates' again, the filled one is kept as a copy next to it, and the memo names the copy %s" % [c.name for c in copies])
            code, forced = run(["--name", "Demo", "--workspace", str(ws), "--repo", str(repo), "--letter", "d", "--lang", lang, "--public-repo", "--force"])
            check(code == 0 and len(sorted((ws / "agents").glob("demo-rules.before-force-*.md"))) == 1 and "before-force" not in forced,
                  "public mode, --force over a rules file that is the templates' own: no copy is made")
            for c in copies:
                os.unlink(str(c))
            beside = sorted((ws / "templates").glob("repo-draft.before-force-*"))
            check(len(beside) == 1 and (beside[0] / "AGENTS.md").read_bytes() == rewritten and not list(draft.rglob("*before-force*"))
                  and beside[0].name in forced_first,
                  "public mode, --force over a rewritten draft: the old file waits beside the draft, under the same path — not inside "
                  "the draft, which goes into the repository — and the memo names it %s" % [b.name for b in beside])
            for b in beside:
                rmtree(b)
            check(not (draft / "docs" / "REVIEWER_PROMPT.md").exists() and (ws / "tools" / "REVIEWER_PROMPT.md").is_file(),
                  "public mode: no docs/REVIEWER_PROMPT.md in the draft — the project's prompt is <workspace>/tools/REVIEWER_PROMPT.md")
            rules = ws / "agents" / "demo-rules.md"
            rl = lines_at(rules)
            check(rules.is_file() and rl[:1] and rl[0].startswith("# Demo") and ph not in "\n".join(rl) and str(ws).replace("\\", "/") in "\n".join(rl)
                  and rules.as_posix() in out,
                  "public mode: the rules file <workspace>/agents/<project-slug>-rules.md is written, with its header and the real workspace path, and the memo names it")
            for name in ("AGENTS.md", "CLAUDE.md"):
                full = lines_at(trepo / name)
                top, low = parts_of(trepo / name)
                span = signal_span(full) if name == "AGENTS.md" else None
                sig = [x for x in full[span[0]:span[1]] if x.strip() and full.count(x) == 1] if span else []
                top = [x for x in top if x not in sig]
                low = [x for x in low if x not in sig]
                dl = lines_at(draft / name)
                bad = [x[:50] for x in top if times(x, dl, METHOD) != 1 or times(x, rl, METHOD)] + [x[:50] for x in low if times(x, rl) != 1 or times(x, dl)]
                bad_sig = [x[:50] for x in sig if times(x, rl) != 1 or times(x, dl)]
                check(len(top) >= 3 and len(low) >= 2 and not bad and not bad_sig and not [x for x in dl + rl if x.startswith(MARK)],
                      "public mode: %s — the lines above the divider are in the draft once, the lines below it and the signal section in the rules file once, none in both %s" % (name, (bad + bad_sig)[:2]))
            top, low = parts_of(trepo / "_github" / "pull_request_template.md")
            dl = lines_at(draft / "_github" / "pull_request_template.md")
            # its "Review" heading is also a heading of the rules, so only the table lines are looked for there
            check(len(top) >= 3 and len(low) >= 2 and all(times(x, dl) == 1 for x in top) and not any(times(x, dl) for x in low)
                  and not any(times(x, rl) for x in low if x.startswith("|")) and "ai-review" not in "\n".join(dl).lower(),
                  "public mode: the PR template — its review table is neither in the draft nor in the rules file")
            words_in = sorted({"%s: %s" % (p.relative_to(draft).as_posix(), w) for p, t in texts(draft) for w in process_words(t.splitlines())})
            check(len(list(texts(draft))) >= len(want) and not words_in,
                  "public mode: no file of the real draft holds a word of the process (no substitution, no exception) %s" % words_in[:4])
            leaks = []
            for p, t in texts(draft):
                for needle in (str(ws), str(ws).replace("\\", "/"), "p-ws secret", ph, "Prorab"):
                    if needle in t or (needle == "Prorab" and "prorab" in t.lower()):
                        leaks.append("%s: %s" % (p.relative_to(draft), needle))
            check(not leaks, "public mode: no workspace path, leftover %s or the method's name in the draft files %s" % (ph, leaks[:3]))
            # --check-draft over the fresh draft, over a rewritten one and over a usual-mode repository
            code, cout = run(["--lang", lang, "--check-draft", str(draft)])
            check(code == 1 and "AGENTS.md" in cout, "check-draft: the fresh draft is an error (exit 1)")
            rw = tmp / lang / "rewritten"
            for w in want:
                f = rw / w
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("".join("own line %d of %s: the project says it in its own way\n" % (i, f.name) for i in range(1, 12)), encoding="utf-8")
            code, cout = run(["--check-draft", str(rw)])
            check(code == 0 and "errors: 0" in cout.replace("ошибок: 0", "errors: 0"), "check-draft: a draft rewritten in other words passes")
            # a realistic finished draft: the text rewritten, .gitignore and the CI workflow kept as in the template (they are code, not prose)
            real = tmp / lang / "realistic"
            for w in want:
                f = real / w
                f.parent.mkdir(parents=True, exist_ok=True)
                if w.endswith(".md"):
                    f.write_text("".join("own line %d of %s: the project says it in its own way\n" % (i, f.name) for i in range(1, 12)), encoding="utf-8")
                else:
                    shutil.copy(str(draft / w), str(f))
            vend = real / "node_modules" / "pkg"
            vend.mkdir(parents=True)
            shutil.copy(str(draft / "AGENTS.md"), str(vend / "AGENTS.md"))        # a copy in a vendor folder is not looked at
            code, cout = run(["--check-draft", str(real)])
            check(code == 0 and ".gitignore" not in cout and "node_modules" not in cout,
                  "check-draft: a finished draft with the template's .gitignore and CI workflow passes (and a copy in node_modules is not looked at) [%s]" % cout.strip()[-160:])
            half = tmp / lang / "half"
            half.mkdir(parents=True, exist_ok=True)
            src_lines = (draft / "AGENTS.md").read_text(encoding="utf-8").splitlines()
            long_lines = [x for x in src_lines if len(x.strip()) >= 40][:4]
            check(len(long_lines) == 4, "check-draft: the test has four long lines of the package's AGENTS.md to copy (%d)" % len(long_lines))
            (half / "AGENTS.md").write_text("\n".join(long_lines + ["own sentence %d, said otherwise and long enough to count" % i for i in range(14)]) + "\n", encoding="utf-8")
            code, cout = run(["--lang", lang, "--check-draft", str(half)])
            check(code == 0 and ("warnings: 1" in cout or "предупреждений: 1" in cout),
                  "check-draft: four long identical lines are one warning, not an error [%s]" % cout.strip().splitlines()[-2:])
            nw = re.search(r"AGENTS\.md — (\d+) ", cout)
            nw = int(nw.group(1)) if nw else 0
            want_w = ("long lines are the package's" if lang == "en" else
                      ("длинные строки совпадают" if 2 <= nw % 10 <= 4 and not 12 <= nw % 100 <= 14 else "длинных строк совпадают"))
            check(nw >= 3 and ("%d %s" % (nw, want_w)) in cout,
                  "check-draft: the warning uses the form for the number (3 длинные строки, 5 длинных строк) [%s]" % cout.strip().splitlines()[:1])
            two = tmp / lang / "two-long"
            two.mkdir(parents=True, exist_ok=True)
            (two / "AGENTS.md").write_text("\n".join(long_lines[:2] + ["own sentence %d, said otherwise and long enough to count" % i for i in range(16)]) + "\n", encoding="utf-8")
            code, cout = run(["--lang", lang, "--check-draft", str(two)])
            check(code == 0 and ("warnings: 0" in cout or "предупреждений: 0" in cout),
                  "check-draft: two long identical lines are no warning [%s]" % cout.strip().splitlines()[-2:])
            # a file is compared with the template at the same path: a backlog.md at the root is not docs/backlog.md; the forms are not compared
            other = tmp / lang / "other-paths"
            (other / "docs" / "bugs").mkdir(parents=True, exist_ok=True)
            shutil.copy(str(draft / "docs" / "backlog.md"), str(other / "backlog.md"))
            shutil.copy(str(draft / "docs" / "bugs" / "_TEMPLATE.md"), str(other / "docs" / "bugs" / "_TEMPLATE.md"))
            code, cout = run(["--lang", lang, "--check-draft", str(other)])
            check(code == 1 and ("files: 0" in cout or "файлов: 0" in cout) and "errors: 0" in cout.replace("ошибок: 0", "errors: 0"),
                  "check-draft: the same name at another path and the forms (docs/bugs/_TEMPLATE.md) are not compared, and a run that finds none of the templates is exit 1, not a pass [%s]" % cout.strip().splitlines()[-2:])
            # a file that cannot be compared is an error, not a silent pass; names are found ignoring case (agents.md)
            bad_enc = tmp / lang / "bad-encoding"
            bad_enc.mkdir(parents=True, exist_ok=True)
            (bad_enc / "AGENTS.md").write_bytes((draft / "AGENTS.md").read_text(encoding="utf-8").encode("utf-16"))
            code, cout = run(["--lang", lang, "--check-draft", str(bad_enc)])
            check(code == 1 and "AGENTS.md" in cout and "UTF-8" in cout, "check-draft: a template saved in UTF-16 cannot be compared: an error (exit 1) [%s]" % cout.strip().splitlines()[-2:])
            low = tmp / lang / "lower-case-name"
            low.mkdir(parents=True, exist_ok=True)
            shutil.copy(str(draft / "AGENTS.md"), str(low / "agents.md"))
            code, cout = run(["--lang", lang, "--check-draft", str(low)])
            check(code == 1 and "agents.md" in cout, "check-draft: agents.md is the template's AGENTS.md whatever the file system says about cases [%s]" % cout.strip().splitlines()[-2:])
            empty = tmp / lang / "empty-folder"
            empty.mkdir(parents=True, exist_ok=True)
            code, cout = run(["--lang", lang, "--check-draft", str(empty)])
            check(code == 1, "check-draft: an empty folder checked nothing: exit 1 [%s]" % cout.strip().splitlines()[-2:])
            # several folders: a good one next to one with nothing to check is still exit 1; every message names its folder
            code, cout = run(["--lang", lang, "--check-draft", str(rw), str(empty)])
            check(code == 1, "check-draft: a passing folder plus a folder with nothing to check is exit 1, not a pass [%s]" % cout.strip().splitlines()[-2:])
            code, cout = run(["--lang", lang, "--check-draft", str(half), str(two)])
            check(code == 0 and (str(half) + "/AGENTS.md") in cout,
                  "check-draft: with several folders the message names the folder of the file [%s]" % cout.strip().splitlines()[:1])
            # the signal block and the verdict form (inside ``` in the templates) are protocol: kept word for word, not a warning
            proto = []
            for name in ("AGENTS.md", "docs/REVIEWER_PROMPT.md"):     # from the usual-mode repository: the draft has neither block
                inside = False
                for x in (tmp / lang / "n-repo" / name).read_text(encoding="utf-8").splitlines():
                    if x.strip().startswith("```"):
                        if inside:
                            break                                    # the first block only, like _protocol_lines
                        inside = True
                        continue
                    if inside and len(x.strip()) >= 40:
                        proto.append((name, x))
            pr = tmp / lang / "protocol"
            (pr / "docs").mkdir(parents=True, exist_ok=True)
            for name in ("AGENTS.md", "docs/REVIEWER_PROMPT.md"):
                own = [x for n, x in proto if n == name]
                (pr / name).write_text("\n".join(own + ["own sentence %d, said otherwise and long enough to count" % i for i in range(30)]) + "\n", encoding="utf-8")
            code, cout = run(["--lang", lang, "--check-draft", str(pr)])
            check(len([1 for n, _ in proto if n == "AGENTS.md"]) >= 3 and code == 0 and ("warnings: 0" in cout or "предупреждений: 0" in cout),
                  "check-draft: the signal block and the verdict form kept word for word are no warning (%d protocol lines) [%s]" % (len(proto), cout.strip().splitlines()[-2:]))
            ws_u, repo_u = tmp / lang / "u-ws", tmp / lang / "u-repo"
            repo_u.mkdir(parents=True)
            run(["--name", "Demo", "--workspace", str(ws_u), "--repo", str(repo_u), "--lang", lang])
            code, cout = run(["--check-draft", str(repo_u)])
            check(code == 1 and "AGENTS.md" in cout, "check-draft: a usual-mode repository (placeholders replaced) is an error")
            check('python "%s/tools/install-hooks.py"' % str(ws).replace("\\", "/") in out,
                  "public mode: step 4 quotes the installer's path (it has a space in it)")
            check("CLAUDE.md" in out and "docs/06-safety.md" in out, "public mode: the warning about rewriting the templates is printed")
            check("repo-draft" in out and "--check-draft" in out and "docs/bugs/_TEMPLATE.md" in out,
                  "public mode: the memo names the draft, the check and the list of what the repository needs")
            words = ws / "agents" / "internal-words.txt"
            check(words.is_file() and words.as_posix() in out, "public mode: the list of internal words is in the workspace and named in the memo")
            check(not any("internal-words" in p.name for p in draft.rglob("*")), "public mode: the draft holds no copy of the list of internal words")
            check("tools/REVIEWER_PROMPT.md" in out and "coordinator-instructions.md" in out,
                  "public mode: the memo names the fallback reviewer prompt and the chat instructions file to fill in")
            if shutil.which("git"):
                pubr = tmp / lang / "pub-fresh"
                pubr.mkdir(parents=True)
                subprocess.run(["git", "-C", str(pubr), "init", "-q"], env=genv, capture_output=True)
                code, o4 = run(["--name", "Demo", "--workspace", str(tmp / lang / "pub-fresh-ws"), "--repo", str(pubr), "--lang", lang, "--public-repo"])
                s4p = "4. From the repository folder" if lang == "en" else "4. Из папки репозитория"
                check(code == 0 and "--allow-empty" in o4 and s4p in o4 and o4.index("--allow-empty") < o4.index(s4p),
                      "public mode: the empty-root-commit advice is printed before the first-commit step")
            # 3) a repeat in the public mode over a repository that had the scripts
            (repo / "tools").mkdir(exist_ok=True)
            (repo / "tools" / "ai-review.py").write_text("# old\n", encoding="utf-8")
            shutil.copy(str(draft / "AGENTS.md"), str(repo / "AGENTS.md"))      # a template left by an earlier run
            code, out = run(["--name", "Demo", "--workspace", str(ws), "--repo", str(repo), "--lang", lang, "--public-repo", "--force"])
            check(code == 0 and ("is already in the repository" in out or "уже есть в репозитории" in out),
                  "public mode over old scripts: the warning is printed")
            check("still the package's template" in out or "всё ещё шаблон пакета" in out,
                  "public mode over an old template: the warning is printed")
        # 4) the hook text
        print("install-hooks.py")
        hooks_checks(tmp)
        # 4b) the dashboard's coordinator mail
        print("pult/server.py")
        pult_checks(tmp)
        print("check-lock-share.py")
        share_checks(tmp)
        print("hub-hook.py")
        hub_hook_checks(tmp)
        plural_checks()
        # 5) PowerShell: the lock scripts
        print("tests-lock.ps1")
        powershell_checks(tmp)
        # 6) refusals
        # a template that lost its divider line: --public-repo stops before anything is written (a copy of the package is damaged, not the package)
        pk = tmp / "pkg-copy"
        shutil.copytree(str(HERE.parent / "templates"), str(pk / "templates"))
        shutil.copytree(str(HERE.parent / "ru"), str(pk / "ru"), ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(str(HERE), str(pk / "tools"), ignore=shutil.ignore_patterns("gitleaks", "__pycache__", "data", "inbox"))
        (tmp / "nd-repo").mkdir()

        def broken(name, change, what):
            """The template `name` in the copy of the package, changed; both modes must stop before anything is written."""
            src = HERE.parent / "templates" / "repo" / name
            dst = pk / "templates" / "repo" / name
            lines = change(src.read_text(encoding="utf-8").split("\n"))
            n = sum(1 for x in lines if x.startswith(MARK))
            with open(str(dst), "w", encoding="utf-8", newline="") as fh:
                fh.write("\n".join(lines))
            try:
                for mode in ([], ["--public-repo"]):
                    pr = subprocess.run([sys.executable, str(pk / "tools" / "new-project.py"), "--name", "Demo", "--workspace", str(tmp / "nd-ws"),
                                         "--repo", str(tmp / "nd-repo")] + mode, capture_output=True, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
                    out = pr.stdout.decode("utf-8", "replace") + pr.stderr.decode("utf-8", "replace")
                    check(pr.returncode == 1 and "PROCESS-RULES-BELOW" in out and ("%s: %d" % (name, n)) in out
                          and not (tmp / "nd-ws").exists() and not any((tmp / "nd-repo").iterdir()),
                          "%s, %s mode: exit 1 before anything is written, the message names the file and the number of divider lines (%d)"
                          % (what, "public" if mode else "usual", n))
            finally:
                shutil.copy(str(src), str(dst))

        def first(lines):
            return next(i for i, x in enumerate(lines) if x.startswith(MARK))
        broken("AGENTS.md", lambda ls: [x for x in ls if not x.startswith(MARK)], "AGENTS.md without its divider line")
        broken("AGENTS.md", lambda ls: ls[:3] + [ls[first(ls)]] + ls[3:], "AGENTS.md with a second divider line above the first one")
        broken("CLAUDE.md", lambda ls: ls + [ls[first(ls)], "a line below it"], "CLAUDE.md with a second divider line below the first one")
        broken("_github/pull_request_template.md", lambda ls: ls + [ls[first(ls)]], "the PR template with a second divider line below the first one")
        pr = subprocess.run([sys.executable, str(pk / "tools" / "new-project.py"), "--name", "Demo", "--workspace", str(tmp / "nd-ws"),
                             "--repo", str(tmp / "nd-repo")], capture_output=True, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        check(pr.returncode == 0 and (tmp / "nd-repo" / "AGENTS.md").is_file(), "the copy of the package restored: the usual mode writes the repository")
        code, _ = run(["--name", "Demo", "--workspace", str(tmp / "x-ws"), "--public-repo"])
        check(code == 2, "--public-repo without --repo: exit 2")
        code, _ = run(["--name", "Demo", "--workspace", str(tmp / "y-ws"), "--letter", "ab"])
        check(code == 2, "--letter ab: exit 2")
        code, _ = run(["--name", "Demo"])
        check(code == 2, "no --workspace: exit 2")
        code, _ = run(["--check-draft", str(tmp / "no-such-folder")])
        check(code == 2, "--check-draft over a missing folder: exit 2")
    finally:
        rmtree(tmp)
    return summary()


if __name__ == "__main__":
    sys.exit(main())
