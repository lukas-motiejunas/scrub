"""Thin git subprocess helpers. Bytes in, bytes out; callers decode (utf-8, surrogateescape)."""

from __future__ import annotations

import subprocess
from pathlib import Path


class GitError(Exception):
    pass


def run(args: list[str], cwd: Path, input: bytes | None = None, check: bool = True,
        env: dict | None = None) -> subprocess.CompletedProcess:
    try:
        p = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=cwd, input=input,
                           capture_output=True, env=env)
    except FileNotFoundError:
        raise GitError("git is not on PATH") from None
    if check and p.returncode != 0:
        err = p.stderr.decode("utf-8", "replace").strip()
        raise GitError(f"git {' '.join(args)} failed ({p.returncode}): {err}")
    return p


def out(args: list[str], cwd: Path, **kw) -> str:
    return run(args, cwd, **kw).stdout.decode("utf-8", "surrogateescape")


def toplevel(cwd: Path) -> Path | None:
    p = run(["rev-parse", "--show-toplevel"], cwd, check=False)
    if p.returncode != 0:
        return None
    return Path(p.stdout.decode("utf-8").strip())


def git_path(root: Path, name: str) -> Path:
    """Path inside the git dir (handles worktrees and core.hooksPath for 'hooks')."""
    p = Path(out(["rev-parse", "--git-path", name], root).strip())
    return p if p.is_absolute() else root / p


def has_commits(root: Path) -> bool:
    return run(["rev-parse", "--verify", "-q", "HEAD"], root, check=False).returncode == 0
