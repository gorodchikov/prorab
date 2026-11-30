#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
"""check-internal-words — check everything a push publishes against the project's list of internal words (Prorab).

For an open repository. The list (one word or phrase per line) and this script live in the workspace, never in the
repository: there the list itself would be a leak. The script reads git directly (plumbing commands, no parsing of patch text).

    python check-internal-words.py --words LIST --pre-push REMOTE URL     # called by the pre-push hook; git's lines on stdin
    python check-internal-words.py --words LIST --range A..B              # by hand: the commits of a range
    python check-internal-words.py --words LIST --tree REV                # by hand: every tracked file of a revision
    python check-internal-words.py --words LIST --list-check              # only read the list and print how many words it has

What is checked, for every commit of the range (all parents are walked, so the commits of a merged side branch are in):
  - the commit object: author, committer, message and any other header (the hex ids of tree and parent and the base64 lines
    of a signature are skipped — only of a signature block in git's own format that ends a signed header or a tag message;
    the same marker lines anywhere else are plain text). The gap that is left: a hand-made block of that form at the very end
    of a tag message, or of the value of a `gpgsig`, `gpgsig-sha256` or `mergetag` header of a hand-built commit, hides a line
    made only of base64 characters — a real signature cannot be told from it without the key;
  - the names of the files the commit adds — renames are not detected, so a renamed or copied file counts as added,
    with its name and its whole content;
  - the lines the commit adds: the lines of the new file content that the old content did not have, against the FIRST parent
    (a root commit — against the empty tree);
  - the target of a symlink.
--pre-push also checks the local and the remote name of every ref and, for an annotated tag, the tag object (tagger, message).
--tree checks the names and the whole content of every tracked file of REV, and REV's own commit object: use it before
publishing a new history as one commit.
Objects are read as they are pushed: replace refs (`git replace`) are ignored, as the transfer ignores them.

The range in --pre-push comes from git's lines: an update — the commits the remote's old tip does not reach; a deletion — only
the ref name; a new branch — the commits no ref of refs/remotes/REMOTE/* reaches, but only when REMOTE is a named remote and
the URL git pushes to is that remote's own fetch URL (those refs then describe the repository being pushed to; a note says
they were used). In every other case — a bare URL, a separate push URL, the remote's old tip missing from this clone and no
such refs — the whole history of the ref is checked. After pointing a remote name at another repository (`git remote set-url`)
its remote-tracking refs still describe the old one: run `git fetch --prune REMOTE` before pushing, or check by hand with
--tree (not with --range REMOTE/main..HEAD, which leans on the same refs).

Matching: both sides are Unicode-normalized (NFKC) and case-folded, runs of whitespace become one space, `\\` and `/` are the
same character and a run of them is one separator (`C:\\\\Users` in JSON matches the list's `C:\\Users`); a word matches as a
substring of a line, and a phrase (a list entry with a space) also across one line break — between any two neighbouring lines
that were not neighbours before, new or old.
The list is UTF-8 (a BOM and CRLF are fine); a line starting with `#` is a comment. No list, or a list without words, is an
error: nothing would be checked.

The script and the list must lie outside every working tree of the repository being checked (the main one and the linked
ones; the path as written and after its links are resolved): a commit or a checkout there could replace either. Every run
that checks a repository (--pre-push, --range, --tree) looks at this first; if one of them is inside, nothing is checked —
exit 1, whatever the owner's switch below says. --list-check reads no repository.

Not checked — and therefore a stop, with a list: a binary file (also one that starts with a UTF-16/32 BOM), a file or a
commit text that is not UTF-8 (a text file with a UTF-16/32 BOM is read both by its BOM and as UTF-8), a git-lfs pointer (the
real content is uploaded apart from the push), a submodule (its content is not visible here), a file or a tag object over
32 MiB, a ref that points to a tree or a blob.
Whether to publish those is the owner's decision: INTERNAL_WORDS_ALLOW_UNCHECKED=1 for one push (--allow-unchecked by hand)
turns that list into a warning; the words are still checked.

Exit: 0 — clean; 1 — the push must not go: a word was found, something could not be checked, or the script or the list lies
inside the repository; 2 — the run itself failed
(usage, no list or an empty one, a git error); --help exits with 2 as well: 0 means "clean". The findings — the place of every
hit and the word — go to the terminal only (stderr); the script writes no files. On stdout: the answer of --list-check, and
after a --pre-push run that passed the one line the hook waits for (a script that was cut short prints no such line).
Standard library only, Python 3.8+.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from typing import Callable, Dict, List, Optional, Set, Tuple

MAX_BLOB = 32 * 1024 * 1024     # a bigger file is not read: "not checked"
MAX_SHOWN = 50                  # hits and unchecked items printed; the totals are always printed
SHORT_WORD = 3                  # a shorter word matches inside other words: a warning in --list-check
ALLOW_ENV = "INTERNAL_WORDS_ALLOW_UNCHECKED"
PASSED = "internal-words: pre-push check passed"       # the hook block of install-hooks.py waits for this line on stdout
_SIG = r"(PGP SIGNATURE|PGP MESSAGE|SSH SIGNATURE|SIGNED MESSAGE)"       # the signature formats git itself knows (PGP, SSH, X.509)
_SIG_BEGIN = re.compile(r"-----BEGIN %s-----$" % _SIG)
_SIG_END = re.compile(r"-----END %s-----$" % _SIG)
_SEPS = re.compile(r"/{2,}")
_BASE64 = re.compile(r"[A-Za-z0-9+/=]+$")
_HEX = re.compile(r"[0-9a-f]{40,64}$")
_SIGNED_HEADERS = ("gpgsig", "gpgsig-sha256", "mergetag")
_BOMS = ((b"\xff\xfe\x00\x00", "utf-32"), (b"\x00\x00\xfe\xff", "utf-32"), (b"\xff\xfe", "utf-16"), (b"\xfe\xff", "utf-16"))
_LFS = b"version https://git-lfs.github.com/spec/"


class Fail(Exception):
    """The run itself failed: exit 2."""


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


def where_problem(git: "Git", script: str, lst: str) -> Optional[str]:
    """Why nothing may be checked here: this script or the word list lies inside a working tree of the repository being
    checked (a commit or a checkout there could replace either — a stub that prints the passed line would do); None if not.
    When git answers neither call — missing, or refusing for every reason at once — the place is simply not known: that is
    a "not checked" of its own, never a quiet pass. A half-answer is not a pass either: `rev-parse` failing alone is a
    bare repository (only the linked trees matter then), but `worktree list` failing leaves the linked trees unknown."""
    answered = False
    try:
        top = git.run("rev-parse", "--show-toplevel").decode("utf-8", "replace").strip()
        answered = True
    except Fail:
        top = ""                                    # a bare repository: only its linked trees, if it has any
    try:
        listed = git.run("worktree", "list", "--porcelain").decode("utf-8", "replace")
        answered = True
    except Fail:
        listed = None                               # type: ignore[assignment]
    if not answered:
        return ("git did not answer a single call (rev-parse --show-toplevel and worktree list both failed) — the place "
                "of this script and of the word list was not checked")
    if listed is None:
        return ("git worktree list did not answer — the repository's linked trees are not known: the place of this "
                "script and of the word list was not checked")
    trees = _work_trees(top, listed)
    for what, path, home in (("this script", script, "<workspace>/tools/"), ("the word list", lst, "<workspace>/agents/")):
        tree = next((t for t in trees if _inside(path, t)), None)
        if tree:
            return ("%s %s lies inside a working tree of the repository being checked (%s): a commit or a checkout there could "
                    "replace it. Move it out of the repository, to %s, and set the hook up again (python <path to "
                    "install-hooks.py> --internal-words <list>)" % (what, os.path.abspath(path), tree, home))
    return None


def norm(s: str) -> str:
    """The form both sides are compared in."""
    s = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", s).casefold())
    # `\\` and `/` are one character, and a run of them one separator: a path escaped for JSON still matches
    return " ".join(_SEPS.sub("/", s.replace("\\", "/")).split())


def limit_text() -> str:
    return "%d MiB" % (MAX_BLOB >> 20) if MAX_BLOB >= (1 << 20) else "%d bytes" % MAX_BLOB


def is_zero(sha: str) -> bool:
    return bool(sha) and set(sha) == {"0"}


def lines_of(text: str) -> List[str]:
    """Lines split only at \\n (a trailing \\r is dropped): the numbers match what an editor shows."""
    return [ln[:-1] if ln.endswith("\r") else ln for ln in text.split("\n")]


def show(s: str) -> str:
    """A name or a word for the terminal: control characters are shown as codes, not sent to it."""
    return "".join(c if c.isprintable() else "\\x%02x" % ord(c) for c in s)


def views(data: bytes) -> Tuple[Optional[List[str]], str]:
    """(the texts to search in a file's bytes, '') or (None, why the bytes cannot be checked). A file with a UTF-16/32 BOM is
    read by its BOM and as UTF-8 as well: a stray BOM in front of ordinary text must not hide that text."""
    if data.startswith(_LFS):
        return None, "a git-lfs pointer (the real content is uploaded apart from the push and is not visible here)"
    for bom, codec in _BOMS:
        if data.startswith(bom):
            try:
                text = data.decode(codec)
            except UnicodeDecodeError:
                return None, "a binary file"
            if "\0" in text:                        # no text has a NUL character, with a BOM or without
                return None, "a binary file"
            return [text, data.decode("utf-8", "replace")], ""
    if b"\0" in data:
        return None, "a binary file"
    try:
        return [data.decode("utf-8-sig")], ""
    except UnicodeDecodeError:
        return None, "not UTF-8 text"


class Words:
    def __init__(self, path: str):
        try:
            with open(path, "rb") as fh:
                raw = fh.read()
        except OSError as e:
            raise Fail("cannot read the word list %s: %s" % (path, e.strerror or e))
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise Fail("the word list %s is not UTF-8 text — save it as UTF-8" % path)
        self.items: List[Tuple[str, str]] = []      # (as written, normalized)
        self.short: List[int] = []                  # line numbers of the words shorter than SHORT_WORD
        seen: Set[str] = set()
        for i, ln in enumerate(text.splitlines(), 1):
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            n = norm(s)
            if not n or n in seen:
                continue
            seen.add(n)
            self.items.append((s, n))
            if len(n) < SHORT_WORD:
                self.short.append(i)
        if not self.items:
            raise Fail("the word list %s has no words — nothing would be checked" % path)
        self.phrases = [(o, n) for o, n in self.items if " " in n]
        self._rx = re.compile("|".join(re.escape(n) for _, n in self.items))

    def find_n(self, t: str) -> List[str]:
        """The words (as written in the list) that occur in an already normalized text."""
        if not t or not self._rx.search(t):
            return []
        return [o for o, n in self.items if n in t]

    def find(self, text: str) -> List[str]:
        return [] if not text or text.isspace() else self.find_n(norm(text))


class Git:
    def __init__(self) -> None:
        self._batch: Optional[subprocess.Popen] = None
        # what is pushed is the real object, not its replacement: read the same thing
        self._env: Dict[str, str] = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1")

    def run(self, *args: str, data: Optional[bytes] = None) -> bytes:
        try:
            r = subprocess.run(["git"] + list(args), input=data, capture_output=True, env=self._env)
        except OSError as e:
            raise Fail("cannot run git: %s" % e)
        if r.returncode:
            raise Fail("git %s failed: %s" % (args[0], r.stderr.decode("utf-8", "replace").strip()[:300]))
        return r.stdout

    def ok(self, *args: str) -> bool:
        try:
            return subprocess.run(["git"] + list(args), capture_output=True, env=self._env).returncode == 0
        except OSError as e:
            raise Fail("cannot run git: %s" % e)

    def _read(self, n: int, keep: int) -> bytes:
        """Read n bytes of the answer and return the first `keep` of them."""
        out, kept = [], 0
        while n > 0:
            chunk = self._batch.stdout.read(min(n, 1 << 20))       # type: ignore[union-attr]
            if not chunk:
                raise Fail("git cat-file stopped answering")
            n -= len(chunk)
            if kept < keep:
                out.append(chunk[:keep - kept])
                kept += len(out[-1])
        return b"".join(out)

    def obj(self, sha: str) -> Tuple[str, Optional[bytes], bytes]:
        """(type, content, start): ('missing', None, b'') when the object is not in this clone; content is None when the object
        is over MAX_BLOB — then `start` holds its first bytes (enough for the `object` line of a tag)."""
        if not re.fullmatch(r"[0-9a-f]{40,64}", sha):
            raise Fail("not an object id: %r" % sha[:80])
        try:
            if self._batch is None:
                self._batch = subprocess.Popen(["git", "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                               env=self._env)
            self._batch.stdin.write(sha.encode("ascii") + b"\n")    # type: ignore[union-attr]
            self._batch.stdin.flush()                               # type: ignore[union-attr]
            head = self._batch.stdout.readline().split()            # type: ignore[union-attr]
        except OSError as e:
            raise Fail("cannot run git cat-file: %s" % e)
        if len(head) == 2 and head[1] == b"missing":
            return "missing", None, b""
        if len(head) != 3:
            raise Fail("unexpected answer of git cat-file for %s" % sha[:12])
        typ, size = head[1].decode("ascii", "replace"), int(head[2])
        data = self._read(size, size if size <= MAX_BLOB else 256)
        self._read(1, 0)
        return typ, (data if size <= MAX_BLOB else None), data[:256]

    def close(self) -> None:
        if self._batch is not None:
            try:
                self._batch.stdin.close()                           # type: ignore[union-attr]
                self._batch.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                self._batch.kill()
            self._batch = None


def signature_lines(ls: List[str]) -> Set[int]:
    """The indexes of the lines of a signature block that ENDS the text, in one of git's formats (-----BEGIN PGP SIGNATURE-----
    … -----END PGP SIGNATURE-----, SSH and X.509 alike): its two markers and the blank or base64 lines between them — they are
    not text, and random base64 would match short words. Any other line inside the block is still checked, and the same
    markers anywhere but at the end are plain text: git puts a signature only at the end."""
    end = len(ls) - 1
    while end >= 0 and not ls[end].strip():
        end -= 1
    m = _SIG_END.match(ls[end].strip()) if end >= 0 else None
    if not m:
        return set()
    begin = end - 1
    while begin >= 0:
        s = ls[begin].strip()
        b = _SIG_BEGIN.match(s)
        if b:
            if b.group(1) != m.group(1):
                return set()
            break
        if _SIG_END.match(s):
            return set()
        begin -= 1
    if begin < 0:
        return set()
    return {begin, end} | {k for k in range(begin + 1, end) if not ls[k].strip() or _BASE64.match(ls[k].strip())}


class Checker:
    def __init__(self, words: Words, git: Git):
        self.words, self.git = words, git
        self.hits: List[Tuple[str, str]] = []       # (where, word)
        self._hit_set: Set[Tuple[str, str]] = set()
        self.unchecked: List[str] = []
        self.notes: List[str] = []
        self.commits_seen: Set[str] = set()
        self.files_seen: Set[Tuple[str, str, str]] = set()
        self.n_commits = self.n_files = self.n_names = 0

    def hit(self, where: str, word: str) -> None:
        if (where, word) not in self._hit_set:
            self._hit_set.add((where, word))
            self.hits.append((where, word))

    def text(self, where: str, s: str) -> None:
        for w in self.words.find(s):
            self.hit(where, w)

    def name(self, where: str, s: str) -> None:
        self.n_names += 1
        self.text(where, s)

    def scan(self, where_of: Callable[[str], str], ls: List[str], had: Optional[Set[str]] = None,
             had_pairs: Optional[Set[Tuple[str, str]]] = None) -> None:
        """Every line of `ls` that `had` does not hold (all of them when had is None): each on its own, and — for the phrases
        of the list — together with the next line, so that a phrase wrapped over a line break is found too. A pair of lines is
        looked at when one of them is new or the two were not neighbours before (`had_pairs`): deleting the line between two
        old lines, or moving them together, makes a new place for a phrase."""
        fresh = [bool(ln) and (had is None or ln not in had) for ln in ls]
        cache: Dict[int, str] = {}

        def n(i: int) -> str:
            if i not in cache:
                cache[i] = norm(ls[i])
            return cache[i]
        for i in range(len(ls)):
            if fresh[i]:
                for w in self.words.find_n(n(i)):
                    self.hit(where_of(str(i + 1)), w)
            if self.words.phrases and i + 1 < len(ls) and ls[i] and ls[i + 1] and (
                    fresh[i] or fresh[i + 1] or had_pairs is None or (ls[i], ls[i + 1]) not in had_pairs):
                a, b = n(i), n(i + 1)
                both = a + " " + b
                for o, p in self.words.phrases:
                    if p in both and p not in a and p not in b:
                        self.hit(where_of("%d-%d" % (i + 1, i + 2)), o)

    def object_text(self, where: str, data: bytes, tag: bool) -> None:
        """A commit or a tag object: every header and the message. Skipped: the hex ids (tree, parent; object in a tag) and
        the base64 lines of a signature — in the signed headers, and in the body of a tag, where git keeps the signature."""
        head_b = data.split(b"\n\n", 1)[0]
        m = re.search(rb"(?m)^encoding ([^\n]+)$", head_b)
        enc = m.group(1).decode("ascii", "replace").strip() if m else "utf-8"
        try:
            text = data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            self.unchecked.append("%s: its text is not valid %s" % (where, enc))
            return
        head, _, body = text.partition("\n\n")
        headers: List[Tuple[str, List[str]]] = []
        for ln in head.split("\n"):
            if ln.startswith(" ") and headers:
                headers[-1][1].append(ln[1:])       # a continuation line of the previous header
            else:
                name, _, value = ln.partition(" ")
                headers.append((name, [value]))
        for name, values in headers:
            skip = signature_lines(values) if name in _SIGNED_HEADERS else set()
            for k, value in enumerate(values):
                if k in skip:
                    continue
                if (name in ("tree", "parent") or (tag and name == "object")) and _HEX.match(value.strip()):
                    continue
                self.text("%s, %s" % (where, name), value)
        ls = body.split("\n")
        if tag:                                     # git keeps a tag's signature at the end of its message
            skip = signature_lines(ls)
            ls = ["" if k in skip else ln for k, ln in enumerate(ls)]
        self.scan(lambda k: "%s, message line %s" % (where, k), ls)

    def file(self, where: str, path: str, mode: str, new: str, old: Optional[str]) -> None:
        """The lines of the file's new content that the old content (if any) did not have."""
        key = (path, new, old or "")
        if key in self.files_seen:                  # the same change seen again through a merge
            return
        self.files_seen.add(key)
        if mode == "160000":
            self.unchecked.append("%s, %s: a submodule (its content is not visible here)" % (where, path))
            return
        typ, data, _ = self.git.obj(new)
        if data is None:
            self.unchecked.append("%s, %s: %s" % (where, path, "the object is not in this clone" if typ == "missing"
                                                  else "larger than %s" % limit_text()))
            return
        texts, why = views(data)
        if texts is None:
            self.unchecked.append("%s, %s: %s" % (where, path, why))
            return
        self.n_files += 1
        if mode == "120000":
            self.text("%s, %s (symlink target)" % (where, path), texts[0])
            return
        had: Set[str] = set()
        had_pairs: Set[Tuple[str, str]] = set()
        if old and not is_zero(old):
            _, old_data, _ = self.git.obj(old)
            for t in (views(old_data)[0] if old_data is not None else None) or []:
                old_lines = lines_of(t)
                had.update(old_lines)
                if self.words.phrases:
                    had_pairs.update(zip(old_lines, old_lines[1:]))
        for t in texts:
            self.scan(lambda k: "%s, %s:%s" % (where, path, k), lines_of(t), had, had_pairs)

    def path(self, where: str, raw: bytes) -> str:
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            shown = raw.decode("utf-8", "replace")
            self.unchecked.append("%s, %s: the file name is not UTF-8" % (where, shown))
            return shown

    def commits(self, revs: List[str]) -> None:
        """Every commit `git rev-list <revs>` gives, oldest first."""
        out = self.git.run("rev-list", "--reverse", "--topo-order", "--parents", *revs, "--").decode("ascii", "replace")
        todo: List[Tuple[str, Optional[str]]] = []
        for ln in out.splitlines():
            ids = ln.split()
            if ids and ids[0] not in self.commits_seen:
                self.commits_seen.add(ids[0])
                todo.append((ids[0], ids[1] if len(ids) > 1 else None))
        if not todo:
            return
        for sha, _ in todo:
            typ, data, _ = self.git.obj(sha)
            if data is None:
                raise Fail("cannot read commit %s" % sha[:12])
            self.n_commits += 1
            self.object_text("commit %s" % sha[:7], data, tag=False)
        # "<commit> <first parent>" per line: the diff against the first parent, whatever the git version; a root commit alone
        feed = "".join("%s %s\n" % (s, p) if p else "%s\n" % s for s, p in todo).encode("ascii")
        raw = self.git.run("diff-tree", "--stdin", "-r", "--root", "--no-renames", "--ignore-submodules=none", "--raw", "-z",
                           data=feed)
        toks = raw.split(b"\0")
        cur, i = "", 0
        while i < len(toks):
            tok = toks[i]
            i += 1
            if not tok:
                continue
            if not tok.startswith(b":"):
                cur = tok.decode("ascii", "replace").strip()[:7]
                continue
            meta = tok.decode("ascii", "replace").split()
            if len(meta) != 5 or i >= len(toks):
                raise Fail("unexpected answer of git diff-tree")
            where = "commit %s" % cur
            path = self.path(where, toks[i])
            i += 1
            mode, old, new, status = meta[1], meta[2], meta[3], meta[4]
            if status.startswith("D"):
                continue
            added = status.startswith("A")
            if added:
                self.name("%s, file name %s" % (where, path), path)
            self.file(where, path, mode, new, None if added else old)

    def tip(self, ref: str, sha: str) -> Optional[str]:
        """The commit a pushed ref points to; the tag objects on the way are checked."""
        for _ in range(10):
            typ, data, start = self.git.obj(sha)
            if typ == "commit":
                return sha
            if typ == "tag" and data is not None:
                self.object_text("tag object of %s" % ref, data, tag=True)
                m = re.match(rb"object ([0-9a-f]{40,64})\n", data)
                if not m:
                    break
                sha = m.group(1).decode("ascii")
                continue
            if typ == "tag":                        # over MAX_BLOB: its text is not read, what it points to still is
                self.unchecked.append("tag object of %s: not checked — the object is larger than the limit of %s"
                                      % (ref, limit_text()))
                m = re.match(rb"object ([0-9a-f]{40,64})\n", start)     # one level down: a tag under it is read in its turn
                if not m:
                    break
                sha = m.group(1).decode("ascii")
                continue
            if typ == "missing":
                raise Fail("%s: object %s is not in this clone" % (ref, sha[:12]))
            self.unchecked.append("%s: points to a %s, not to a commit" % (ref, typ))
            return None
        raise Fail("%s: cannot follow the tag object %s" % (ref, sha[:12]))

    def tracking(self, remote: str, url: str) -> bool:
        """May refs/remotes/<remote>/* stand for "already published"? Only when they describe the repository being pushed to:
        a named remote whose fetch URL is the URL git pushes to (no separate push URL, no bare URL)."""
        if not remote or remote.startswith("-") or not url:
            return False
        if not self.git.ok("config", "--get", "remote.%s.url" % remote):
            return False
        try:
            fetch = self.git.run("remote", "get-url", remote).decode("utf-8", "replace").strip()
        except Fail:
            return False
        return fetch == url

    def pre_push(self, remote: str, url: str, stdin: str) -> None:
        tracking = self.tracking(remote, url)
        for ln in stdin.split("\n"):
            ln = ln.rstrip("\r")
            if not ln.strip():
                continue
            parts = ln.split(" ")                   # git's own separators only: a ref name may hold other blank characters
            if len(parts) != 4:
                raise Fail("unexpected line from git on stdin (4 fields expected): %r" % ln[:120])
            lref, lsha, rref, rsha = parts
            self.name("ref name %s (on the remote)" % rref, rref)
            if is_zero(lsha):                       # a deletion publishes only the name
                continue
            if lref != rref:
                self.name("ref name %s (local)" % lref, lref)
            tip = self.tip(lref, lsha)
            if tip is None:
                continue
            if not is_zero(rsha) and self.git.obj(rsha)[0] != "missing":
                revs = [tip, "^" + rsha]
            elif tracking:
                why = "is new on the remote" if is_zero(rsha) else "has a remote tip %s that is not in this clone" % rsha[:7]
                self.notes.append("%s %s: the commits that refs/remotes/%s/* reach are taken as already published — if this "
                                  "remote name was pointed at another repository, run `git fetch --prune %s` first or check "
                                  "by hand with --tree" % (rref, why, remote, remote))
                revs = [tip, "--not", "--remotes=" + remote]
            else:
                self.notes.append("%s: nothing here says what the repository being pushed to already has (a bare URL, a "
                                  "separate push URL, or no such remote) — checking the whole history" % rref)
                revs = [tip]
            self.commits(revs)

    def tree(self, rev: str) -> None:
        sha = self.git.run("rev-parse", "--verify", "--quiet", rev + "^{commit}").decode("ascii", "replace").strip()
        typ, data, _ = self.git.obj(sha)
        if data is None:
            raise Fail("cannot read commit %s" % sha[:12])
        where = "tree %s" % sha[:7]
        self.n_commits += 1
        self.object_text("commit %s" % sha[:7], data, tag=False)
        for ent in self.git.run("ls-tree", "-r", "-z", "--full-tree", sha).split(b"\0"):
            if not ent:
                continue
            meta, _, raw_path = ent.partition(b"\t")
            fields = meta.decode("ascii", "replace").split()
            if len(fields) != 3:
                raise Fail("unexpected answer of git ls-tree")
            path = self.path(where, raw_path)
            self.name("%s, file name %s" % (where, path), path)
            self.file(where, path, fields[0], fields[2], None)


def report(ck: Checker, n_words: int, allow: bool) -> int:
    err = sys.stderr
    for n in ck.notes:
        print("internal-words: note — %s" % show(n), file=err)
    if ck.unchecked:
        print("internal-words: NOT CHECKED — %d item(s) this script cannot read:" % len(ck.unchecked), file=err)
        for u in ck.unchecked[:MAX_SHOWN]:
            print("  %s" % show(u), file=err)
        if len(ck.unchecked) > MAX_SHOWN:
            print("  … and %d more" % (len(ck.unchecked) - MAX_SHOWN), file=err)
    if ck.hits:
        print("internal-words: FOUND — %d hit(s):" % len(ck.hits), file=err)
        for where, word in ck.hits[:MAX_SHOWN]:
            print('  %s: "%s"' % (show(where), show(word)), file=err)
        if len(ck.hits) > MAX_SHOWN:
            print("  … and %d more" % (len(ck.hits) - MAX_SHOWN), file=err)
        print("internal-words: the push must not go: rewrite the branch (a word added and later removed is still in the history).",
              file=err)
        return 1
    done = "%d commit(s), %d file version(s), %d name(s); %d word(s) in the list" % (ck.n_commits, ck.n_files, ck.n_names, n_words)
    if ck.unchecked and not allow:
        print("internal-words: no word found in what could be read (%s), but the items above were not checked. Whether to publish "
              "them is the owner's decision: %s=1 for one push (--allow-unchecked by hand); an agent reports NEEDS DECISION."
              % (done, ALLOW_ENV), file=err)
        return 1
    tail = " — %d item(s) NOT checked, allowed by the owner's switch" % len(ck.unchecked) if ck.unchecked else ""
    print("internal-words: clean — %s%s" % (done, tail), file=err)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="check-internal-words", allow_abbrev=False, add_help=False,
                                 description="Check what a push publishes against the list of internal words (Prorab).")
    ap.add_argument("-h", "--help", action="store_true", help="show this help and exit with 2 (0 means clean)")
    ap.add_argument("--words", metavar="LIST", help="the list of internal words (required)")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--pre-push", dest="pre_push", nargs="+", metavar="ARG",
                      help="the pre-push hook's two arguments, the remote's name and URL; git's lines are read from stdin")
    mode.add_argument("--range", dest="range", metavar="A..B", help="check the commits of a range")
    mode.add_argument("--tree", metavar="REV", help="check every tracked file of a revision and its commit object")
    mode.add_argument("--list-check", dest="list_check", action="store_true", help="only read the list")
    ap.add_argument("--allow-unchecked", dest="allow", action="store_true",
                    help="the owner's decision: what cannot be read is a warning, not a stop (the same as %s=1)" % ALLOW_ENV)
    return ap


def main(argv: List[str]) -> int:
    for s in (sys.stdout, sys.stderr):              # a word or a path the console cannot show must not end in a traceback
        if getattr(s, "reconfigure", None):
            s.reconfigure(errors="backslashreplace")
    ap = build_parser()
    args = ap.parse_args(argv)
    if args.help:
        ap.print_help()
        return 2
    if not args.words:
        ap.error("--words LIST is required")
    if not (args.pre_push or args.range or args.tree or args.list_check):
        ap.error("one of --pre-push, --range, --tree, --list-check is required")
    if args.pre_push and len(args.pre_push) > 2:
        ap.error("--pre-push takes the remote's name and its URL")
    for v in (args.range, args.tree):
        if v is not None and (not v.strip() or v.startswith("-")):
            ap.error("bad revision: %r" % v)
    git = Git()
    try:
        problem = None if args.list_check else where_problem(git, __file__, args.words)
        if problem:                                 # before the list is read: a copy inside the repository may be anything
            print("internal-words: NOT CHECKED — %s. Nothing was checked: the push must not go." % show(problem), file=sys.stderr)
            return 1
        words = Words(args.words)
        if args.list_check:
            print("internal-words: the list has %d word(s)" % len(words.items))
            if words.short:
                print("internal-words: WARNING — %d word(s) shorter than %d characters (list line %s): such a word matches inside "
                      "other words and gives false hits" % (len(words.short), SHORT_WORD, ", ".join(map(str, words.short[:20]))))
            return 0
        ck = Checker(words, git)
        if args.pre_push:
            ck.pre_push(args.pre_push[0], args.pre_push[1] if len(args.pre_push) > 1 else "",
                        sys.stdin.buffer.read().decode("utf-8", "replace"))
        elif args.range:
            ck.commits([args.range])
        else:
            ck.tree(args.tree)
        code = report(ck, len(words.items), args.allow or os.environ.get(ALLOW_ENV) == "1")
        if code == 0 and args.pre_push:
            sys.stdout.write(PASSED + "\n")         # the hook lets the push go only on this line: a cut-short script prints none
            sys.stdout.flush()
        return code
    except Fail as e:
        print("internal-words: ERROR — %s. Nothing was checked: the push must not go." % show(str(e)), file=sys.stderr)
        return 2
    except Exception as e:                          # a bug here must not look like "a word was found" or, worse, like a pass
        print("internal-words: ERROR — unexpected: %r. Nothing was checked: the push must not go." % (e,), file=sys.stderr)
        return 2
    finally:
        git.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
