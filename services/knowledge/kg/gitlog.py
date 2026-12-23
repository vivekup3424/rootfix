"""Commit history: who changed which lines of which files, and the tree at each commit."""

import re
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
SEP = "\x1f"


@dataclass
class FileChange:
    path: str
    old_path: str | None          # None when the file is new
    new_exists: bool
    old_ranges: list[tuple[int, int]] = field(default_factory=list)  # removed lines, parent's numbering
    new_ranges: list[tuple[int, int]] = field(default_factory=list)  # added lines, this commit's numbering
    patch: str = ""               # the file's diff with 3 lines of context, for embedding


@dataclass
class Commit:
    sha: str
    parents: list[str]
    author: str
    ts: str                       # ISO 8601, committer date
    subject: str
    body: str
    files: list[FileChange] = field(default_factory=list)

    @property
    def message(self) -> str:
        return f"{self.subject}\n\n{self.body}".strip()


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def _file_diffs(text: str) -> list[tuple[str | None, str | None, str]]:
    """Split `git show` output into (old path, new path, diff text) per file."""
    out = []
    for block in re.split(r"(?m)^diff --git ", text)[1:]:
        old = re.search(r"(?m)^--- (?:a/(.+)|/dev/null)$", block)
        new = re.search(r"(?m)^\+\+\+ (?:b/(.+)|/dev/null)$", block)
        if old and new:
            out.append((old.group(1), new.group(1), "diff --git " + block))
    return out


def commits(repo: Path) -> list[Commit]:
    """All commits reachable from HEAD, oldest first (first-parent diffs)."""
    repo = Path(repo)
    fmt = SEP.join(["%H", "%P", "%an", "%cI", "%s", "%b"]) + "\x1e"
    out = []
    for rec in git(repo, "log", "--reverse", f"--format={fmt}").split("\x1e"):
        if not rec.strip():
            continue
        sha, parents, author, ts, subject, body = rec.strip("\n").split(SEP)
        c = Commit(sha, parents.split(), author, ts, subject, body.strip())
        show = ["show", "--format=", "--no-color", "--no-renames", "--first-parent", sha]
        readable = {(o, n): text for o, n, text in _file_diffs(git(repo, *show, "--unified=3"))}
        for old, new, text in _file_diffs(git(repo, *show, "--unified=0")):
            fc = FileChange(new or old, old, new is not None, patch=readable.get((old, new), text))
            for line in text.splitlines():
                m = HUNK.match(line)
                if not m:
                    continue
                a, b, c_, d = int(m[1]), int(m[2] or 1), int(m[3]), int(m[4] or 1)
                if b:
                    fc.old_ranges.append((a, a + b - 1))
                if d:
                    fc.new_ranges.append((c_, c_ + d - 1))
            c.files.append(fc)
        out.append(c)
    return out


def checkout(repo: Path, sha: str, dest: Path) -> Path:
    """Materialise the tree of sha under dest (no .git) and return dest."""
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile() as tmp:
        subprocess.run(["git", "archive", "--format=tar", sha], cwd=repo, check=True, stdout=tmp)
        tmp.seek(0)
        with tarfile.open(fileobj=tmp) as tar:
            tar.extractall(dest, filter="data")
    return dest
