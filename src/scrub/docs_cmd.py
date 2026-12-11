"""`scrub docs [paths]` and `scrub text -`, plus the report section that `check` and the
hooks share, so a finding reads the same everywhere.

Contract:
  - Dry run by default. `--apply` refuses (exit 2, nothing written) if any file it would
    change has staged or unstaged changes: the diff is then exactly scrub's edit, so
    `git diff` is the review and `git restore` the undo.
  - Only tracked files are edited (untracked text: pipe it through `scrub text -`).
  - `--staged` works on the staged blobs instead (what the pre-commit hook runs).
  - Licence files are cleaned of hidden characters like any text file (owner's rule,
    2026-12-11); they are never deleted, and boilerplate never deletes a protected line.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from scrub import __version__, chars, docs, paths, textfiles
from scrub.config import Config
from scrub.report import Report
from scrub.worktree import _q

DETAIL_LIMIT = 200


class DocsError(Exception):
    pass


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def detail_lines(ts: textfiles.TextScan, limit: int = DETAIL_LIMIT,
                 include_noted: bool = True, would: bool = True) -> list[str]:
    """would=True (the default) wherever nothing has been changed yet."""
    out = []
    verb = "would remove" if would else "removed"
    for r in ts.results:
        for f in r.findings:
            if f.action == "noted" and not include_noted:
                continue
            out.append("  " + f.render(r.path, would=would))
        for pattern, n, line in r.removed:
            out.append(f"  {chars.escape(r.path)}:{n}: boilerplate [{pattern}] {verb}: "
                       f"{chars.escape(line)}")
        for pattern, n, line in r.refused:
            out.append(f"  {chars.escape(r.path)}:{n}: PROTECTED line, boilerplate skipped for "
                       f"this file [{pattern}]: {chars.escape(line)}")
    if len(out) > limit:
        out = out[:limit] + [f"  ... and {len(out) - limit} more (scrub check --json lists all)"]
    return out


def changed_rows(ts: textfiles.TextScan) -> list[tuple[str, str]]:
    """Counts per rule: chars class + action, and boilerplate pattern."""
    by_class: dict[tuple[str, str], Counter] = defaultdict(Counter)
    by_pattern: dict[str, Counter] = defaultdict(Counter)
    for r in ts.results:
        for f in r.counting:
            by_class[(f.cls, f.action)][r.path] += 1
        for pattern, _n_, _l in r.removed:
            by_pattern[pattern][r.path] += 1
    rows = []
    for (cls, action), c in sorted(by_class.items()):
        label = f"chars {cls}" + (" BLOCKING" if cls in chars.BLOCKING else "")
        rows.append((label, f"{_n(sum(c.values()), 'char')} in {_n(len(c), 'file')}, {action}"))
    for pattern, c in by_pattern.items():
        rows.append((pattern, f"{_n(sum(c.values()), 'line')} in {_n(len(c), 'file')}, removed"))
    return rows


def protected_rows(ts: textfiles.TextScan) -> list[tuple[str, str]]:
    rows = []
    noted: dict[str, Counter] = defaultdict(Counter)
    for r in ts.results:
        for pattern, n, _line in r.refused[:1]:
            rows.append((r.path, f"boilerplate skipped: {pattern!r} would delete protected line {n}"))
        for f in r.findings:
            if f.action == "kept":
                rows.append((f"{r.path}:{f.line}:{f.col} {f.codepoint}", f"kept: {f.why}"))
            elif f.action == "noted":
                noted[f.cls][r.path] += 1
        if r.changed and paths.is_protected(r.path):
            rows.append((r.path, "licence file: only hidden characters cleaned; it is never deleted"))
    for cls, c in sorted(noted.items()):
        rows.append((f"noted {cls}", f"{_n(sum(c.values()), 'char')} in {_n(len(c), 'file')}, "
                     "left as is (nbsp/spaces setting, or inside a string literal)"))
    for reason, ps in ts.skipped.items():
        sample = ", ".join(ps[:3]) + (", ..." if len(ps) > 3 else "")
        rows.append((f"skipped: {reason}", f"{_n(len(ps), 'file')} ({sample})"))
    return rows


def scope_line(ts: textfiles.TextScan, label: str) -> str:
    skipped = sum(len(v) for v in ts.skipped.values())
    return f"Scanned {_n(ts.scanned, 'text file')} ({label}); skipped {skipped}."


def run_docs(root: Path, cfg: Config, pathspecs: list[str], cwd: Path, apply: bool,
             staged: bool = False) -> tuple[int, Report]:
    if staged:
        ts = textfiles.scan(root, cfg, "index")
        label = "staged files"
    else:
        ts = textfiles.scan(root, cfg, "worktree", pathspecs, cwd)
        label = "tracked files" + (f" under {' '.join(pathspecs)}" if pathspecs else "")
    targets = ts.changed
    r = Report(f"scrub {__version__} docs | repo {root.name} | chars mode {cfg.chars.mode} | "
               f"config: {cfg.source}", dry_run=not apply)
    r.lines.append(scope_line(ts, label))
    r.lines += detail_lines(ts, would=not apply)
    r.changed = changed_rows(ts)
    r.protected = protected_rows(ts)
    if not targets:
        r.undo = ["nothing to change"]
        return 0, r
    if not apply:
        r.undo = ["dry run: nothing to undo. Re-run with --apply."]
        return 0, r
    if staged:
        left = textfiles.restage(root, targets)
        r.lines.append(f"Re-staged {_n(len(targets), 'file')}.")
        for p in left:
            r.protected.append((p, "working-tree copy differs from the staged one; left as is"))
        r.undo = ["The commit has not happened yet: edit the files and `git add` them again."]
        return 0, r
    dirty = textfiles.modified(root, [t.path for t in targets])
    if dirty:
        raise DocsError(f"{', '.join(dirty)}: must be unmodified (commit or restore them first) "
                        "so that `git diff` shows only scrub's edit. Nothing was changed.")
    for t in targets:
        textfiles.write_atomic(root / t.path, t.after)
    r.lines.append(f"Wrote {_n(len(targets), 'file')}. Not staged, not committed.")
    r.undo = ["Review:  git diff",
              "Undo:    git restore -- " + " ".join(_q(t.path) for t in targets)]
    return 0, r


def run_text(cfg: Config, data: bytes) -> tuple[bytes, Report]:
    """stdin -> stdout: chars (as prose), docs patterns, then the commit-message rules (which
    only touch the trailer block). Raises DocsError for input that is not UTF-8."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise DocsError(f"stdin is not UTF-8 ({e}); nothing was written") from None
    result = chars.scan(text, cfg.chars.policy())
    new, removed, refused = docs.Boilerplate(cfg.docs.patterns).apply(result.text)
    msg = cfg.cleaner().clean(new.encode("utf-8"))
    ts = textfiles.TextScan("stdin", scanned=1)
    fr = textfiles.FileResult("<stdin>", "", data, msg.message, result.findings, removed, refused)
    ts.results.append(fr)
    r = Report(f"scrub {__version__} text | stdin -> stdout | chars mode {cfg.chars.mode} | "
               f"config: {cfg.source}")
    r.lines += detail_lines(ts, would=False)
    r.lines += [f"  <stdin>: message rule [{rule}] removed: {chars.escape(line)}"
                for _kind, rule, line in msg.removed]
    r.changed = changed_rows(ts) + [(rule, "removed") for _k, rule, _l in msg.removed]
    r.protected = protected_rows(ts) + [(reason, "kept (protected in code)")
                                        for reason, _l in msg.kept]
    r.undo = ["stdin is untouched; the input is the undo."]
    return msg.message, r
