#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""Tests of check-internal-words.py and of the pre-push block of install-hooks.py (Prorab).

    python tools/test-check-internal-words.py

Temporary repositories, invented words, no network; git runs with an empty global configuration. The hook cases need `sh`
(skipped with a note when it is not found). Stays in the Prorab repository, not copied into projects. Standard library only.
Exit: 0 — all checks passed; 1 — a check failed.
"""
import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.dont_write_bytecode = True          # no __pycache__ next to the package's tools
from testkit import check, clean_env as _clean_env, drop_git_env, link_dir, rmtree, skip, summary, unlink_dir  # noqa: E402

SCRIPT = HERE / "check-internal-words.py"
ZERO = "0" * 40
WORD = "zorblax"                     # invented words: no project's real list is used here
PHRASE = "Quux Vendetta"
CYR = "Ёжикофон"
PATHW = "x:\\vault\\quibble"


def refused(fn, needle, what):
    """fn() must raise RuntimeError with `needle` in its text."""
    try:
        fn()
        check(False, what)
    except RuntimeError as e:
        check(needle in str(e), what)


def clean_env(base):
    """The caller's environment without any GIT_* variable (started from a hook, or with GIT_DIR set, the tests must work in
    their own temporary repositories and never in the caller's) and without the owner's switch."""
    return _clean_env(base, names=("INTERNAL_WORDS_ALLOW_UNCHECKED",))


ENV = dict(clean_env(os.environ), PYTHONIOENCODING="utf-8", GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
           GIT_AUTHOR_NAME="Dev", GIT_AUTHOR_EMAIL="dev@example.com", GIT_COMMITTER_NAME="Dev",
           GIT_COMMITTER_EMAIL="dev@example.com", GIT_TERMINAL_PROMPT="0")


def git(repo, *args, env=None, data=None, ok=True):
    r = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false",
                        "-c", "core.protectNTFS=false"] + list(args),      # a test file name with a quote and a tab, index only
                       cwd=str(repo), env=env or ENV, input=data, capture_output=True)
    if ok and r.returncode:
        raise RuntimeError("git %s: %s" % (" ".join(args), r.stderr.decode("utf-8", "replace")))
    return r.stdout.decode("utf-8", "replace").strip()


def write(repo, rel, content):
    p = Path(repo) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        p.write_bytes(content)
    else:
        with open(str(p), "w", encoding="utf-8", newline="") as fh:
            fh.write(content)


def commit(repo, msg, files=None, env=None):
    for rel, content in (files or {}).items():
        write(repo, rel, content)
        git(repo, "add", "--", rel)
    git(repo, "commit", "-q", "--allow-empty", "-m", msg, env=env)
    return git(repo, "rev-parse", "HEAD")


def new_repo(tmp, name):
    r = tmp / name
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    return r


def run(repo, args, stdin="", env=None, script=None):
    r = subprocess.run([sys.executable, str(script or SCRIPT)] + args, cwd=str(repo), env=env or ENV,
                       input=stdin.encode("utf-8"), capture_output=True)
    return r.returncode, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def words_file(tmp, name, text, raw=None):
    p = tmp / name
    if raw is not None:
        p.write_bytes(raw)
    else:
        p.write_bytes(text.encode("utf-8"))
    return str(p)


def field_cases(tmp, lst):
    """A hit in every field on its own; the base commit is clean and already on the 'remote'."""
    r = new_repo(tmp, "fields")
    base = commit(r, "base", {"a.txt": "one\ntwo\n"})

    def push_line(ref="refs/heads/topic", sha=None, rref=None, rsha=base):
        return "%s %s %s %s\n" % (ref, sha or git(r, "rev-parse", "HEAD"), rref or ref, rsha)

    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 0 and "clean" in out, "an empty range is clean (exit 0)")
    git(r, "checkout", "-q", "-b", "topic")
    c1 = commit(r, "add a line", {"a.txt": "one\ntwo\nthe %s device\n" % WORD.upper()})
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], push_line())
    check(code == 1 and "a.txt:3" in out and '"%s"' % WORD in out and c1[:7] in out,
          "an added line: exit 1, the commit, file:line and the word are printed (case ignored)")
    check("the %s device" % WORD.upper() not in out, "the text of the line itself is not printed")
    c2 = commit(r, "remove the line", {"a.txt": "one\ntwo\n"})
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], push_line())
    check(code == 1 and c1[:7] in out, "a word added and removed by the next commit is still found (in the commit that added it)")
    code, out = run(r, ["--words", lst, "--range", c1 + ".." + c2])
    check(code == 0, "--range over the removing commit alone is clean")

    def fresh(branch):
        git(r, "checkout", "-q", "-B", branch, base)

    fresh("t-name")
    commit(r, "new file", {"docs/%s-notes.md" % WORD: "plain\n"})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "file name docs/%s-notes.md" % WORD in out, "the name of an added file")
    fresh("t-rename")
    git(r, "mv", "a.txt", "%s.txt" % WORD)
    commit(r, "rename")
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "file name %s.txt" % WORD in out, "the new name of a renamed file (a rename counts as an added file)")
    fresh("t-msg")
    commit(r, "subject\n\nbody about %s here" % PHRASE.lower())
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "message line 3" in out and '"%s"' % PHRASE in out, "a commit message (a phrase with a space, line number)")
    fresh("t-author")
    commit(r, "by someone", env=dict(ENV, GIT_AUTHOR_NAME="Ann %s" % WORD.title()))
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and ", author:" in out, "the author's name")
    fresh("t-mail")
    commit(r, "by a robot", env=dict(ENV, GIT_COMMITTER_EMAIL="bot@%s.example" % WORD))
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and ", committer:" in out and ", author:" not in out, "the committer's e-mail")
    fresh("t-clean")
    head = commit(r, "clean work", {"b.txt": "nothing special\n"})
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], push_line("refs/heads/t-clean"))
    check(code == 0, "a clean branch passes (exit 0)")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], push_line("refs/heads/feat-%s" % WORD, head))
    check(code == 1 and "ref name refs/heads/feat-%s" % WORD in out, "the branch name")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"],
                    push_line("refs/heads/t-clean", head, "refs/heads/for-%s" % WORD))
    check(code == 1 and "(on the remote)" in out and "(local)" not in out, "the push target (refspec) when the local name is clean")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], "(delete) %s refs/heads/old-%s %s\n" % (ZERO, WORD, base))
    check(code == 1 and "old-%s" % WORD in out, "a deletion: the name is still checked")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], "(delete) %s refs/heads/old %s\n" % (ZERO, base))
    check(code == 0 and "0 commit(s)" in out, "a deletion of a clean name passes, no commit is read")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], "refs/heads/a\u00a0b %s refs/heads/a\u00a0b %s\n" % (head, base))
    check(code == 0, "a ref name with a no-break space is read as one name (only git's own separators split the line)")
    git(r, "tag", "v-%s" % WORD, head)
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], "refs/tags/v-%s %s refs/tags/v-%s %s\n" % (WORD, head, WORD, ZERO))
    check(code == 1 and "refs/tags/v-%s" % WORD in out, "a tag name")
    git(r, "tag", "-a", "v1", "-m", "release for %s" % WORD, head)
    tag_sha = git(r, "rev-parse", "refs/tags/v1")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], "refs/tags/v1 %s refs/tags/v1 %s\n" % (tag_sha, ZERO))
    check(code == 1 and "tag object of refs/tags/v1, message line 1" in out, "the message of an annotated tag")
    git(r, "tag", "-a", "v2", "-m", "fine", head, env=dict(ENV, GIT_COMMITTER_NAME="%s Releases" % WORD))
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"],
                    "refs/tags/v2 %s refs/tags/v2 %s\n" % (git(r, "rev-parse", "refs/tags/v2"), ZERO))
    check(code == 1 and "tag object of refs/tags/v2, tagger" in out, "the tagger of an annotated tag")
    git(r, "tag", "-a", "v3", "--cleanup=verbatim", "-m", "notes\n-----BEGIN %s-----\n%s%s\n-----END %s-----\n" % (WORD.upper(), WORD, WORD, WORD.upper()), head)
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"],
                    "refs/tags/v3 %s refs/tags/v3 %s\n" % (git(r, "rev-parse", "refs/tags/v3"), ZERO))
    check(code == 1 and "message line 2" in out and "message line 3" in out,
          "a tag message: a block with made-up BEGIN/END lines hides nothing")
    git(r, "tag", "-a", "v4", "--cleanup=verbatim", "-m", "release\n-----BEGIN PGP SIGNATURE-----\n\nabcd%sEFGH\n-----END PGP SIGNATURE-----\n" % WORD, head)
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"],
                    "refs/tags/v4 %s refs/tags/v4 %s\n" % (git(r, "rev-parse", "refs/tags/v4"), ZERO))
    check(code == 0, "a tag message: the base64 lines of a signature block that ends the message are not text")
    git(r, "tag", "-a", "v5", "--cleanup=verbatim", "-m", "release\n-----BEGIN PGP SIGNATURE-----\n\n%s\n-----END PGP SIGNATURE-----\nand more text\n" % WORD, head)
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"],
                    "refs/tags/v5 %s refs/tags/v5 %s\n" % (git(r, "rev-parse", "refs/tags/v5"), ZERO))
    check(code == 1 and "tag object of refs/tags/v5, message line 4" in out,
          "a tag message: the same markers in the middle of the message are plain text — a word between them is found")
    git(r, "tag", "-a", "v6", "--cleanup=verbatim", "-m", "release\n-----BEGIN SSH SIGNATURE-----\n%s\n" % WORD, head)
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"],
                    "refs/tags/v6 %s refs/tags/v6 %s\n" % (git(r, "rev-parse", "refs/tags/v6"), ZERO))
    check(code == 1 and "tag object of refs/tags/v6, message line 3" in out,
          "a tag message: a BEGIN line with no END line after it hides nothing")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"],
                    push_line("refs/heads/t-clean", head) + push_line("refs/heads/t-msg", git(r, "rev-parse", "t-msg")))
    check(code == 1 and "message line 3" in out, "two refs in one push: the second one's commits are checked too")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], "")
    check(code == 0, "nothing on stdin (nothing to push) is clean")
    code, out = run(r, ["--words", lst, "--pre-push", "origin", "url"], "garbage line\n")
    check(code == 2, "a line of stdin that is not git's: exit 2")
    return r, base


def range_cases(tmp, lst):
    """Merges, a new branch, a force push, a remote tip that is not in the clone, an unnamed remote."""
    hub = tmp / "hub.git"
    git(tmp, "init", "-q", "--bare", "-b", "main", str(hub))
    r = new_repo(tmp, "ranges")
    git(r, "remote", "add", "hub", str(hub))
    base = commit(r, "base", {"a.txt": "one\n"})
    git(r, "push", "-q", "hub", "main")
    git(r, "checkout", "-q", "-b", "side")
    side = commit(r, "side work", {"s.txt": "made with %s\n" % WORD})
    git(r, "checkout", "-q", "main")
    commit(r, "main work", {"m.txt": "plain\n"})
    git(r, "merge", "-q", "--no-ff", "side", "-m", "merge side")
    head = git(r, "rev-parse", "HEAD")
    code, out = run(r, ["--words", lst, "--pre-push", "hub", str(hub)], "refs/heads/main %s refs/heads/main %s\n" % (head, base))
    check(code == 1 and "commit %s, s.txt:1" % side[:7] in out, "a merge: the word in a commit of the side branch is found in that commit")
    check(out.count("s.txt:1") == 1, "the same change seen again through the merge is reported once")
    git(r, "checkout", "-q", "-B", "evil", base)
    git(r, "checkout", "-q", "-b", "side2")
    commit(r, "side2", {"s2.txt": "plain\n"})
    git(r, "checkout", "-q", "evil")
    commit(r, "evil main", {"m2.txt": "plain\n"})
    git(r, "merge", "-q", "--no-ff", "--no-commit", "side2")
    write(r, "m2.txt", "plain\nslipped in by the merge: %s\n" % WORD)
    git(r, "add", "--", "m2.txt")
    git(r, "commit", "-q", "-m", "merge side2")
    evil = git(r, "rev-parse", "HEAD")
    code, out = run(r, ["--words", lst, "--range", base + "..evil"])
    check(code == 1 and "commit %s, m2.txt:2" % evil[:7] in out, "a line added by the merge commit itself is found")
    # a new branch: only the commits no ref of refs/remotes/hub/* reaches
    git(r, "checkout", "-q", "-B", "old", base)
    old = commit(r, "old leak", {"o.txt": "%s\n" % WORD})
    git(r, "update-ref", "refs/remotes/hub/old", old)          # as if it were already on the remote
    git(r, "checkout", "-q", "-b", "newbr")
    commit(r, "clean on top", {"n.txt": "plain\n"})
    nb = git(r, "rev-parse", "HEAD")
    code, out = run(r, ["--words", lst, "--pre-push", "hub", str(hub)], "refs/heads/newbr %s refs/heads/newbr %s\n" % (nb, ZERO))
    check(code == 0 and "taken as already published" in out,
          "a new branch: commits a remote-tracking ref already reaches are not checked again, and a note says the refs were used")
    code, out = run(r, ["--words", lst, "--pre-push", "hub", str(hub) + "-elsewhere"], "refs/heads/newbr %s refs/heads/newbr %s\n" % (nb, ZERO))
    check(code == 1 and "o.txt:1" in out and "whole history" in out,
          "a new branch pushed to a URL other than the remote's fetch URL (a separate push URL): the whole history is checked")
    code, out = run(r, ["--words", lst, "--pre-push", "hub"], "refs/heads/newbr %s refs/heads/newbr %s\n" % (nb, ZERO))
    check(code == 1 and "o.txt:1" in out, "a new branch with no URL given: the whole history is checked")
    code, out = run(r, ["--words", lst, "--pre-push", str(hub), str(hub)], "refs/heads/newbr %s refs/heads/newbr %s\n" % (nb, ZERO))
    check(code == 1 and "o.txt:1" in out and "whole history" in out, "a new branch pushed to a URL (no named remote): the whole history is checked")
    git(r, "update-ref", "-d", "refs/remotes/hub/old")
    code, out = run(r, ["--words", lst, "--pre-push", "hub", str(hub)], "refs/heads/newbr %s refs/heads/newbr %s\n" % (nb, ZERO))
    check(code == 1 and "o.txt:1" in out, "a new branch: a commit no remote-tracking ref reaches is checked")
    # a force push: the remote's old tip is not an ancestor
    git(r, "checkout", "-q", "-B", "rewritten", base)
    commit(r, "rewritten with a word", {"r.txt": "%s again\n" % WORD})
    rw = git(r, "rev-parse", "HEAD")
    code, out = run(r, ["--words", lst, "--pre-push", "hub", str(hub)], "refs/heads/newbr %s refs/heads/newbr %s\n" % (rw, nb))
    check(code == 1 and "r.txt:1" in out and "o.txt" not in out, "a force push: the commits the old tip does not reach are checked")
    gone = "1234567890" * 4
    code, out = run(r, ["--words", lst, "--pre-push", "hub", str(hub)], "refs/heads/newbr %s refs/heads/newbr %s\n" % (rw, gone))
    check(code == 1 and "r.txt:1" in out and "not in this clone" in out, "the remote's old tip is not in this clone: checked as a new branch, with a note")
    code, out = run(r, ["--words", lst, "--range", "no-such-ref..HEAD"])
    check(code == 2 and "ERROR" in out, "a git error (an unknown ref): exit 2")
    # a replace ref: the pushed object is the real one
    git(r, "checkout", "-q", "-B", "repl", base)
    bad = commit(r, "bad", {"q.txt": "%s\n" % WORD})
    git(r, "checkout", "-q", "-B", "repl-clean", base)
    good = commit(r, "good", {"q.txt": "plain\n"})
    git(r, "replace", bad, good)
    code, out = run(r, ["--words", lst, "--range", base + ".." + bad])
    check(code == 1 and "commit %s, q.txt:1" % bad[:7] in out, "a replace ref does not hide the commit that is really pushed")
    git(r, "replace", "-d", bad)
    return r


def match_cases(tmp, repo, base):
    r = repo
    git(r, "checkout", "-q", "-B", "m-case", base)
    nfd = "E\u0308жикофон".replace("E\u0308", "\u0415\u0308")          # the same letter as base + combining mark
    commit(r, "matching", {"u.txt": "x\n%s\nquux    vendetta\nat X:/Vault/Quibble/file\nＺＯＲＢＬＡＸ\n" % nfd})
    lst = words_file(tmp, "match.txt", "", raw=b"\xef\xbb\xbf# a comment with zorblax-free text\r\n" +
                     ("%s\r\n\r\n  %s  \r\n%s\r\n#%s\r\n%s\r\n" % (CYR, PHRASE, PATHW, "notaword", WORD)).encode("utf-8"))
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "u.txt:2" in out, "a decomposed letter in the text matches the composed one in the list (Unicode normalization)")
    check("u.txt:3" in out, "a phrase matches across a run of spaces")
    check("u.txt:4" in out, "a path matches with either slash and in any case")
    check("u.txt:5" in out, "full-width letters match (compatibility normalization)")
    check("u.txt:1" not in out and out.count("u.txt:") == 4, "a BOM, CRLF, blank lines and comments in the list: exactly the four lines hit")
    git(r, "checkout", "-q", "-B", "m-seps", base)
    commit(r, "escaped paths", {"j.json": '{"dir": "X:\\\\Vault\\\\Quibble\\\\f"}\nx://vault//quibble\nx:\\/vault\\/quibble\nx:/vault/other\n'})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and all("j.json:%d" % n in out for n in (1, 2, 3)) and "j.json:4" not in out,
          "a path escaped for JSON (doubled backslashes, doubled or escaped slashes) matches the list's plain path")
    git(r, "checkout", "-q", "-B", "m-wrap", base)
    commit(r, "wrapped\n\nthe text says quux\nvendetta at the end", {"w.txt": "x\nit is called Quux\n  Vendetta, you know\ny\n"})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "w.txt:2-3" in out and "message line 3-4" in out and out.count('"%s"' % PHRASE) == 2,
          "a phrase wrapped over a line break is found, in a file and in a commit message (lines N-N+1)")
    git(r, "checkout", "-q", "-B", "m-join", base)
    apart = commit(r, "apart", {"p.txt": "top\nQuux\nthe line between\nVendetta\nbottom\n"})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 0, "the two halves of a phrase with a line between them are no hit")
    commit(r, "the line between is gone", {"p.txt": "top\nQuux\nVendetta\nbottom\n"})
    code, out = run(r, ["--words", lst, "--range", apart + "..HEAD"])
    check(code == 1 and "p.txt:2-3" in out,
          "a phrase that two OLD lines form once the line between them is deleted is found")
    code, out = run(r, ["--words", lst, "--list-check"])
    check(code == 0 and "4 word(s)" in out and "WARNING" not in out, "--list-check counts the words (comments and blank lines are not words)")
    short = words_file(tmp, "short.txt", "# c\nab\n%s\n" % WORD)
    code, out = run(r, ["--words", short, "--list-check"])
    check(code == 0 and "WARNING" in out and "line 2" in out and '"ab"' not in out, "--list-check warns about a word shorter than 3 characters, by its line number")
    code, out = run(r, ["--words", str(tmp / "absent.txt"), "--range", base + "..HEAD"])
    check(code == 2 and "Nothing was checked" in out, "no list: exit 2, nothing was checked")
    empty = words_file(tmp, "empty.txt", "# only a comment\n\n   \n")
    code, out = run(r, ["--words", empty, "--range", base + "..HEAD"])
    check(code == 2 and "no words" in out, "a list without words: exit 2")
    code, out = run(r, ["--words", empty, "--list-check"])
    check(code == 2, "--list-check on a list without words: exit 2")
    u16 = words_file(tmp, "u16.txt", "", raw=(WORD + "\n").encode("utf-16"))
    code, out = run(r, ["--words", u16, "--range", base + "..HEAD"])
    check(code == 2 and "UTF-8" in out, "a list that is not UTF-8: exit 2")
    code, out = run(r, ["--range", base + "..HEAD"])
    check(code == 2, "no --words: exit 2")
    code, out = run(r, ["--words", lst, "--rnge", base + "..HEAD"])
    check(code == 2, "a misspelled flag: exit 2")
    code, out = run(r, ["--words", lst, "--help"])
    check(code == 2, "--help exits with 2 (0 means clean)")


def unchecked_cases(tmp, lst, repo, base):
    r = repo
    git(r, "checkout", "-q", "-B", "u-bin", base)
    commit(r, "a picture", {"pic.bin": b"\x89PNG\x00\x01" + WORD.encode() + b"\x00", "ok.txt": "plain\n"})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "NOT CHECKED" in out and "pic.bin: a binary file" in out and "FOUND" not in out,
          "a binary file: exit 1 with the NOT CHECKED list")
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD", "--allow-unchecked"])
    check(code == 0 and "NOT CHECKED" in out and "allowed by the owner" in out, "--allow-unchecked: the list is a warning, exit 0")
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"], env=dict(ENV, INTERNAL_WORDS_ALLOW_UNCHECKED="1"))
    check(code == 0, "INTERNAL_WORDS_ALLOW_UNCHECKED=1 does the same")
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"], env=dict(ENV, INTERNAL_WORDS_ALLOW_UNCHECKED="yes"))
    check(code == 1, "any other value of the variable does not switch the stop off")
    commit(r, "and a word", {"ok.txt": "plain\n%s\n" % WORD})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD", "--allow-unchecked"])
    check(code == 1 and "ok.txt:2" in out, "--allow-unchecked does not switch the words off: a hit is still exit 1")
    git(r, "checkout", "-q", "-B", "u-enc", base)
    commit(r, "legacy text", {"legacy.txt": "слово в старой кодировке\n".encode("cp1251")})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "legacy.txt: not UTF-8 text" in out, "a file in a legacy encoding: not checked, exit 1")
    git(r, "checkout", "-q", "-B", "u-16", base)
    commit(r, "utf-16 text", {"wide.txt": ("first\n%s here\n" % WORD).encode("utf-16")})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "wide.txt:2" in out and "NOT CHECKED" not in out, "UTF-16 with a BOM is read and checked")
    git(r, "checkout", "-q", "-B", "u-bom", base)
    commit(r, "a stray BOM", {"stray.txt": b"\xff\xfe" + ("plain text with %s inside.\n" % WORD).encode("ascii")})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "stray.txt:1" in out, "ordinary text behind a stray UTF-16 BOM is still read")
    git(r, "checkout", "-q", "-B", "u-bom0", base)
    commit(r, "binary behind a BOM", {"blob.dat": b"\xff\xfe" + "ab\0cd\n".encode("utf-16-le"), "blob32.dat": b"\xff\xfe\x00\x00" + "ab\0cd".encode("utf-32-le")})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "blob.dat: a binary file" in out and "blob32.dat: a binary file" in out,
          "a file that decodes by its UTF-16/32 BOM but holds NUL characters is a binary file: not checked, exit 1")
    git(r, "checkout", "-q", "-B", "u-lfs", base)
    commit(r, "a pointer", {"big.psd": "version https://git-lfs.github.com/spec/v1\noid sha256:%s\nsize 12\n" % ("0" * 64)})
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "big.psd: a git-lfs pointer" in out, "a git-lfs pointer: the real content is not visible, not checked, exit 1")
    git(r, "checkout", "-q", "-B", "u-sub", base)
    git(r, "update-index", "--add", "--cacheinfo", "160000,%s,vendor/lib" % base)
    git(r, "commit", "-q", "-m", "a submodule")
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "vendor/lib: a submodule" in out, "a submodule: not checked, exit 1")
    git(r, "checkout", "-q", "-B", "u-link", base)
    blob = git(r, "hash-object", "-w", "--stdin", data=("../%s/target" % WORD).encode())
    git(r, "update-index", "--add", "--cacheinfo", "120000,%s,link" % blob)
    git(r, "commit", "-q", "-m", "a symlink")
    code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
    check(code == 1 and "link (symlink target)" in out, "the target of a symlink is checked")
    git(r, "checkout", "-q", "-f", "-B", "u-msg", base)
    tree = git(r, "rev-parse", "HEAD^{tree}")
    raw = ("tree %s\nparent %s\nauthor Dev <dev@example.com> 1700000000 +0000\ncommitter Dev <dev@example.com> 1700000000 +0000\n"
           "encoding cp1251\n\nсообщение %s\n" % (tree, base, CYR)).encode("cp1251")
    c = git(r, "hash-object", "-t", "commit", "-w", "--stdin", data=raw)
    code, out = run(r, ["--words", lst, "--range", base + ".." + c])
    check(code == 1 and "message line 1" in out and '"%s"' % CYR in out, "a commit message in a declared legacy encoding is decoded and checked")
    raw = raw.replace(b"encoding cp1251\n", b"")
    c = git(r, "hash-object", "-t", "commit", "-w", "--stdin", data=raw)
    code, out = run(r, ["--words", lst, "--range", base + ".." + c])
    check(code == 1 and "its text is not valid utf-8" in out, "a commit message that is not UTF-8 and declares no encoding: not checked")
    sig = ("gpgsig -----BEGIN PGP SIGNATURE-----\n \n abcd%sEFGH1234\n Comment: by %s\n -----END PGP SIGNATURE-----\n"
           % (WORD, PHRASE))
    raw = ("tree %s\nparent %s\nauthor Dev <dev@example.com> 1700000000 +0000\ncommitter Dev <dev@example.com> 1700000000 +0000\n"
           "%s\nsigned\n" % (tree, base, sig)).encode("utf-8")
    c = git(r, "hash-object", "-t", "commit", "-w", "--stdin", data=raw)
    code, out = run(r, ["--words", lst, "--range", base + ".." + c])
    check(code == 1 and '"%s"' % PHRASE in out and '"%s"' % WORD not in out,
          "a signature block: its base64 lines are skipped, any other line inside it is checked")
    for what, hdr, sig in (("a block that does not end the header's value", "gpgsig", "gpgsig -----BEGIN PGP SIGNATURE-----\n %s\n -----END PGP SIGNATURE-----\n trailing\n" % WORD),
                           ("BEGIN and END markers of different kinds", "gpgsig", "gpgsig -----BEGIN PGP SIGNATURE-----\n %s\n -----END SSH SIGNATURE-----\n" % WORD),
                           ("a mergetag whose signature is followed by more text", "mergetag",
                            "mergetag object %s\n type commit\n tag t\n \n note\n -----BEGIN PGP SIGNATURE-----\n %s\n -----END PGP SIGNATURE-----\n more\n" % (base, WORD))):
        raw = ("tree %s\nparent %s\nauthor Dev <dev@example.com> 1700000000 +0000\ncommitter Dev <dev@example.com> 1700000000 +0000\n"
               "%s\nsigned\n" % (tree, base, sig)).encode("utf-8")
        c = git(r, "hash-object", "-t", "commit", "-w", "--stdin", "--literally", data=raw)
        code, out = run(r, ["--words", lst, "--range", base + ".." + c])
        check(code == 1 and ('commit %s, %s: "%s"' % (c[:7], hdr, WORD)) in out,
              "a signed header, %s: the word between the markers is found, in that header" % what)


def where_cases(tmp, lst, repo, base):
    """By hand too: a script or a word list inside a working tree of the repository being checked — nothing is checked."""
    r = repo
    git(r, "checkout", "-q", "-f", "-B", "w-where", base)
    commit(r, "plain", {"w.txt": "plain\n"})
    copy = Path(r) / "tools copy" / "check-internal-words.py"           # untracked: a copy a checkout could replace
    inlist = Path(r) / "words here.txt"
    into = tmp / "link into the checked repository"
    wt = tmp / "sibling of the checked repository"
    try:
        copy.parent.mkdir()
        shutil.copy(str(SCRIPT), str(copy))
        shutil.copy(lst, str(inlist))
        code, out = run(r, ["--words", lst, "--range", base + "..HEAD"], script=copy)
        check(code == 1 and "NOT CHECKED" in out and "inside" in out and "<workspace>/tools/" in out and "clean" not in out,
              "a script inside the repository being checked, run by hand: nothing is checked (exit 1), the message says where it belongs")
        code, out = run(r, ["--words", str(inlist), "--range", base + "..HEAD"])
        check(code == 1 and "NOT CHECKED" in out and "<workspace>/agents/" in out and "clean" not in out,
              "a word list inside the repository being checked: nothing is checked (exit 1), the message says where it belongs")
        code, out = run(r, ["--words", str(inlist), "--range", base + "..HEAD"], env=dict(ENV, INTERNAL_WORDS_ALLOW_UNCHECKED="1"))
        check(code == 1 and "NOT CHECKED" in out, "a word list inside the repository: the owner's switch for unreadable items does not turn this off")
        code, out = run(r, ["--words", str(inlist), "--list-check"])
        check(code == 0 and "word(s)" in out, "--list-check reads no repository: the place of the list is not judged there")
        if os.name == "nt":
            code, out = run(r, ["--words", str(inlist).swapcase(), "--range", base + "..HEAD"])
            check(code == 1 and "NOT CHECKED" in out, "Windows: the same list named in other letter case is still inside")
        else:
            skip("a path in other letter case: the letter case matters on this file system")
        if link_dir(into, copy.parent):
            code, out = run(r, ["--words", lst, "--range", base + "..HEAD"], script=into / "check-internal-words.py")
            check(code == 1 and "NOT CHECKED" in out, "a link outside the repository that leads to a script inside it: nothing is checked")
        else:
            skip("a link outside the repository that leads to a script inside it: no link can be made here")
        git(r, "worktree", "add", "-q", "--detach", str(wt), base)
        (wt / "tools").mkdir()
        shutil.copy(str(SCRIPT), str(wt / "tools" / "check-internal-words.py"))
        code, out = run(r, ["--words", lst, "--range", base + "..HEAD"], script=wt / "tools" / "check-internal-words.py")
        check(code == 1 and "NOT CHECKED" in out, "a script in another linked worktree of the repository being checked: nothing is checked")
        code, out = run(r, ["--words", lst, "--range", base + "..HEAD"])
        check(code == 0 and "clean" in out, "the script and the list outside every working tree: checked as usual")
        # git answers neither call (missing, or refusing for every reason at once): nothing was checked — never a quiet pass
        dead = tmp / "dead git"
        dead.mkdir()
        if os.name == "nt":
            shutil.copy(sys.executable, str(dead / "git.exe"))    # a real program that fails any git call (bad options)
        else:
            g = dead / "git"
            g.write_text("#!/bin/sh\nexit 1\n", encoding="ascii")
            os.chmod(str(g), 0o755)
        deadenv = dict(ENV, PATH=str(dead) + os.pathsep + ENV["PATH"])
        code, out = run(r, ["--words", lst, "--range", base + "..HEAD"], env=deadenv)
        check(code == 1 and "NOT CHECKED" in out and "did not answer" in out and "clean" not in out,
              "git answers neither call: nothing is checked (exit 1) — the push must not go, never a quiet pass")
        # a half-answer: rev-parse failing alone is a bare repository (the linked trees are all that matter there);
        # worktree list failing leaves the linked trees unknown — that is not a pass either
        spec = importlib.util.spec_from_file_location("ciw_where_unit", str(SCRIPT))
        cw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cw)

        class HalfGit:
            def __init__(self, fails):
                self.fails = fails

            def run(self, *args, **_k):
                if args[0] in self.fails:
                    raise cw.Fail(args[0])
                return b""

        prob = cw.where_problem(HalfGit({"rev-parse", "worktree"}), str(SCRIPT), lst)
        check(prob and "did not answer" in prob, "where_problem: git dead — 'did not answer', a not-checked")
        prob = cw.where_problem(HalfGit({"worktree"}), str(SCRIPT), lst)
        check(prob and "linked trees" in prob and "a single call" not in prob,
              "where_problem: only `worktree list` fails — the linked trees are unknown, a not-checked")
        check(cw.where_problem(HalfGit({"rev-parse"}), str(SCRIPT), lst) is None,
              "where_problem: only rev-parse fails (a bare repository without linked trees) — the place is checked")
    finally:
        unlink_dir(into)
        if wt.exists():
            git(r, "worktree", "remove", "--force", str(wt))
        rmtree(copy.parent)
        if inlist.exists():
            os.unlink(str(inlist))


def shared_code_checks():
    """_inside and _work_trees: one text in the three scripts and in the pre-push hook that install-hooks.py writes."""
    def block(path, name):
        lines = Path(path).read_text(encoding="utf-8").split("\n")
        start = next((i for i, ln in enumerate(lines) if ln.startswith("def %s(" % name)), None)
        if start is None:
            return None
        end = next((i for i in range(start + 1, len(lines)) if lines[i] and not lines[i][0].isspace()), len(lines))
        while end > start and not lines[end - 1].strip():
            end -= 1
        return "\n".join(lines[start:end]) + "\n"
    spec = importlib.util.spec_from_file_location("install_hooks_shared", str(HERE / "install-hooks.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if os.name == "nt":
        here = str(HERE / "no such folder")
        check(mod._inside(os.path.join(here.swapcase(), "X.PY"), here) and not mod._inside(here + "-other", here),
              "_inside on Windows: a path that does not exist, in other letter case, is inside (only the letter case differs)")
    else:
        skip("_inside and the letter case: it matters on this file system")
    for name in ("_inside", "_work_trees"):
        got = {f: block(HERE / f, name) for f in ("ai-review.py", "check-internal-words.py", "install-hooks.py")}
        first = got["install-hooks.py"]
        check(first is not None and all(v == first for v in got.values()) and first in getattr(mod, "IW_BLOCK", ""),
              "%s: the same text, byte for byte, in ai-review.py, check-internal-words.py, install-hooks.py and its pre-push hook %s"
              % (name, sorted(f for f, v in got.items() if v is None or v != first)))


def tree_cases(tmp, lst, repo, base):
    r = repo
    git(r, "checkout", "-q", "-f", "-B", "t-tree", base)
    blob = git(r, "hash-object", "-w", "--stdin", data=b"plain\n")
    git(r, "update-index", "--add", "--cacheinfo", '100644,%s,quo"te\ttab.txt' % blob)     # a name git quotes; no such file on Windows
    commit(r, "old word", {"deep/old.txt": "has %s inside\n" % WORD, "имя с пробелом.txt": "plain\n"})
    last = commit(r, "last, clean", {"z.txt": "plain\n"})
    code, out = run(r, ["--words", lst, "--range", "HEAD~1..HEAD"])
    check(code == 0, "the last commit alone is clean")
    code, out = run(r, ["--words", lst, "--tree", "HEAD"])
    check(code == 1 and "tree %s, deep/old.txt:1" % last[:7] in out, "--tree finds a word that the last diff does not have")
    git(r, "rm", "-q", "deep/old.txt")
    commit(r, "drop it")
    code, out = run(r, ["--words", lst, "--tree", "HEAD"])
    check(code == 0 and "clean" in out and "4 name(s)" in out,
          "--tree over a clean revision passes; names with a space, Cyrillic, a quote and a tab are all read")
    commit(r, "named", {"каталог %s/файл.txt" % CYR.lower(): "plain\n"})
    code, out = run(r, ["--words", lst, "--tree", "HEAD"])
    check(code == 1 and "file name" in out and '"%s"' % CYR in out, "--tree checks file names (a Cyrillic word in a folder name)")
    code, out = run(r, ["--words", lst, "--tree", "no-such-rev"])
    check(code == 2, "--tree over an unknown revision: exit 2")


def hook_cases(tmp, lst):
    """install-hooks.py: the pre-push block, its settings in git config, a real `git push` through the hook."""
    spec = importlib.util.spec_from_file_location("install_hooks_iw", str(HERE / "install-hooks.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    saved = {k: os.environ.get(k) for k in ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"
    try:
        hub = tmp / "pub.git"
        git(tmp, "init", "-q", "--bare", "-b", "main", str(hub))
        r = new_repo(tmp, "hook repo ё")                       # a space and a non-Latin letter in the clone's path
        git(r, "remote", "add", "hub", str(hub))
        commit(r, "base", {"a.txt": "one\n"})
        root = os.path.abspath(git(r, "rev-parse", "--show-toplevel"))
        hookdir = Path(root) / ".git" / "hooks"
        hookdir.mkdir(parents=True, exist_ok=True)
        with open(str(hookdir / "pre-push"), "w", encoding="utf-8", newline="\n") as f:
            f.write("#!/bin/sh\ncat > seen.txt\n")              # a neighbour that reads git's lines after our block
        tools = tmp / "ws dir $x ё" / "tools"                   # a space, a dollar and a non-Latin letter in the script's path
        tools.mkdir(parents=True)
        shutil.copy(str(SCRIPT), str(tools / "check-internal-words.py"))
        (tmp / "списки ё").mkdir()                              # and in the list's path
        lst = shutil.copy(lst, str(tmp / "списки ё" / "слова.txt"))
        st, hook, _ = mod.install_words(root, lst, str(tools / "check-internal-words.py"))
        text = Path(hook).read_text(encoding="utf-8")
        check(text.count(mod.IW_BEGIN_MARK) == 1 and text.index(mod.IW_BEGIN_MARK) < text.index("cat > seen.txt"),
              "the block goes before the neighbour's line of an existing pre-push hook")
        check("ws dir" not in text and str(tmp) not in text and sys.executable.replace("\\", "/") not in text,
              "the hook text holds no path of this machine")
        cfg = {k: git(r, "config", "--local", "--get", "internalwords." + k) for k in ("script", "list", "python")}
        check(cfg["script"].endswith("ws dir $x ё/tools/check-internal-words.py") and cfg["list"].endswith("слова.txt") and os.path.isabs(cfg["list"]) and cfg["python"],
              "the paths of the script, the list and the interpreter are in the clone's git config")
        mod.install_words(root, lst, str(tools / "check-internal-words.py"))
        text2 = Path(hook).read_text(encoding="utf-8")
        check(text2 == text, "a second install changes nothing (idempotent)")
        sh = shutil.which("sh")
        if sh is None:
            skip("sh -n on the hook: sh is not on PATH (the pushes below still run the hook: git brings its own sh)")
        else:
            check(subprocess.run([sh, "-n", hook], capture_output=True).returncode == 0, "sh -n accepts the hook")
        p = subprocess.run(["git", "push", "hub", "main"], cwd=str(r), env=ENV, capture_output=True)
        seen = (Path(root) / "seen.txt").read_text(encoding="utf-8") if (Path(root) / "seen.txt").exists() else ""
        check(p.returncode == 0 and "refs/heads/main" in git(hub, "show-ref"), "a clean push goes through the hook")
        check(seen.startswith("refs/heads/main ") and seen.count("\n") == 1, "the neighbour after the block still reads git's lines from stdin")
        os.unlink(str(Path(root) / "seen.txt"))
        p = subprocess.run(["git", "push", "hub", "main"], cwd=str(r), env=ENV, capture_output=True)
        if not (Path(root) / "seen.txt").exists():
            skip("nothing to push: this git does not run the hook then")
        else:
            check(p.returncode == 0 and (Path(root) / "seen.txt").read_bytes() == b"",
                  "nothing to push: the push passes and the neighbour gets an empty stdin, not an empty line")
        git(r, "checkout", "-q", "-b", "leak")
        commit(r, "leak", {"l.txt": "about %s\n" % WORD})
        p = subprocess.run(["git", "push", "hub", "leak"], cwd=str(r), env=ENV, capture_output=True)
        err = p.stderr.decode("utf-8", "replace")
        check(p.returncode != 0 and "l.txt:1" in err and "refs/heads/leak" not in git(hub, "show-ref"),
              "a push with an internal word is blocked: the remote does not get the branch")
        git(r, "checkout", "-q", "-B", "pic", "main")
        commit(r, "pic", {"p.bin": b"\x00\x01\x02"})
        p = subprocess.run(["git", "push", "hub", "pic"], cwd=str(r), env=ENV, capture_output=True)
        check(p.returncode != 0 and "NOT CHECKED" in p.stderr.decode("utf-8", "replace"), "a push with a binary file is blocked")
        p = subprocess.run(["git", "push", "hub", "pic"], cwd=str(r), env=dict(ENV, INTERNAL_WORDS_ALLOW_UNCHECKED="1"), capture_output=True)
        check(p.returncode == 0 and "refs/heads/pic" in git(hub, "show-ref"), "the same push with the owner's switch goes through")
        git(r, "checkout", "-q", "-B", "after", "main")
        commit(r, "after", {"b.txt": "plain\n"})
        os.rename(lst, lst + ".gone")
        try:
            p = subprocess.run(["git", "push", "hub", "after"], cwd=str(r), env=ENV, capture_output=True)
            check(p.returncode != 0 and "not set up" in p.stderr.decode("utf-8", "replace"), "the list disappeared: the push is blocked")
        finally:
            os.rename(lst + ".gone", lst)
        real = tools / "check-internal-words.py"
        whole = real.read_bytes()
        try:
            for cut, what in ((b"", "an empty copy of the script"), (whole[:whole.rindex(b"if __name__")], "a copy of the script cut before its last lines")):
                real.write_bytes(cut)
                p = subprocess.run(["git", "push", "hub", "after"], cwd=str(r), env=ENV, capture_output=True)
                check(p.returncode != 0 and "did not pass" in p.stderr.decode("utf-8", "replace") and "refs/heads/after" not in git(hub, "show-ref"),
                      "%s exits with 0 and prints no `passed` line: the push is blocked" % what)
        finally:
            real.write_bytes(whole)
        git(r, "config", "--local", "internalwords.python", str(tmp / "no-such-python"))
        p = subprocess.run(["git", "push", "hub", "after"], cwd=str(r), env=ENV, capture_output=True)
        check(p.returncode == 0, "the recorded interpreter is gone: one from PATH is used")
        # the paths in git config come to lead inside the repository after the install: the hook refuses before it runs the script
        good = {k: git(r, "config", "--local", "--get", "internalwords." + k) for k in ("script", "list")}
        git(r, "checkout", "-q", "-B", "in-check", "main")
        commit(r, "in-check", {"d.txt": "plain\n"})
        stub = Path(root) / "tools" / "check-internal-words.py"          # what a commit or a checkout could put there
        inlist = Path(root) / "words copy.txt"
        into = tmp / "link to the clone's tools"
        try:
            stub.parent.mkdir(exist_ok=True)
            stub.write_text("print(%r)\n" % "internal-words: pre-push check passed", encoding="utf-8")
            shutil.copy(lst, str(inlist))
            cases = [("script", str(stub), "<workspace>/tools/", "the script's path in git config rewritten to a stub inside the repository"),
                     ("list", str(inlist), "<workspace>/agents/", "the list's path in git config rewritten to a copy inside the repository")]
            if os.name == "nt":
                cases.append(("script", str(stub).swapcase(), "<workspace>/tools/", "Windows: the stub inside the repository named in other letter case"))
            if link_dir(into, stub.parent):
                cases.append(("script", str(into / "check-internal-words.py"), "<workspace>/tools/",
                              "the script's path leads outside the repository and through a link back inside"))
            else:
                skip("a script path that leads through a link into the repository: no link can be made here")
            for key, val, home, what in cases:
                git(r, "config", "--local", "internalwords." + key, val.replace("\\", "/"))
                try:
                    p = subprocess.run(["git", "push", "hub", "in-check"], cwd=str(r), env=ENV, capture_output=True)
                    err = p.stderr.decode("utf-8", "replace")
                    check(p.returncode != 0 and "NOT CHECKED" in err and "inside" in err and home in err
                          and "refs/heads/in-check" not in git(hub, "show-ref"),
                          "%s after the install: the push is blocked as not checked, and the hook says where it belongs" % what)
                finally:
                    git(r, "config", "--local", "internalwords." + key, good[key])
            # a module a commit could put at the top of the repository (git runs the hook there): never imported by the hook
            planted, mark = Path(root) / "subprocess.py", Path(root) / "planted-was-imported.txt"
            planted.write_text("open(%r, 'w').close()\ndef run(*a, **k):\n    raise OSError('planted')\n" % str(mark), encoding="utf-8")
            git(r, "config", "--local", "internalwords.script", str(stub).replace("\\", "/"))
            try:
                p = subprocess.run(["git", "push", "hub", "in-check"], cwd=str(r), env=ENV, capture_output=True)
                check(p.returncode != 0 and "NOT CHECKED" in p.stderr.decode("utf-8", "replace") and not mark.exists()
                      and "refs/heads/in-check" not in git(hub, "show-ref"),
                      "a subprocess.py at the top of the repository: the hook's check is not fooled — the stub inside is still refused")
            finally:
                git(r, "config", "--local", "internalwords.script", good["script"])
            p = subprocess.run(["git", "push", "hub", "in-check"], cwd=str(r), env=ENV, capture_output=True)
            check(p.returncode == 0 and not mark.exists(),
                  "the paths set back outside the repository: the push goes through, and the subprocess.py at the top was never imported")
        finally:
            unlink_dir(into)
            rmtree(stub.parent)
            for f in (inlist, Path(root) / "subprocess.py", Path(root) / "planted-was-imported.txt"):
                if f.exists():
                    os.unlink(str(f))
        git(r, "config", "--local", "--unset", "internalwords.script")
        git(r, "checkout", "-q", "-B", "after2", "main")
        commit(r, "after2", {"c.txt": "plain\n"})
        p = subprocess.run(["git", "push", "hub", "after2"], cwd=str(r), env=ENV, capture_output=True)
        check(p.returncode != 0 and "not set up" in p.stderr.decode("utf-8", "replace"), "the settings disappeared from git config: the push is blocked, and the hook says why")
        # the hook's own copy of the where-check, run as a program: git answers neither call — it blocks instead of skipping
        prog = mod.IW_BLOCK.split("<<'_IW_WHERE_EOF'\n", 1)[1].split("\n_IW_WHERE_EOF", 1)[0]
        where_py = tmp / "iw-where-copy.py"
        where_py.write_text(prog + "\n", encoding="utf-8")
        dead = tmp / "dead git for the hook copy"
        dead.mkdir()
        if os.name == "nt":
            shutil.copy(sys.executable, str(dead / "git.exe"))    # a real program that fails any git call (bad options)
        else:
            g = dead / "git"
            g.write_text("#!/bin/sh\nexit 1\n", encoding="ascii")
            os.chmod(str(g), 0o755)
        p = subprocess.run([sys.executable, str(where_py), str(tools / "check-internal-words.py"), lst],
                           cwd=str(r), env=dict(ENV, PATH=str(dead) + os.pathsep + ENV["PATH"]), capture_output=True)
        said = (p.stdout + p.stderr).decode("utf-8", "replace")
        check(p.returncode == 1 and "did not answer" in said,
              "the hook's own copy of the where-check, git dead: it blocks (exit 1), it does not quietly skip")
        p = subprocess.run([sys.executable, str(where_py), str(tools / "check-internal-words.py"), lst],
                           cwd=str(r), env=ENV, capture_output=True)
        check(p.returncode == 0 and (p.stdout + p.stderr).decode("utf-8", "replace") == "",
              "the hook's own copy of the where-check, git alive and the paths outside the tree: it passes quietly")
        # the same copy with a half-dead git — `worktree list` alone fails: still a block, the linked trees would be missed
        import contextlib, io
        real_run = subprocess.run

        def half_git(args, **_k):
            if "worktree" in args:
                return subprocess.CompletedProcess(args, 1, b"", b"")
            return subprocess.CompletedProcess(args, 0, b"", b"")

        subprocess.run, old_argv = half_git, sys.argv[:]
        try:
            sys.argv = ["iw-where-copy", str(tools / "check-internal-words.py"), lst]
            with contextlib.redirect_stdout(io.StringIO()) as so:
                try:
                    exec(compile(prog, "iw-where-copy", "exec"), {"__name__": "__main__", "__file__": str(where_py)})
                    code = 0
                except SystemExit as e:
                    code = e.code if isinstance(e.code, int) else 1
            said = so.getvalue()
        finally:
            subprocess.run, sys.argv = real_run, old_argv
        check(code == 1 and "linked trees" in said,
              "the hook's own copy, `worktree list` unanswered (rev-parse answered): blocked — the linked trees would be missed")
        check(mod.remove_words(root) == "block removed" and "internal-words" not in Path(hook).read_text(encoding="utf-8")
              and "cat > seen.txt" in Path(hook).read_text(encoding="utf-8"), "--remove takes the block out and leaves the neighbour's line")
        check(git(r, "config", "--local", "--get-regexp", "^internalwords\\.", ok=False) == "", "--remove clears the settings in git config")
        # refusals of the installer: a Python inside the repository (a virtual environment there) is never recorded for the hook
        venv, nogl = Path(root) / ".venv", tmp / "fake gitleaks for the venv case"
        nogl.mkdir()
        if os.name == "nt":                     # a fake gitleaks on PATH: an installer that is not refused must download nothing
            (nogl / "gitleaks.cmd").write_text("@exit /b 0\r\n", encoding="ascii")
        else:
            (nogl / "gitleaks").write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
            os.chmod(str(nogl / "gitleaks"), 0o755)
        try:
            made = subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], capture_output=True).returncode == 0
            vpy = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            if not (made and vpy.exists()):
                skip("a Python inside the repository: no virtual environment can be made here")
            else:
                git(r, "config", "--local", "--unset-all", "internalwords.python", ok=False)
                p = subprocess.run([str(vpy), str(HERE / "install-hooks.py"), "--internal-words", lst, "--internal-words-script",
                                    str(tools / "check-internal-words.py")], cwd=str(r), capture_output=True,
                                   env=dict(ENV, PATH=str(nogl) + os.pathsep + ENV.get("PATH", "")))
                said = (p.stdout + p.stderr).decode("utf-8", "replace")
                check(p.returncode == 1 and "inside the repository" in said and "Python" in said
                      and git(r, "config", "--local", "--get-regexp", "^internalwords\\.", ok=False) == ""
                      and not (hookdir / "pre-push").read_text(encoding="utf-8").count(mod.IW_BEGIN_MARK),
                      "the installer run by a Python inside the repository (a virtual environment there): refused — no block, no settings")
        finally:
            rmtree(venv)
            mod.remove_words(root)              # the old code installed here: the cases below start with no block and no settings
            mod.remove(root)
        inrepo = Path(root) / "tools" / "check-internal-words.py"
        inrepo.parent.mkdir(exist_ok=True)
        shutil.copy(str(SCRIPT), str(inrepo))
        try:
            mod.install_words(root, lst, str(inrepo))
            check(False, "a script inside the repository is refused, also when it is named explicitly")
        except RuntimeError as e:
            check("outside" in str(e) and "--internal-words-script" in str(e) and not (hookdir / "pre-push").read_text(encoding="utf-8").count(mod.IW_BEGIN_MARK)
                  and git(r, "config", "--local", "--get-regexp", "^internalwords\\.", ok=False) == "",
                  "a script inside the repository is refused, also when it is named explicitly: no block, no settings")
        check(mod._inside(str(inrepo), root) and not mod._inside(str(tools / "check-internal-words.py"), root),
              "inside / outside the repository is told apart (the workspace's copy is outside)")
        # the default lookup: an installer and a script copy inside the repository, a workspace with tools/ next to the list's folder
        shutil.copy(str(HERE / "install-hooks.py"), str(inrepo.parent / "install-hooks.py"))
        spec = importlib.util.spec_from_file_location("install_hooks_inrepo", str(inrepo.parent / "install-hooks.py"))
        mod2 = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod2)
        ws = tmp / "ws2"
        (ws / "agents").mkdir(parents=True)
        (ws / "tools").mkdir()
        wlst = shutil.copy(lst, str(ws / "agents" / "words.txt"))
        try:
            mod2.find_words_script(root, wlst)
            check(False, "the default lookup: only a copy inside the repository is there — refused")
        except RuntimeError as e:
            check("outside" in str(e), "the default lookup: only a copy inside the repository is there — refused")
        shutil.copy(str(SCRIPT), str(ws / "tools" / "check-internal-words.py"))
        found = mod2.find_words_script(root, wlst)
        check(os.path.normcase(found) == os.path.normcase(os.path.abspath(str(ws / "tools" / "check-internal-words.py"))),
              "the default lookup: the copy inside the repository is passed over, the workspace's copy is taken")
        wt = tmp / "sibling wt"
        git(r, "worktree", "add", "-q", "--detach", str(wt), "main")
        try:
            (wt / "tools").mkdir(exist_ok=True)
            shutil.copy(str(SCRIPT), str(wt / "tools" / "check-internal-words.py"))
            refused(lambda: mod.find_words_script(root, lst, str(wt / "tools" / "check-internal-words.py")), "outside",
                    "a script in another linked worktree of the same repository is refused")
        finally:
            git(r, "worktree", "remove", "--force", str(wt))        # later cases must not see a leftover tree
        # links, both ways: abspath catches the first, only realpath the second
        for what, link, target in (("a link inside the repository that leads to a script outside it", Path(root) / "linked-tools", tools),
                                   ("a link outside the repository that leads to a script inside it", tmp / "link into the repository", inrepo.parent)):
            if not link_dir(link, target):
                skip("%s: no link can be made here" % what)
                continue
            try:
                via = str(link / "check-internal-words.py")
                check(os.path.isfile(via), "%s: the link works" % what)
                refused(lambda: mod.find_words_script(root, lst, via), "outside", "%s is refused" % what)
            finally:
                unlink_dir(link)
        # the word list inside the repository: refused like the script, nothing is written
        inlist = Path(root) / "words-in-the-repository.txt"
        shutil.copy(lst, str(inlist))
        try:
            refused(lambda: mod.install_words(root, str(inlist), str(tools / "check-internal-words.py")), "the list itself is a leak",
                    "a word list inside the repository is refused")
            check(not (hookdir / "pre-push").read_text(encoding="utf-8").count(mod.IW_BEGIN_MARK)
                  and git(r, "config", "--local", "--get-regexp", "^internalwords\\.", ok=False) == "",
                  "a word list inside the repository: no block, no settings")
        finally:
            os.unlink(str(inlist))
        os.unlink(str(inrepo))
        os.unlink(str(inrepo.parent / "install-hooks.py"))
        spec = importlib.util.spec_from_file_location("check_internal_words_iw", str(SCRIPT))
        cw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cw)
        check(('"%s"*)' % cw.PASSED) in mod.IW_BLOCK and mod.IW_BLOCK.count("pre-push check passed") == 1,
              "the line the script prints after a passed check is the line the hook block waits for")

        def tip_with_limit(ref, limit):
            """Checker.tip() of a ref with MAX_BLOB lowered for the call: (the commit it found, the checker)."""
            here, real = os.getcwd(), cw.MAX_BLOB
            g = cw.Git()
            try:
                os.chdir(root)
                cw.MAX_BLOB = limit
                ck = cw.Checker(cw.Words(lst), g)
                return ck.tip(ref, git(r, "rev-parse", ref)), ck
            finally:
                cw.MAX_BLOB = real
                os.chdir(here)
                g.close()
        git(r, "checkout", "-q", "-B", "tagged", "main")
        git(r, "tag", "-a", "big", "-m", "a long message " + "x" * 300, "HEAD")
        tip, ck = tip_with_limit("refs/tags/big", 100)
        check(tip == git(r, "rev-parse", "HEAD") and ck.unchecked == ["tag object of refs/tags/big: not checked — the object is larger than the limit of 100 bytes"],
              "a tag object over the size limit: `not checked — the object is larger than the limit`, and the commit under it is still found")
        git(r, "tag", "-a", "inner", "-m", WORD, "HEAD")
        git(r, "tag", "-a", "outer", "-m", "a long message " + "x" * 300, "inner")
        tip, ck = tip_with_limit("refs/tags/outer", 250)
        check(tip == git(r, "rev-parse", "HEAD") and len(ck.unchecked) == 1 and [w for _, w in ck.hits] == [WORD],
              "a tag over the limit that points to another tag: the tag under it is read and checked in its turn")
        empty = words_file(tmp, "hook-empty.txt", "# nothing\n")
        try:
            mod.install_words(root, empty, str(tools / "check-internal-words.py"))
            check(False, "an empty list is refused at install")
        except RuntimeError as e:
            check("no words" in str(e) and not (hookdir / "pre-push").read_text(encoding="utf-8").count(mod.IW_BEGIN_MARK),
                  "an empty list is refused at install, no block is written")
        try:
            mod.install_words(root, lst, str(tmp / "nowhere" / "check-internal-words.py"))
            check(False, "a missing script is refused at install")
        except RuntimeError as e:
            check("check-internal-words.py" in str(e), "a missing script is refused at install")
        # the command line: a fake gitleaks on PATH, so nothing is downloaded
        fake = tmp / "fakebin"
        fake.mkdir()
        if os.name == "nt":
            (fake / "gitleaks.cmd").write_text("@exit /b 0\r\n", encoding="ascii")
        else:
            (fake / "gitleaks").write_text("#!/bin/sh\nexit 0\n", encoding="ascii")
            os.chmod(str(fake / "gitleaks"), 0o755)
        env = dict(ENV, PATH=str(fake) + os.pathsep + ENV.get("PATH", ""))

        def cli(*args):
            p = subprocess.run([sys.executable, str(HERE / "install-hooks.py")] + list(args), cwd=str(r), env=env, capture_output=True)
            return p.returncode, p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
        code, out = cli("--internal-words", lst, "--internal-words-script", str(tools / "check-internal-words.py"))
        check(code == 0 and "pre-push" in out and (hookdir / "pre-commit").exists() and mod.IW_BEGIN_MARK in (hookdir / "pre-push").read_text(encoding="utf-8"),
              "the command line: --internal-words installs the pre-push block and the gitleaks pre-commit hook")
        code, out = cli("--internal-words", str(tmp / "absent-list.txt"))
        check(code == 1, "the command line: a missing list is exit 1")
        code, out = cli("--internal-word", lst)
        check(code == 1, "the command line: a misspelled flag is exit 1, not a quiet gitleaks-only install")
        short = words_file(tmp, "hook-short.txt", "ab\n%s\n" % WORD)
        code, out = cli("--internal-words", short, "--internal-words-script", str(tools / "check-internal-words.py"))
        check(code == 0 and "WARNING" in out, "the command line: a word shorter than 3 characters is a warning at install, not a refusal")
        code, out = cli("--remove")
        check(code == 0 and not (hookdir / "pre-commit").exists() and "internal-words" not in (hookdir / "pre-push").read_text(encoding="utf-8"),
              "the command line: --remove takes out both blocks")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main():
    if getattr(sys.stdout, "reconfigure", None):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if not shutil.which("git"):
        print("git not found: nothing can be tested")
        return 1
    got = clean_env({"GIT_DIR": "x", "GIT_WORK_TREE": "x", "GIT_INDEX_FILE": "x", "GIT_COMMON_DIR": "x", "git_object_directory": "x",
                     "INTERNAL_WORDS_ALLOW_UNCHECKED": "1", "PATH": "p"})
    check(got == {"PATH": "p"}, "the tests' environment drops every GIT_* variable of the caller (GIT_DIR, GIT_WORK_TREE, GIT_INDEX_FILE …)")
    drop_git_env()                          # the code loaded in-process and hook_cases use os.environ
    tmp = Path(tempfile.mkdtemp(prefix="iw-test-")).resolve()
    try:
        lst = words_file(tmp, "words.txt", "# invented words for the tests\n%s\n%s\n%s\n" % (WORD, PHRASE, CYR))
        print("fields:")
        repo, base = field_cases(tmp, lst)
        print("ranges:")
        range_cases(tmp, lst)
        print("matching and the list:")
        match_cases(tmp, repo, base)
        print("not checked:")
        unchecked_cases(tmp, lst, repo, base)
        print("--tree:")
        tree_cases(tmp, lst, repo, base)
        print("the place of the script and the list:")
        where_cases(tmp, lst, repo, base)
        shared_code_checks()
        print("the hook:")
        hook_cases(tmp, lst)
    finally:
        rmtree(tmp)
    return summary()


if __name__ == "__main__":
    sys.exit(main())
