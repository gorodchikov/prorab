# -*- coding: utf-8 -*-
# Prorab — gitleaks pre-commit hook and the internal-words pre-push hook.
# SPDX-License-Identifier: MIT
"""Installs a local gitleaks pre-commit hook and, on request, the internal-words pre-push hook (Prorab, hygiene).

The pre-commit hook (sh) runs `gitleaks protect --staged`
on the staged diff and fails the commit on a finding. Config — .gitleaks.toml
in the repo root, if present (extend default + targeted false-positive exceptions).

Binary: PATH or a verified copy in the user cache (never tools/gitleaks of the repository — an open repository
must gain no trace). When gitleaks is missing the installer stops with a question instead of downloading silently;
`--no-gitleaks` skips the secrets hook deliberately. A confirmed download is the official GitHub release (v8.30.1),
its sha256 checked against the release checksums.txt. The hook finds the binary through this clone's git config
(prorab.gitleaks) or PATH.


An existing hook (in .git/hooks or in core.hooksPath, whichever git
uses) is not overwritten — a block is inserted idempotently between
its markers: # >>> gitleaks / # <<< gitleaks, # >>> internal-words / # <<< internal-words.

If gitleaks cannot be found when committing, the hook BLOCKS the commit (it does not skip the scan silently);
a one-off bypass (`git commit --no-verify`) is the owner's decision, never an agent's.

--internal-words LIST (an open repository): a pre-push hook that runs check-internal-words.py over everything the push
publishes. The hook's text is the same on every machine: the paths of the script, the list and the interpreter are kept in
this clone's git config (internalwords.script, internalwords.list, internalwords.python), so nothing of this machine gets
into a hooks folder that may be committed, and no path has to be quoted for sh. The script is looked for next to this file,
then in tools/ next to the list's folder, or is named with --internal-words-script. A script inside this repository's working
trees is never taken (a named one is refused, a found one passed over), and a list inside them is refused: the hook would run,
or read, whatever copy is checked out. So is the Python that runs the installer — the hook runs that interpreter — when it
lies inside them (a virtual environment in the repository); this one is checked at install only: the hook cannot ask an
interpreter whether to trust it. A list without words is refused. The hook looks at the place again on every push,
before it runs the script (the paths in git config may change later, or a link on the way may come to lead inside), and so
does the script itself: a script or a list inside a working tree is "not checked", and the push is blocked. If the
script, the list or the settings later disappear, the hook BLOCKS the push; `git push --no-verify`, editing the block, the
settings or the list to get a push through are the owner's decision, never an agent's.

Usage (from inside the repository):
    python tools\\install-hooks.py            — install/update the gitleaks hook
    python tools\\install-hooks.py --internal-words LIST [--internal-words-script FILE]
                                              — the same plus the internal-words pre-push hook
    python tools\\install-hooks.py --no-gitleaks — no gitleaks hook (with --internal-words: only pre-push)
    python tools\\install-hooks.py --remove   — remove both blocks and the settings
Exit: 0 — ok; 1 — error (the reason is printed).
"""
import argparse
import hashlib
import inspect
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

GL_VER = "8.30.1"
GL_ZIP = "gitleaks_%s_windows_x64.zip" % GL_VER
GL_URL = ("https://github.com/gitleaks/gitleaks/releases/download/"
          "v%s/%s" % (GL_VER, GL_ZIP))
GL_SUMS = ("https://github.com/gitleaks/gitleaks/releases/download/"
           "v%s/gitleaks_%s_checksums.txt" % (GL_VER, GL_VER))

BEGIN_MARK = "# >>> gitleaks"   # also matches blocks written by older versions
BEGIN = BEGIN_MARK + " (installed by install-hooks.py — remove the whole block)\n"
END = "# <<< gitleaks\n"
HOOK_BLOCK = BEGIN + """_gl_cfg=$(git config --get prorab.gitleaks 2>/dev/null) || true
GL=""
if [ -n "$_gl_cfg" ] && [ -f "$_gl_cfg" ]; then
    GL="$_gl_cfg"
elif command -v gitleaks >/dev/null 2>&1; then
    GL=gitleaks
fi
if [ -n "$GL" ]; then
    echo "pre-commit: gitleaks protect --staged..."
    _cfg=""; [ -f .gitleaks.toml ] && _cfg="--config .gitleaks.toml"
    "$GL" protect --staged $_cfg --redact -v || {
        echo "pre-commit: gitleaks FAILED — possible secret in the staged diff"
        exit 1
    }
    echo "pre-commit: gitleaks OK"
else
    echo "pre-commit: gitleaks not found (this clone's prorab.gitleaks setting or PATH) — the commit is blocked, because an unchecked commit could carry a secret."
    echo "pre-commit: install gitleaks or set it up (@INSTALLER@). Skipping the check (git commit --no-verify) is the owner's decision only; an agent reports NEEDS DECISION."
    exit 1
fi
""" + END


HOOK_HEADER = "#!/bin/sh\n# git pre-commit hook — gitleaks staged scan.\n\n"

IW_BEGIN_MARK = "# >>> internal-words"
IW_BEGIN = IW_BEGIN_MARK + " (installed by install-hooks.py — remove the whole block)\n"
IW_END = "# <<< internal-words\n"
IW_KEYS = ("script", "list", "python")      # git config internalwords.<key> of the clone
IW_SCRIPT = "check-internal-words.py"
IW_HEADER = "#!/bin/sh\n# git pre-push hook.\n\n"


def _inside(path: str, folder: str) -> bool:
    """path lies inside folder — as it is written, or after its links are resolved: a link inside the folder that points
    outside is still a path the folder controls, and a link outside it that leads inside is the folder's file — the rule
    is one, by the real file (the trust decision — docs/06-safety.md). On Windows the letter case does not matter
    (os.path.normcase). The same text in ai-review.py, check-internal-words.py and install-hooks.py, and in the pre-push
    hook that install-hooks.py writes: a test compares them."""
    f = os.path.normcase(os.path.realpath(folder))
    for p in (os.path.abspath(path), os.path.realpath(path)):
        for base in (f, os.path.normcase(os.path.abspath(folder))):
            try:
                if os.path.commonpath([os.path.normcase(p), base]) == base:
                    return True
            except ValueError:              # another drive
                pass
    return False


def _work_trees(root: str, listed: str) -> list:
    """The working trees of a repository: root (the tree git runs in; empty for none) and every record of `git worktree
    list --porcelain` (listed) that is not the bare repository itself — the main tree and the linked ones."""
    trees = [root] if root else []
    for rec in listed.replace("\r\n", "\n").split("\n\n"):       # one record per tree; a bare repository's own record is no working tree
        lines = [x.strip() for x in rec.strip().split("\n")]
        if lines[0].startswith("worktree ") and "bare" not in lines[1:]:
            trees.append(lines[0][len("worktree "):].strip())
    return trees


# The place of the script and the list, checked again on every push, before the script runs: a copy inside a working tree
# could have been replaced by a commit or a checkout — a stub that prints the passed line would do, so the script's own
# check cannot be the only one. A small Python program in the hook (git's sh cannot resolve links or compare Windows paths),
# built from the two functions above: the same text, which a test compares with the copies in the other scripts.
# inspect.getsource reads the .py source — it works only when this file runs as a source file (not frozen, not from a zip).
# Every interpreter call of the hook has -I: git runs the hook at the top of the working tree, and without it `python -`
# would put that folder first on sys.path — a subprocess.py there, put by a commit, would replace the standard module and run.
_IW_WHERE = ("import os\nimport subprocess\nimport sys\n\n\n" + inspect.getsource(_inside) + "\n\n" + inspect.getsource(_work_trees)
             + r'''

if getattr(sys.stdout, "reconfigure", None):          # a path the console's code page cannot show must not end in a traceback
    sys.stdout.reconfigure(errors="backslashreplace")


def _git_out(*args):
    try:
        r = subprocess.run(["git"] + list(args), capture_output=True)
    except OSError:
        return None
    return r.stdout.decode("utf-8", "replace").strip() if r.returncode == 0 else None


top = _git_out("rev-parse", "--show-toplevel")
listed = _git_out("worktree", "list", "--porcelain")
if top is None and listed is None:
    print("git did not answer a single call (rev-parse --show-toplevel and worktree list both failed) — the place of the "
          "script and of the word list was not checked")
    sys.exit(1)
if listed is None:
    print("git worktree list did not answer — the repository's linked trees are not known: the place of the script and "
          "of the word list was not checked")
    sys.exit(1)
trees = _work_trees(top or "", listed)
for what, path, home in (("the script", sys.argv[1], "<workspace>/tools/"), ("the word list", sys.argv[2], "<workspace>/agents/")):
    tree = next((t for t in trees if _inside(path, t)), None)
    if tree:
        print("%s %s lies inside a working tree of this repository (%s): a commit or a checkout there could replace it. Move "
              "it out of the repository, to %s, and set the hook up again (python <path to install-hooks.py> --internal-words "
              "<list>)" % (what, path, tree, home))
        sys.exit(1)
''')
# The text is constant: no path of this machine in it. git's lines on stdin are read once and handed back to the rest of the
# hook (exec <<…), so a neighbour that reads them — git-lfs, say — still gets them. The push goes on only when the script
# both exits with 0 and prints its "passed" line: an empty or cut-short copy of the script does neither.
IW_BLOCK = IW_BEGIN + """_iw_in=$(cat)
_iw_script=$(git config --get internalwords.script 2>/dev/null) || true
_iw_list=$(git config --get internalwords.list 2>/dev/null) || true
_iw_py=$(git config --get internalwords.python 2>/dev/null) || true
if [ -z "$_iw_script" ] || [ ! -f "$_iw_script" ] || [ -z "$_iw_list" ] || [ ! -f "$_iw_list" ]; then
    echo "pre-push: the internal-words check is not set up in this clone (git config internalwords.script / internalwords.list: the script or the word list is missing) — the push is blocked, because an unchecked push could publish internal words." >&2
    echo "pre-push: set it up again (python <path to install-hooks.py> --internal-words <list>). Skipping the check (git push --no-verify) is the owner's decision only; an agent reports NEEDS DECISION." >&2
    exit 1
fi
if [ -z "$_iw_py" ] || [ ! -f "$_iw_py" ]; then
    _iw_py=""
    for _iw_c in python3 python py; do
        if "$_iw_c" -I -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >/dev/null 2>&1; then _iw_py=$_iw_c; break; fi
    done
fi
if [ -z "$_iw_py" ]; then
    echo "pre-push: no Python interpreter found for the internal-words check — the push is blocked. Skipping the check (git push --no-verify) is the owner's decision only; an agent reports NEEDS DECISION." >&2
    exit 1
fi
if ! _iw_where=$("$_iw_py" -I - "$_iw_script" "$_iw_list" 2>&1 <<'_IW_WHERE_EOF'
""" + _IW_WHERE + """_IW_WHERE_EOF
); then
    printf 'pre-push: NOT CHECKED — %s\\n' "$_iw_where" >&2
    echo "pre-push: the push is blocked. Skipping the check (git push --no-verify) is the owner's decision only; an agent reports NEEDS DECISION." >&2
    exit 1
fi
_iw_out=$(printf '%s\\n' "$_iw_in" | "$_iw_py" -I "$_iw_script" --words "$_iw_list" --pre-push "$1" "$2") || _iw_out=""
case "$_iw_out" in
    "internal-words: pre-push check passed"*) ;;
    *)
        echo "pre-push: the internal-words check did not pass (see above) — the push is blocked. Skipping the check (git push --no-verify) is the owner's decision only; an agent reports NEEDS DECISION." >&2
        exit 1 ;;
esac
if [ -n "$_iw_in" ]; then
exec <<_IW_STDIN_EOF
$_iw_in
_IW_STDIN_EOF
else
    exec </dev/null
fi
""" + IW_END


def _git(cwd: str, *args: str, env=None):
    """Run git and return (code, stdout, stderr); output is read as UTF-8 whatever the console code page is.
    OSError (git not found, a folder that cannot be entered) is not caught here: the callers decide."""
    r = subprocess.run(["git"] + list(args), capture_output=True, cwd=cwd, env=env)
    return (r.returncode, r.stdout.decode("utf-8", "replace").strip(),
            r.stderr.decode("utf-8", "replace").strip())


def repo_root() -> str:
    """Root of the repository the script is called from (the current folder), not the folder the script lives in."""
    code, out, err = _git(os.getcwd(), "rev-parse", "--show-toplevel")
    if code:
        raise RuntimeError("git rev-parse: %s" % err)
    return os.path.abspath(out)


def hooks_dir(root: str) -> str:
    """Where git looks for hooks: honours core.hooksPath and a linked worktree (hooks live in the common dir)."""
    code, out, _ = _git(root, "rev-parse", "--git-path", "hooks")
    if code or not out:
        return os.path.join(root, ".git", "hooks")
    return os.path.normpath(out if os.path.isabs(out) else os.path.join(root, out))


def main_tree(root: str) -> str:
    """Top folder of the main working tree: a linked worktree shares the gitleaks binary with it."""
    code, out, _ = _git(root, "rev-parse", "--git-common-dir")
    if code or not out:
        return root
    gd = os.path.normpath(out if os.path.isabs(out) else os.path.join(root, out))
    return os.path.dirname(gd) if os.path.basename(gd) == ".git" else root


def _fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "prorab-tools"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()


def gitleaks_cache_dir() -> str:
    """The user cache a confirmed download goes to — never tools/gitleaks of a repository, so connecting Prorab to an
    existing open repository leaves no binary in its working tree."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        if not os.path.isabs(base):
            base = os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.realpath(os.path.join(base, "Prorab", "gitleaks", GL_VER))
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    if not os.path.isabs(base):          # relative XDG_CACHE_HOME is invalid by the specification: ignore it
        base = os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.realpath(os.path.join(base, "prorab", "gitleaks", GL_VER))


def ensure_gitleaks(root: str) -> str:
    """Path to the gitleaks binary. Missing means a question first — never a silent download; the verified copy lives
    in the user cache, not in the repository, and the hook is given the path through this clone's git config."""
    trees = _trees(root)
    on_path = shutil.which("gitleaks")
    if on_path:
        if any(_inside(on_path, t) for t in trees):
            raise RuntimeError("gitleaks found at %s is inside the repository: the hook must never run a repository-controlled binary — remove it from PATH or rename it" % os.path.abspath(on_path))
        return on_path
    cache = gitleaks_cache_dir()
    if any(_inside(cache, t) for t in trees):
        raise RuntimeError("the gitleaks cache folder %s is inside the repository: fix LOCALAPPDATA/XDG_CACHE_HOME — the verified binary must live outside every working tree" % cache)
    exe = os.path.join(cache, "gitleaks.exe" if sys.platform == "win32" else "gitleaks")
    if os.path.isfile(exe):
        return exe
    if sys.platform != "win32":     # the downloadable build is a Windows .exe: it would break every commit elsewhere
        raise RuntimeError("gitleaks is not on PATH. Install it with your package manager (for example `brew install gitleaks`) or take a release from https://github.com/gitleaks/gitleaks/releases, then run this script again — or run it with --no-gitleaks")
    dst_dir = gitleaks_cache_dir()
    try:
        answer = input("gitleaks was not found. Download the verified Windows release %s into the user cache %s? [y/N] " % (GL_VER, dst_dir))
    except EOFError:
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        raise RuntimeError("gitleaks is missing and the download was not confirmed — answer yes at the question, install gitleaks yourself, or run with --no-gitleaks")
    sums = _fetch(GL_SUMS).decode("utf-8", "replace")
    want = next((ln.split()[0] for ln in sums.splitlines()
                 if ln.split()[-1] == GL_ZIP), None)
    if not want:
        raise RuntimeError("checksums.txt has no line for %s" % GL_ZIP)
    blob = _fetch(GL_URL)
    got = hashlib.sha256(blob).hexdigest()
    if got != want:
        raise RuntimeError("sha256 mismatch: %s != %s" % (got, want))
    os.makedirs(dst_dir, exist_ok=True)
    tmp = os.path.join(dst_dir, GL_ZIP)
    try:
        with open(tmp, "wb") as f:
            f.write(blob)
        with zipfile.ZipFile(tmp) as z:
            payload = z.read("gitleaks.exe")       # CRC-checked before the final name exists: no half-written cached binary
        tmp_exe = os.path.join(dst_dir, "gitleaks.exe.tmp")
        with open(tmp_exe, "wb") as f:
            f.write(payload)
        os.replace(tmp_exe, os.path.join(dst_dir, "gitleaks.exe"))
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return os.path.join(dst_dir, "gitleaks.exe")


def _sh_quote_path(p: str) -> str:
    """The installer's real path for the hook's message (in an open repository the script is not under tools/ of the repository)."""
    p = p.replace("\\", "/")
    for ch in ('"', "$", "`"):
        p = p.replace(ch, "\\" + ch)
    return p


def _hooks_path(root: str) -> str:
    """The value of core.hooksPath ('' when it is not set)."""
    code, out, _ = _git(root, "config", "--get", "core.hooksPath")
    return out if code == 0 else ""


def _in_work_tree(path: str) -> bool:
    """path (or, if it does not exist yet, its nearest existing parent) lies inside some git working tree.
    If git refuses for any reason other than "not a git repository" (say, "dubious ownership"), or does not run at all,
    the answer is "maybe": the placeholder is the safe default."""
    p = os.path.abspath(path)
    while not os.path.isdir(p):
        parent = os.path.dirname(p)
        if parent == p:
            return False
        p = parent
    try:
        code, out, err = _git(p, "rev-parse", "--is-inside-work-tree",
                              env=dict(os.environ, LC_ALL="C", LANGUAGE="C"))     # git's messages in English, whatever the locale
    except OSError:                         # git did not run at all (not found, folder not enterable): "maybe", the safe default
        return True
    if code == 0:
        return out == "true"
    return "not a git repository" not in err.lower()


def _hooks_in_repo(root: str) -> bool:
    """core.hooksPath points into a working tree (this repository, or another one — a dotfiles repository, say): the hook file may be
    committed and shared, so no path of this machine goes into it. A hooks folder outside every working tree is this machine's own.
    (A folder inside this repository's own .git gets the placeholder too: harmless, only a less useful hint.)"""
    if not _hooks_path(root):
        return False
    hooks = hooks_dir(root)
    try:
        if os.path.commonpath([os.path.normcase(hooks), os.path.normcase(root)]) == os.path.normcase(root):
            return True
    except ValueError:                      # another drive
        pass
    return _in_work_tree(hooks)


def _installer_hint(root: str) -> str:
    """The command for the hook's message: with the real path of this script, or — if the hook may be committed — a placeholder."""
    if _hooks_in_repo(root):
        return "python <path to install-hooks.py>"
    return 'python \\"%s\\"' % _sh_quote_path(os.path.abspath(__file__))


def _put_block(root: str, name: str, block: str, begin_mark: str, end: str, header: str):
    """Write/extend the hook `name` with the block. Returns (status, hook path)."""
    hookdir = hooks_dir(root)
    os.makedirs(hookdir, exist_ok=True)
    hook = os.path.join(hookdir, name)
    old = ""
    try:
        with open(hook, encoding="utf-8") as fh:
            old = fh.read()
    except OSError:
        pass
    except UnicodeDecodeError:
        raise RuntimeError("the existing %s hook %s is not UTF-8 — edit or remove it by hand" % (name, hook))
    # remove the old block (including a dead one after `exit 0`) and insert it again
    i, j = old.find(begin_mark), old.find(end)
    if i >= 0 and j >= 0:
        # cut the block out exactly (from its own line start to the end of END): nothing else moves
        i = old.rfind("\n", 0, i) + 1
        old = old[:i] + old[j + len(end):]
    if not old.strip():
        new = header + block
    else:
        lines = old.splitlines(keepends=True)
        # insert the block BEFORE the first executable line — early `exit`s
        # of neighbouring gates must not skip the check
        pos = next((k for k, ln in enumerate(lines)
                    if ln.strip() and not ln.startswith("#")
                    and not ln.startswith("!")), len(lines))
        head = "".join(lines[:pos])
        if head and not head.endswith("\n"):
            head += "\n"
        new = head + block + "".join(lines[pos:])
    with open(hook, "w", encoding="utf-8", newline="\n") as f:
        f.write(new)
    try:
        os.chmod(hook, 0o755)
    except OSError:
        pass
    return ("installed" if old else "created"), hook


def _cut_block(root: str, name: str, begin_mark: str, end: str, header: str, what: str) -> str:
    hook = os.path.join(hooks_dir(root), name)
    try:
        with open(hook, encoding="utf-8") as fh:
            old = fh.read()
    except UnicodeDecodeError:
        raise RuntimeError("the existing %s hook %s is not UTF-8 — edit or remove it by hand" % (name, hook))
    except OSError:
        return "no hook"
    i, j = old.find(begin_mark), old.find(end)
    if i < 0 or j < 0:
        return "no %s block" % what
    i = old.rfind("\n", 0, i) + 1
    new = old[:i] + old[j + len(end):]
    if new.strip() and new.strip() != header.strip():
        with open(hook, "w", encoding="utf-8", newline="\n") as f:    # the user's own lines (even comments) stay
            f.write(new)
    else:                       # the file consisted only of what this script wrote
        os.unlink(hook)
    return "block removed"


def install(root: str, gl: str = ""):
    """Write/extend the pre-commit hook. Returns (status, hook path). The binary's path goes into this clone's git
    config, not into the hook text: a hooks folder may be committed and shared, and the repository gains no machine path."""
    if gl:
        val = gl.replace("\\", "/") if os.sep == "\\" else gl
        code, _, err = _git(root, "config", "--local", "--replace-all", "prorab.gitleaks", val)
        if code:
            raise RuntimeError("git config prorab.gitleaks: %s" % err)
    # the installer's real path goes into the hook's message — unless the hooks folder is inside the repository (it may be committed)
    return _put_block(root, "pre-commit", HOOK_BLOCK.replace("@INSTALLER@", _installer_hint(root)), BEGIN_MARK, END, HOOK_HEADER)


def remove(root: str) -> str:
    _git(root, "config", "--local", "--unset-all", "prorab.gitleaks")
    return _cut_block(root, "pre-commit", BEGIN_MARK, END, HOOK_HEADER, "gitleaks")


def _trees(root: str) -> list:
    """Every working tree of this repository: this one, the main one and the linked ones (they share hooks and config)."""
    code, out, _ = _git(root, "worktree", "list", "--porcelain")
    if code:                                # a git without `worktree list`: this tree and the main one
        return [root, main_tree(root)]
    return _work_trees(root, out)


def find_words_script(root: str, list_path: str, script=None) -> str:
    """check-internal-words.py: the named file, or the one next to this script, or tools/ next to the list's folder.
    Never one inside a working tree of this repository: the hook runs the file by its path, so a copy the repository controls
    could be replaced by a commit or a checkout — a stub that prints "passed" would do. A named script inside is refused; in
    the default lookup such a copy is passed over, and the refusal comes when no copy outside is found."""
    trees = _trees(root)
    cands = [script] if script else [
        os.path.join(os.path.dirname(os.path.abspath(__file__)), IW_SCRIPT),
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(list_path))), "tools", IW_SCRIPT)]
    inside = [c for c in cands if os.path.isfile(c) and any(_inside(c, t) for t in trees)]
    for c in cands:
        if os.path.isfile(c) and c not in inside:
            return os.path.abspath(c)
    if inside:
        raise RuntimeError("%s is inside the repository: the script must live outside it (<workspace>/tools/) — or name "
                           "it: --internal-words-script <a path outside the repository>" % os.path.abspath(inside[0]))
    raise RuntimeError("%s not found (looked for %s) — name it with --internal-words-script FILE" % (IW_SCRIPT, "; ".join(cands)))


def install_words(root: str, list_path: str, script=None):
    """The internal-words pre-push hook: the settings into the clone's git config, the constant block into the hook.
    Returns (status, hook path, what the script said about the list)."""
    lst = os.path.abspath(list_path)
    if not os.path.isfile(lst):
        raise RuntimeError("the word list %s is not a file" % lst)
    trees = _trees(root)
    if any(_inside(lst, t) for t in trees):     # the same reason as for the script, and one more: there the list itself is a leak
        raise RuntimeError("the word list %s is inside the repository: it must live outside it (<workspace>/agents/) — in the "
                           "repository the list itself is a leak, and a commit or a checkout could replace it" % lst)
    sc = find_words_script(root, lst, script)
    py = sys.executable or ""
    if py and any(_inside(py, t) for t in trees):      # checked here only: the hook cannot ask an interpreter whether to trust it
        raise RuntimeError("the Python running this installer, %s, is inside the repository (a virtual environment there, say): the "
                           "hook would run it on every push, and a commit or a checkout could replace it or what it loads — run "
                           "install-hooks.py with a Python outside every working tree of the repository" % py)
    try:        # the script itself reads the list: one reader of the list's format; a list without words is refused
        r = subprocess.run([py or "python", sc, "--words", lst, "--list-check"], capture_output=True,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"))
    except OSError as e:
        raise RuntimeError("cannot run %s: %s" % (IW_SCRIPT, e))
    said = (r.stdout + r.stderr).decode("utf-8", "replace").strip()
    if r.returncode:
        raise RuntimeError("the word list was refused — %s" % said)
    for key, val in zip(IW_KEYS, (sc, lst, py)):
        if os.sep == "\\":
            val = val.replace("\\", "/")        # sh in Git for Windows takes C:/… as it is
        code, _, err = _git(root, "config", "--local", "internalwords." + key, val) if val else (0, "", "")
        if code:
            raise RuntimeError("git config internalwords.%s: %s" % (key, err))
    st, hook = _put_block(root, "pre-push", IW_BLOCK, IW_BEGIN_MARK, IW_END, IW_HEADER)
    return st, hook, said


def remove_words(root: str) -> str:
    for key in IW_KEYS:         # the settings first: they go even if the hook file cannot be read
        _git(root, "config", "--local", "--unset-all", "internalwords." + key)
    return _cut_block(root, "pre-push", IW_BEGIN_MARK, IW_END, IW_HEADER, "internal-words")


class _Parser(argparse.ArgumentParser):
    def error(self, message):            # exit 1, as every other failure of this script
        print("install-hooks: %s" % message)
        raise SystemExit(1)


def main(argv: list) -> int:
    if getattr(sys.stdout, "reconfigure", None):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = _Parser(prog="install-hooks", allow_abbrev=False,
                 description="Install the gitleaks pre-commit hook and, with --internal-words, the internal-words pre-push hook.")
    ap.add_argument("--remove", action="store_true", help="remove both blocks and the internal-words settings")
    ap.add_argument("--internal-words", dest="words", metavar="LIST",
                    help="also install the pre-push hook that checks every push against this list of internal words")
    ap.add_argument("--internal-words-script", dest="words_script", metavar="FILE",
                    help="check-internal-words.py, if it is neither next to this script nor in tools/ next to the list's folder")
    ap.add_argument("--no-gitleaks", action="store_true",
                    help="do not install or update the gitleaks pre-commit hook in this run (an existing hook is left unchanged; --remove removes it)")
    args = ap.parse_args(argv)      # an unknown or misspelled option is an error: never a quiet gitleaks-only install
    if args.remove and (args.words or args.words_script or args.no_gitleaks):
        ap.error("--remove takes no other option")
    if args.words_script and not args.words:
        ap.error("--internal-words-script needs --internal-words LIST")
    try:
        root = repo_root()
    except (RuntimeError, OSError) as e:
        print("install-hooks: %s" % e)
        return 1
    if args.remove:
        try:
            print("install-hooks: %s" % remove(root))
            print("install-hooks: pre-push — %s" % remove_words(root))
        except (OSError, RuntimeError) as e:
            print("install-hooks: %s" % e)
            return 1
        return 0
    if args.words:      # first: it needs no download, and a refused list must not leave a half-done setup behind
        try:
            st, hook, said = install_words(root, args.words, args.words_script)
        except (OSError, RuntimeError) as e:
            print("install-hooks: %s" % e)
            return 1
        print(said)
        print("install-hooks: pre-push %s — %s" % (st, hook))
        print("install-hooks: the pre-push hook checks every push of THIS clone against the list; its paths are in this clone's "
              "git config (internalwords.*)")
    if args.no_gitleaks:
        print("install-hooks: --no-gitleaks — the gitleaks pre-commit hook is not installed")
    else:
        try:
            gl = ensure_gitleaks(root)
            st, hook = install(root, gl)
        except (RuntimeError, OSError, zipfile.BadZipFile,
                urllib.error.URLError) as e:
            print("install-hooks: %s" % e)
            return 1
        hp = _hooks_path(root)
        if hp:
            print("install-hooks: core.hooksPath is set (%s) — the hook goes there; the folder may be shared with other tools or the team" % hp)
        print("install-hooks: %s — %s" % (st, gl))
        print("install-hooks: hook file — %s" % hook)
        print("install-hooks: a hook protects THIS clone only — run the script in every clone (executor's too)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
