# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""Helpers shared by the four test suites of the Prorab tools: smoke-new-project.py, test-check-internal-words.py,
test-ai-review.py, test-pult.py.

Each suite still runs on its own (`python tools/<suite>.py`): this file lies next to them and is imported from their folder.
It stays in the Prorab repository with the suites; new-project.py copies none of them into a project. Standard library only,
Python 3.8+.
"""
import os
import shutil
import stat
import subprocess
import sys

fails = []
skips = []
_count = [0]


def check(ok, what):
    _count[0] += 1
    print(("  ok    " if ok else "  FAIL  ") + what)
    if not ok:
        fails.append(what)


def skip(what):
    """A check that cannot run here: printed, and counted in the summary line."""
    print("  skip  " + what)
    skips.append(what)


def summary():
    """The suite's last line — ALL PASSED or FAILED, the counts, the skips — and its exit code."""
    tail = "%d checks, %d failed, %d skipped" % (_count[0], len(fails), len(skips))
    print("\n%s (%s)" % ("ALL PASSED" if not fails else "FAILED", tail))
    return 1 if fails else 0


def clean_env(base, prefixes=(), names=()):
    """The caller's environment without every GIT_* variable (and the given prefixes and names). All of GIT_*, not a list: the
    variables that move git to another repository or change what it reads are many (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE,
    GIT_OBJECT_DIRECTORY, GIT_COMMON_DIR, GIT_NAMESPACE, GIT_CONFIG_COUNT/KEY_n/VALUE_n, GIT_QUARANTINE_PATH, …), a hook sets
    several of them, and new ones come with new git versions; the suites set the few they need themselves."""
    up = tuple(p.upper() for p in ("GIT_",) + tuple(prefixes))
    return {k: v for k, v in base.items() if not k.upper().startswith(up) and k not in names}


def drop_git_env():
    """The same for this process: code loaded in-process and the suites' own git calls see no GIT_* of the caller."""
    for k in [k for k in os.environ if k.upper().startswith("GIT_")]:
        del os.environ[k]


def link_dir(link, target):
    """A folder link (a symlink; on Windows without that right — a junction). False when neither can be made here."""
    try:
        os.symlink(str(target), str(link), target_is_directory=True)
        return True
    except (OSError, NotImplementedError, AttributeError):
        return os.name == "nt" and subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True).returncode == 0


def link_file(link, target):
    """A file symlink; False when it cannot be made here (Windows without the right to make symlinks)."""
    try:
        os.symlink(str(target), str(link))
        return True
    except (OSError, NotImplementedError, AttributeError):
        return False


def unlink_dir(link):
    if os.path.islink(str(link)):
        os.unlink(str(link))
    elif os.path.isdir(str(link)):
        os.rmdir(str(link))                     # a junction: removes the link, not what it points to


def _writable_again(func, path, _exc):
    """rmtree's error handler for a file it could not remove: drops the read-only bit and retries func(path) — git keeps
    its objects read-only, and on Windows such a file cannot be deleted. A retry that still fails is ignored."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def rmtree(path):
    """Remove a temporary folder, the read-only files of git inside it too (shutil.rmtree(ignore_errors=True) leaves them
    behind on Windows, silently). A junction inside is removed as a link: its target is not entered."""
    if sys.version_info >= (3, 12):
        shutil.rmtree(str(path), onexc=_writable_again)
    else:
        shutil.rmtree(str(path), onerror=_writable_again)
