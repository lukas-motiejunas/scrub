"""Read-only scans shared by `check`, `git`, `git --history` and the pre-push hook.

Messages are read as raw git objects (`git cat-file --batch`), so the bytes we pass to
msgfilter are the bytes filter-repo will pass to the same function.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from scrub import gitx, paths
from scrub.config import Config
from scrub.msgfilter import Cleaner


def read_objects(root: Path, shas: list[str]) -> dict[str, bytes]:
    """{sha: raw object body}. One cat-file process for all of them."""
    if not shas:
        return {}
    data = gitx.run(["cat-file", "--batch"], root, input=("\n".join(shas) + "\n").encode()).stdout
    objs, pos = {}, 0
    while pos < len(data):
        nl = data.index(b"\n", pos)
        header = data[pos:nl].decode().split()
        if header[1] == "missing":
            raise gitx.GitError(f"object {header[0]} is missing")
        size = int(header[2])
        objs[header[0]] = data[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1  # body, then one newline
    return objs


def message_of(raw: bytes) -> bytes:
    """Message part of a raw commit or tag object: everything after the first blank line.
    (A multi-line gpgsig header continues with ' ' lines, never an empty one.)"""
    i = raw.find(b"\n\n")
    return b"" if i == -1 else raw[i + 2:]


@dataclass
class MessageAudit:
    scanned: int = 0
    by_rule: dict[tuple[str, str], list[str]] = field(default_factory=dict)  # (kind, pattern) -> shas
    kept: dict[str, list[str]] = field(default_factory=dict)  # reason -> shas
    examples: dict[str, tuple[bytes, bytes]] = field(default_factory=dict)  # sha -> (before, after)

    @property
    def dirty(self) -> list[str]:
        return list(self.examples)


def audit_messages(root: Path, cleaner: Cleaner, shas: list[str]) -> MessageAudit:
    a = MessageAudit(scanned=len(shas))
    for sha, raw in read_objects(root, shas).items():
        msg = message_of(raw)
        r = cleaner.clean(msg)
        for kind, pattern, _line in r.removed:
            lst = a.by_rule.setdefault((kind, pattern), [])
            if sha not in lst:
                lst.append(sha)
        for reason, _line in r.kept:
            lst = a.kept.setdefault(reason, [])
            if sha not in lst:
                lst.append(sha)
        if r.changed:
            a.examples[sha] = (msg, r.message)
    return a


def rev_list(root: Path, rev_args: list[str]) -> list[str]:
    if not gitx.has_commits(root) and rev_args in (["HEAD"], ["--all"]):
        return []
    return [x for x in gitx.out(["rev-list", *rev_args, "--"], root).split() if x]


def annotated_tags(root: Path) -> list[str]:
    out = gitx.out(["for-each-ref", "--format=%(objectname) %(objecttype)", "refs/tags"], root)
    return [line.split()[0] for line in out.splitlines() if line.endswith(" tag")]


def tracked_paths(root: Path) -> list[str]:
    raw = gitx.run(["ls-files", "-z"], root).stdout.decode("utf-8", "surrogateescape")
    return [p for p in raw.split("\0") if p]


def paths_in_commits(root: Path, rev_args: list[str], added_only: bool) -> list[str]:
    """Paths touched by the commits rev_args selects. added_only: skip deletions, so a commit
    that deletes a personal file (the fix) is not itself a finding."""
    if rev_args == ["--all"] and not gitx.has_commits(root):
        return []
    args = ["log", *rev_args, "--format=", "--name-only", "-z", "--no-renames", "-m"]
    if added_only:
        args.append("--diff-filter=d")
    raw = gitx.run(args + ["--"], root).stdout.decode("utf-8", "surrogateescape")
    return sorted({p.strip("\n") for p in raw.split("\0") if p.strip("\n")})


def plan_paths(cfg: Config, candidates: list[str]) -> paths.Plan:
    return paths.plan(candidates, cfg.remove_paths, cfg.keep_paths)
