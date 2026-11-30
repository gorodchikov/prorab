#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""hub-hook — a sample pre-receive hook for the central copy (hub) of a repository, and its installer (Prorab).

The rules say that main changes only by a merge on the owner's word, but nothing technical keeps an agent from pushing into
main of the central copy. This hook makes an accidental push into main fail; the rule stays the protection. It refuses:
  - deleting main;
  - moving main anywhere but forward (a force push that drops commits of main), whatever the push says;
  - any update of main without the push option merge-tree=<the full sha of the pushed commit's tree> — at a merge, the tree
    of the branch head the merge text names, `git rev-parse <head>^{tree}`: `git push -o merge-tree=<sha> <central copy> main`
    — passes only when the commit pushed as main has exactly that tree (a branch rebased onto main keeps it in a --no-ff merge and in a
    squash; the merge check compares the trees anyway).
Other branches and tags pass unchecked — the hook looks at main only. A sample: put it on the central copy only by the owner's decision.
It guards against an accidental push, not against someone set on getting around it: on a central copy reached
by a path the pushing machine runs the hook with its own git and can skip it (`--receive-pack`, a core.hooksPath of its own,
writing the ref directly), and anyone can compute a tree's sha. Enforcement that a pusher cannot skip needs a central copy
served by its own git (ssh or http).

    python tools/hub-hook.py --install PATH-TO-THE-CENTRAL-COPY.git    # writes hooks/pre-receive, sets receive.advertisePushOptions
    python tools/hub-hook.py --print                                    # prints the hook's text

Push options reach the hook only when the central copy advertises them: `git config receive.advertisePushOptions true` in it
(--install sets it). Without that `git push -o …` fails on the client, and main stays shut.
The hook is sh, so it runs wherever git runs: Git for Windows brings its own sh, Linux has one. A central copy reached by a
path — a local folder or an SMB share — runs the hook on the machine that pushes, with that machine's git: the file must keep
LF line endings (--install writes it so; text copied from a checkout with CRLF breaks sh), and on Linux it must be executable
(--install sets the bit; on an SMB mount the mount options decide). An existing pre-receive hook that this script did not
write is never overwritten: --install refuses and names it; so it does when core.hooksPath is set (git would run hooks from
there, not from the central copy's hooks/). Standard library only, Python 3.8+.
Exit: 0 — done; 1 — refused or failed (the reason is printed); 2 — a command-line error.
"""
import argparse
import os
import subprocess
import sys

MARK = "# pre-receive of the central copy (hub), written by hub-hook.py (Prorab)"
HOOK = "#!/bin/sh\n" + MARK + r"""; --install replaces this file with a newer version.
# main moves only forward, and only with the push option merge-tree=<the full sha of the merged branch head's tree>;
# it is never deleted. Push options reach this hook only with `receive.advertisePushOptions true` in this repository.
main=refs/heads/main
want=""
i=0
while [ "$i" -lt "${GIT_PUSH_OPTION_COUNT:-0}" ]; do
    eval "opt=\${GIT_PUSH_OPTION_$i}"
    case "$opt" in
        merge-tree=*) want=${opt#merge-tree=} ;;
    esac
    i=$((i + 1))
done
status=0
while read -r old new ref; do
    lref=$(printf '%s' "$ref" | tr '[:upper:]' '[:lower:]')
    [ "$lref" = "$main" ] || continue       # any letter case: on Windows or a share refs/heads/MAIN is the same file
    case "$new" in
        *[!0]*) ;;
        *) echo "hub: deleting $main is refused" >&2; status=1; continue ;;
    esac
    case "$old" in
        *[!0]*)
            if ! git merge-base --is-ancestor "$old" "$new"; then
                echo "hub: $main moves only forward: $new does not contain the current $main $old — refused" >&2
                status=1
                continue
            fi ;;
    esac
    tree=$(git rev-parse --verify --quiet "$new^{tree}")
    if [ -z "$want" ]; then
        echo "hub: $main is updated only with the push option merge-tree=<the full sha of the pushed commit's tree> (at a merge: the tree of the branch head the merge text names) — refused" >&2
        status=1
    elif [ "$want" != "$tree" ]; then
        echo "hub: the push option names the tree $want, the commit pushed as $main has the tree $tree — refused" >&2
        status=1
    fi
done
exit $status
"""


def _local_env_vars() -> set:
    """The variables that tie git to a repository (GIT_DIR, GIT_WORK_TREE, …), as git itself lists them; the configuration
    ones (GIT_CONFIG_GLOBAL, …) stay — a core.hooksPath set there must still be seen."""
    try:
        r = subprocess.run(["git", "rev-parse", "--local-env-vars"], capture_output=True)
        names = set(r.stdout.decode("ascii", "replace").split()) if r.returncode == 0 else set()
    except OSError:
        names = set()
    return names or {"GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX"}


def _git(repo: str, *args: str):
    drop = _local_env_vars()
    env = {k: v for k, v in os.environ.items() if k.upper() not in drop}     # a caller's GIT_DIR must not win over repo
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, env=env)
    return r.returncode, r.stdout.decode("utf-8", "replace").strip(), r.stderr.decode("utf-8", "replace").strip()


def install(hub: str) -> str:
    """Write hooks/pre-receive into the bare repository `hub` and let it take push options. Returns the hook's path."""
    code, out, err = _git(hub, "rev-parse", "--is-bare-repository")
    if code or out != "true":
        raise RuntimeError("%s is not a bare repository (the central copy): %s" % (hub, err or out))
    code, out, _ = _git(hub, "config", "--get", "core.hooksPath")
    if code == 0 and out:       # git would run hooks from there, not from hooks/ of the central copy
        raise RuntimeError("core.hooksPath is set (%s), so git on this machine would not run %s/hooks/pre-receive — unset it for "
                           "the central copy (or put the hook there yourself) and run again" % (out, hub))
    code, out, err = _git(hub, "rev-parse", "--absolute-git-dir")
    if code:
        raise RuntimeError("git rev-parse --absolute-git-dir: %s" % err)
    hooks = os.path.join(out, "hooks")
    hook = os.path.join(hooks, "pre-receive")
    if os.path.islink(hook):
        raise RuntimeError("%s is a link (to %s): writing the hook would land in its target — remove the link or put the "
                           "hook into that file by hand and run again" % (hook, os.readlink(hook)))
    try:
        with open(hook, encoding="utf-8", errors="replace") as fh:
            old = fh.read()
    except OSError:
        old = None
    if old is not None and MARK not in old:
        raise RuntimeError("%s is there and was not written by this script — merge the two by hand" % hook)
    os.makedirs(hooks, exist_ok=True)
    with open(hook, "w", encoding="utf-8", newline="\n") as fh:     # LF: sh reads a CR as part of the command
        fh.write(HOOK)
    try:
        os.chmod(hook, 0o755)
    except OSError:
        pass
    if os.name != "nt" and not os.access(hook, os.X_OK):       # git skips a hook it cannot execute, silently
        raise RuntimeError("%s is written but is not executable (the mount options of a share?): git would skip it — make it "
                           "executable and run again" % hook)
    code, _, err = _git(hub, "config", "receive.advertisePushOptions", "true")
    if code:
        raise RuntimeError("git config receive.advertisePushOptions: %s" % err)
    return hook


def main(argv) -> int:
    if getattr(sys.stdout, "reconfigure", None):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="hub-hook", allow_abbrev=False,
                                 description="The sample pre-receive hook of the central copy (Prorab): main only forward, "
                                             "only with -o merge-tree=<tree>, never deleted.")
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--install", metavar="HUB", help="the central copy (a bare repository) to put the hook into")
    mode.add_argument("--print", dest="show", action="store_true", help="print the hook's text")
    a = ap.parse_args(argv)
    if a.show:
        out = getattr(sys.stdout, "buffer", None)
        if out is None:
            sys.stdout.write(HOOK)
        else:                   # LF on every system: a CR at a line's end breaks sh (dash stops with a syntax error)
            out.write(HOOK.encode("utf-8"))
            out.flush()
        return 0
    try:
        hook = install(os.path.abspath(a.install))
    except (RuntimeError, OSError) as e:
        print("hub-hook: %s" % e, file=sys.stderr)
        return 1
    print("hub-hook: written — %s; receive.advertisePushOptions = true" % hook)
    print("hub-hook: main now takes only a forward push with -o merge-tree=<the full sha of the merged branch head's tree>")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
