"""Thin git subprocess helpers. Bytes in, bytes out; callers decode (utf-8, surrogateescape)."""

from __future__ import annotations

import os
import subprocess
from functools import lru_cache
from pathlib import Path


class GitError(Exception):
    pass


def which(name: str) -> str | None:
    """Find an executable on PATH, NEVER in the current directory.
    Windows CreateProcess (what subprocess uses) and shutil.which both look in the current
    directory first unless NoDefaultCurrentDirectoryInExePath is set, and scrub runs inside
    repos other people wrote: a repo shipping git.exe must not get it run (tests prove it).
    Windows: only .exe/.com, which CreateProcess runs without a shell. ASSUMED that is enough
    for every git and py install we support."""
    return _which(name, os.environ.get("PATH", ""))


@lru_cache(maxsize=32)
def _which(name: str, path_env: str) -> str | None:
    exts = [".exe", ".com"] if os.name == "nt" else [""]
    for d in path_env.split(os.pathsep):
        if not d or not os.path.isabs(d):
            continue  # a relative PATH entry is the current directory in disguise
        for ext in exts:
            cand = os.path.join(d, name + ext)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                return cand
    return None


def git_exe() -> str:
    exe = which("git")
    if exe is None:
        raise GitError("git is not on PATH")
    return exe


def run(args: list[str], cwd: Path, input: bytes | None = None, check: bool = True,
        env: dict | None = None) -> subprocess.CompletedProcess:
    p = subprocess.run([git_exe(), "-c", "core.quotepath=off", *args], cwd=cwd, input=input,
                       capture_output=True, env=env)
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
