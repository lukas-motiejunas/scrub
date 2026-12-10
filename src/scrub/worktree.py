"""`scrub git` without --history: untrack personal/tool paths, keep them on disk, ignore them.

Contract:
  - Only the index changes (`git rm --cached`) plus an appended, staged .gitignore block.
    Files on disk are never deleted. Nothing is committed; the user reviews and commits.
  - A remove_paths rule that hits a protected licence file aborts BEFORE any change (exit 2).
  - Every remove_paths rule goes into .gitignore (new files must be ignored too, not only
    the ones tracked today). Lines follow gitignore(5). When a keep_paths entry sits inside a
    removed directory, `dir/` is written as `dir/**` plus `!keep` lines, because git cannot re-include
    a file whose parent directory is excluded (tests check this with git check-ignore).
"""

from __future__ import annotations

import os
import shlex
from pathlib import Path

from scrub import __version__, audit, gitx, paths
from scrub.config import Config
from scrub.report import Report

MARKER = "# scrub: personal/tool state, untracked by `scrub git` (files stay on disk)"


class ProtectedPathError(Exception):
    pass


def protected_error(plan: paths.Plan) -> ProtectedPathError:
    lines = [f"remove_paths rule {rule!r} matches protected licence file(s): {', '.join(ps)}"
             for rule, ps in plan.protected.items()]
    return ProtectedPathError(
        "; ".join(lines) + ". LICENSE/LICENCE/COPYING/NOTICE/AUTHORS/CREDITS are never removed. "
        "Narrow the rule in scrub.toml. Nothing was changed."
    )


def _covers(rule: paths.Rule, keep: str) -> bool:
    """Would `rule` ignore the keep_paths entry (a file, or anything inside a kept dir)?"""
    probe = keep.rstrip("/") + ("/x" if keep.endswith("/") else "")
    return rule.matches(probe.lstrip("/"))


def gitignore_lines(cfg: Config) -> list[str]:
    """Every remove_paths rule (so new files are ignored too, not only the tracked ones),
    then `!keep` lines for keep_paths a rule would otherwise swallow."""
    rules = [paths.Rule.parse(p) for p in cfg.remove_paths]
    shielded = [k for k in cfg.keep_paths if any(_covers(r, k) for r in rules)]
    out = []
    for r in rules:
        if r.dir_only and any(_covers(r, k) for k in shielded):
            body = r.pattern.rstrip("/")
            out.append(f"{body}/**" if r.anchored else f"**/{body}/**")
        else:
            out.append(r.pattern)
    for keep in shielded:
        out.append(f"!{keep}")
        if keep.endswith("/"):
            out.append(f"!{keep}**")
    return out


def _existing_lines(gitignore: Path) -> set[str]:
    if not gitignore.exists():
        return set()
    return {line.strip() for line in gitignore.read_text("utf-8").splitlines()}


def run_worktree(root: Path, cfg: Config, apply: bool) -> Report:
    plan = audit.plan_paths(cfg, audit.tracked_paths(root))
    if plan.protected:
        raise protected_error(plan)

    gitignore = root / ".gitignore"
    if gitignore.is_symlink() or (gitignore.exists() and not gitignore.is_file()):
        # A cloned repo can ship .gitignore as a symlink to any file; never write through it.
        raise ProtectedPathError(f"{gitignore} is a symlink or not a regular file; refusing "
                                 "to edit it. Nothing was changed.")
    have = _existing_lines(gitignore)
    new_lines = [x for x in gitignore_lines(cfg) if x not in have]
    targets = plan.paths

    r = Report(f"scrub {__version__} git (working tree) | repo {root.name} | config: {cfg.source}",
               dry_run=not apply)
    for rule, ps in plan.removed.items():
        r.changed.append((f"untrack {rule}", f"{len(ps)} path(s), kept on disk"))
        r.changed += [(f"    {p}", "") for p in ps]
    if new_lines:
        r.changed.append((".gitignore", f"+{len(new_lines)} line(s): {', '.join(new_lines)}"))
    for rule, ps in plan.kept.items():
        r.protected.append((f"keep_paths {rule}", f"{len(ps)} path(s) stay tracked (keep_paths wins)"))
    unmatched = [rule for rule in cfg.remove_paths if rule not in plan.removed]
    if unmatched:
        r.protected.append(("no tracked match", ", ".join(unmatched)))

    if not targets and not new_lines:
        r.undo = ["nothing changed"]
        return r
    if not apply:
        r.undo = ["dry run: nothing to undo. Re-run with --apply."]
        return r

    env = dict(os.environ, GIT_LITERAL_PATHSPECS="1")  # a path with * or [ is a literal name
    if targets:
        gitx.run(["rm", "--cached", "-q", "--pathspec-from-file=-", "--pathspec-file-nul"], root,
                 input="\0".join(targets).encode("utf-8", "surrogateescape"), env=env)
    if new_lines:
        text = gitignore.read_text("utf-8") if gitignore.exists() else ""
        if text and not text.endswith("\n"):
            text += "\n"
        if text:
            text += "\n"
        text += MARKER + "\n" + "".join(x + "\n" for x in new_lines)
        gitignore.write_text(text, encoding="utf-8", newline="\n")
        gitx.run(["add", "--", ".gitignore"], root)

    r.lines.append(f"Untracked {len(targets)} path(s); they are still on disk. "
                   "Staged, not committed.")
    r.lines.append("Review with `git status`, then commit, e.g.: "
                   "git commit -m \"Stop tracking personal tool state\"")
    r.undo = [
        "Before committing:  git restore --staged -- .gitignore "
        + " ".join(_q(p) for p in targets),
        f"  then delete the block under '{MARKER[:40]}...' in .gitignore",
        "  (or `git checkout -- .gitignore` if .gitignore was tracked before).",
        "After committing:   git revert HEAD",
    ]
    return r


def _q(p: str) -> str:
    """A path as a git literal pathspec in POSIX-shell quotes (Git Bash, Linux). shlex.quote
    makes any path inert in the shell; :(literal) stops git reading * or [ as a glob."""
    return shlex.quote(f":(literal){p}")
