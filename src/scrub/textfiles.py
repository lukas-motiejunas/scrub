"""Which tracked files are text, and the ONE pipeline that cleans them: the chars engine on
every text file, then the [docs] boilerplate patterns on the files `include` matches.
`scrub docs`, `scrub check`, the pre-commit and pre-push hooks all call clean_file(), so the
dry run, the check and the hook see the same result.

Where content comes from (Source):
  worktree  tracked files (git ls-files), read from disk; what `scrub docs` edits
  index     staged files (added/copied/modified/renamed), read from their staged blobs
  commit    given paths, read from one commit's tree (pre-push: the commit being pushed)

Text or binary, in this order (git's own rules first):
  1. a symlink (mode 120000) or submodule (160000) is skipped: never read or written through;
  2. `[chars] skip` (gitignore patterns), then the linguist-generated / linguist-vendored
     attributes, skip generated and vendored files;
  3. git attributes: `binary`, `-text` or `-diff` mean binary;
  4. otherwise a NUL byte in the first 8000 bytes means binary (git's buffer_is_binary);
  5. content that is not valid UTF-8 is skipped (ASSUMED: scrub never rewrites a legacy
     encoding it would have to guess), and so is a file over MAX_BYTES.

The blocking classes (bidi controls, stray tag characters: Trojan Source) cannot be skipped
away: a file skipped by rules 2, 3 or 5 is still searched for them (non-UTF-8 decoded with
surrogateescape) and a hit is a finding, though scrub never edits a skipped file. Skip rules
and attributes come from the repo being checked, so they must not open a hole (security
review, 2026-12-11). Only a NUL byte ends the search: random binary data would match a bidi
byte sequence about once per megabyte. ASSUMED residual risk: a text file with a NUL byte in
its first 8000 bytes is never searched.
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from scrub import audit, chars, docs, gitx, paths
from scrub.config import Config

MAX_BYTES = 20 * 1024 * 1024  # ASSUMED: bigger "text" is data, not something to clean by hand
ATTRS = ("binary", "text", "diff", "linguist-generated", "linguist-vendored")
# A fast pre-filter for chars.BLOCKING (the bidi set and the whole tag block).
BLOCKING_RX = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\U000e0000-\U000e007f]")


def blocking_only(path: str, text: str) -> list[chars.Finding]:
    """The blocking findings in text (RGI flag tag sequences excluded), fast when there are none."""
    if not BLOCKING_RX.search(text):
        return []
    return [f for f in chars.scan(text, chars.Policy(mode="off"), path).findings if f.blocking]


@dataclass
class FileResult:
    path: str
    mode: str
    before: bytes
    after: bytes
    findings: list[chars.Finding]
    removed: list[tuple[str, int, str]]  # boilerplate (pattern, line, text)
    refused: list[tuple[str, int, str]]  # boilerplate that would delete a protected line

    @property
    def changed(self) -> bool:
        return self.before != self.after

    @property
    def counting(self) -> list[chars.Finding]:
        return [f for f in self.findings if f.counts]

    @property
    def blocking(self) -> list[chars.Finding]:
        return [f for f in self.findings if f.blocking]

    @property
    def has_findings(self) -> bool:
        return bool(self.counting or self.removed)


@dataclass
class TextScan:
    source: str
    scanned: int = 0
    results: list[FileResult] = field(default_factory=list)  # files with anything to say
    skipped: dict[str, list[str]] = field(default_factory=dict)  # reason -> paths
    blobs: set[str] = field(default_factory=set)  # blob ids looked at (index/commit sources)

    def skip(self, reason: str, path: str) -> None:
        self.skipped.setdefault(reason, []).append(path)

    @property
    def changed(self) -> list[FileResult]:
        return [r for r in self.results if r.changed]

    @property
    def with_findings(self) -> list[FileResult]:
        return [r for r in self.results if r.has_findings]

    @property
    def blocking(self) -> list[tuple[str, chars.Finding]]:
        return [(r.path, f) for r in self.results for f in r.blocking]


def clean_file(cfg: Config, path: str, text: str):
    """(new_text, findings, removed, refused) for one file's text. Pure; no I/O."""
    r = chars.scan(text, cfg.chars.policy(), path=path)
    removed, refused = [], []
    new = r.text
    if cfg.docs.patterns and any(paths.Rule.parse(p).matches(path) for p in cfg.docs.include):
        new, removed, refused = docs.Boilerplate(cfg.docs.patterns).apply(new)
    return new, r.findings, removed, refused


# ---- listing ----

def _parse_ls_files(raw: bytes) -> list[tuple[str, str, str]]:
    """`git ls-files -s -z` -> [(mode, sha, path)] at stage 0 (conflicted paths are skipped)."""
    out = []
    for rec in raw.decode("utf-8", "surrogateescape").split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, sha, stage = meta.split()
        if stage == "0":
            out.append((mode, sha, path))
    return out


def _parse_ls_tree(raw: bytes) -> list[tuple[str, str, str]]:
    out = []
    for rec in raw.decode("utf-8", "surrogateescape").split("\0"):
        if not rec:
            continue
        meta, path = rec.split("\t", 1)
        mode, _type, sha = meta.split()
        out.append((mode, sha, path))
    return out


def list_entries(root: Path, source: str, pathspecs: list[str] | None = None,
                 cwd: Path | None = None, rev: str | None = None,
                 only: set[str] | None = None) -> list[tuple[str, str, str]]:
    if source == "worktree":
        raw = gitx.run(["ls-files", "-s", "-z", "--full-name", "--", *(pathspecs or [])],
                       cwd or root).stdout
        entries = _parse_ls_files(raw)
    elif source == "index":
        entries = _parse_ls_files(gitx.run(["ls-files", "-s", "-z"], root).stdout)
        if gitx.has_commits(root):
            raw = gitx.run(["diff", "--cached", "--name-only", "-z", "--no-renames",
                            "--diff-filter=ACMR"], root).stdout
            staged = {p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p}
            entries = [e for e in entries if e[2] in staged]
    elif source == "commit":
        entries = _parse_ls_tree(gitx.run(["ls-tree", "-r", "-z", rev, "--"], root).stdout)
    else:
        raise ValueError(source)
    if only is not None:
        entries = [e for e in entries if e[2] in only]
    return entries


def _attributes(root: Path, source: str, rev: str | None, paths_: list[str]) -> dict:
    if not paths_:
        return {}
    args = ["check-attr", "-z", "--stdin"]
    if source == "index":
        args.append("--cached")
    elif source == "commit":
        args.append(f"--source={rev}")
    raw = gitx.run(args + list(ATTRS), root,
                   input="\0".join(paths_).encode("utf-8", "surrogateescape")).stdout
    parts = raw.decode("utf-8", "surrogateescape").split("\0")
    out: dict[str, dict[str, str]] = {}
    for k in range(0, len(parts) - 2, 3):
        out.setdefault(parts[k], {})[parts[k + 1]] = parts[k + 2]
    return out


def _is_set(value: str | None) -> bool:
    return value not in (None, "unspecified", "unset", "false")


# ---- the scan ----

def scan(root: Path, cfg: Config, source: str = "worktree", pathspecs: list[str] | None = None,
         cwd: Path | None = None, rev: str | None = None,
         only: set[str] | None = None) -> TextScan:
    ts = TextScan(source)
    entries = list_entries(root, source, pathspecs, cwd, rev, only)
    skip_rules = [paths.Rule.parse(p) for p in cfg.chars.skip]
    candidates = []  # (mode, sha, path, skip reason or None)
    for mode, sha, path in entries:
        if mode == "120000":
            ts.skip("symlink (never written through)", path)
        elif mode == "160000":
            ts.skip("submodule", path)
        else:
            rule = next((r for r in skip_rules if r.matches(path)), None)
            candidates.append((mode, sha, path, f"[chars] skip {rule.pattern}" if rule else None))
    attrs = _attributes(root, source, rev, [c[2] for c in candidates])
    blobs = (audit.read_objects(root, sorted({c[1] for c in candidates}))
             if source != "worktree" else {})
    ts.blobs = set(blobs)
    for mode, sha, path, reason in candidates:
        a = attrs.get(path, {})
        if reason is None:
            if _is_set(a.get("linguist-generated")) or _is_set(a.get("linguist-vendored")):
                reason = "generated/vendored (gitattributes)"
            elif a.get("binary") == "set" or a.get("text") == "unset" or a.get("diff") == "unset":
                reason = "binary (gitattributes)"
        if source == "worktree":
            f = root / path
            if f.is_symlink() or not f.is_file():
                ts.skip("missing on disk or not a regular file", path)
                continue
            data = f.read_bytes()
        else:
            data = blobs[sha]
        if a.get("text") != "set" and b"\0" in data[:8000]:
            ts.skip(reason or "binary (NUL byte)", path)
            continue  # never searched, not even for blocking classes (see the module doc)
        text = None
        if reason is None and len(data) > MAX_BYTES:
            reason = f"larger than {MAX_BYTES // (1024 * 1024)} MB"
        if reason is None:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                reason = "not UTF-8"
        if reason is not None:
            ts.skip(reason, path)
            found = blocking_only(path, data.decode("utf-8", "surrogateescape"))
            if found:  # reported, never edited: before == after
                ts.results.append(FileResult(path, mode, data, data, found, [], []))
            continue
        ts.scanned += 1
        new, findings, removed, refused = clean_file(cfg, path, text)
        if findings or removed or refused:
            ts.results.append(FileResult(path, mode, data, new.encode("utf-8"), findings,
                                         removed, refused))
    return ts


def blocking_in_history(root: Path, rev_args: list[str], seen: set[str]) -> list[FileResult]:
    """Every blob the commits in rev_args add or modify, except `seen`, searched for the
    blocking classes only: a bidi control added and removed again inside one push still
    ships in the pushed history. Reported under 'path (blob <id>, inside the range)'."""
    raw = gitx.run(["log", *rev_args, "--raw", "-z", "--no-renames", "--no-abbrev", "-m",
                    "--format=", "--diff-filter=d", "--"], root).stdout
    tokens = raw.decode("utf-8", "surrogateescape").split("\0")
    wanted: dict[str, str] = {}
    k = 0
    while k < len(tokens) - 1:
        meta = tokens[k].lstrip("\n")
        if meta.startswith(":"):
            _old_mode, new_mode, _old, new, _status = meta[1:].split()
            if new_mode not in ("120000", "160000") and set(new) != {"0"} and new not in seen:
                wanted.setdefault(new, tokens[k + 1])
            k += 2
        else:
            k += 1
    out = []
    for sha, data in audit.read_objects(root, sorted(wanted)).items():
        if b"\0" in data[:8000]:
            continue
        label = f"{wanted[sha]} (blob {sha[:10]}, inside the range)"
        found = blocking_only(label, data.decode("utf-8", "surrogateescape"))
        if found:
            out.append(FileResult(label, "", data, data, found, [], []))
    return out


# ---- writing ----

def write_atomic(path: Path, data: bytes) -> None:
    """Write a temp file next to `path`, copy its permission bits, then rename over it."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".scrub")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, path.stat().st_mode & 0o7777)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def modified(root: Path, paths_: list[str]) -> list[str]:
    """Paths among paths_ with staged or unstaged changes against HEAD."""
    if not paths_:
        return []
    env = dict(os.environ, GIT_LITERAL_PATHSPECS="1")
    raw = gitx.run(["status", "--porcelain=v1", "-z", "--untracked-files=no", "--no-renames",
                    "--", *paths_], root, env=env).stdout
    return [rec[3:] for rec in raw.decode("utf-8", "surrogateescape").split("\0") if rec]


def restage(root: Path, results: list[FileResult]) -> list[str]:
    """Write each result's cleaned content as a new blob into the index (pre-commit strip).
    The working-tree file is updated too, but only when it holds exactly the staged content:
    byte-identical, or identical but for CRLF line ends where the blob has LF (core.autocrlf,
    Git for Windows' default; then the cleaned content is written back with CRLF). Otherwise
    (unstaged edits, another filter) it is left as it is and its path is returned, so the
    caller can say so."""
    left = []
    lines = []
    for r in results:
        sha = gitx.run(["hash-object", "-w", "--no-filters", "--stdin"], root,
                       input=r.after).stdout.decode().strip()
        lines.append(f"{r.mode} {sha}\t{r.path}")
        f = root / r.path
        disk = f.read_bytes() if f.is_file() and not f.is_symlink() else None
        if disk == r.before:
            write_atomic(f, r.after)
        elif (disk is not None and b"\r\n" not in r.before and b"\r\n" in disk
              and disk.replace(b"\r\n", b"\n") == r.before
              and disk.count(b"\r\n") == disk.count(b"\n")):
            write_atomic(f, r.after.replace(b"\n", b"\r\n"))
        else:
            left.append(r.path)
    if lines:
        gitx.run(["update-index", "-z", "--index-info"], root,
                 input=("\0".join(lines) + "\0").encode("utf-8", "surrogateescape"))
    return left
