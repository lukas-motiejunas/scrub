"""Every test runs against throwaway repos under pytest's tmp dir, with git's global and system
config switched off and HOME pointed into tmp, so nothing here can touch a real repo or ~/."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

NAME = "Test Human"
EMAIL = "human@example.com"


@pytest.fixture(autouse=True)
def isolated_git(tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")
    empty = home / "empty.gitconfig"
    empty.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        monkeypatch.delenv(var, raising=False)
    return home


class Repo:
    def __init__(self, root: Path):
        self.root = root

    def git(self, *args: str, check: bool = True, input: bytes | None = None) -> str:
        p = subprocess.run(
            ["git", *args], cwd=self.root, input=input, capture_output=True, check=False
        )
        if check and p.returncode != 0:
            raise AssertionError(
                f"git {' '.join(args)} failed ({p.returncode}):\n"
                + p.stdout.decode("utf-8", "replace") + p.stderr.decode("utf-8", "replace")
            )
        return p.stdout.decode("utf-8", "replace")

    def write(self, rel: str, content: str = "x\n") -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
        return path

    def commit(self, message: str, files: dict[str, str] | None = None) -> str:
        for rel, content in (files or {}).items():
            self.write(rel, content)
            self.git("add", "-f", "--", rel)
        self.git("commit", "-q", "--allow-empty", "-F", "-", input=message.encode("utf-8"))
        return self.git("rev-parse", "HEAD").strip()

    def messages(self, rev: str = "--all") -> list[str]:
        out = self.git("log", rev, "-z", "--format=%B")
        return [m for m in out.split("\0") if m]

    def all_paths(self) -> set[str]:
        out = self.git("log", "--all", "--name-only", "--format=", "--no-renames")
        return {line for line in out.splitlines() if line}

    def write_config(self, text: str) -> None:
        self.write("scrub.toml", text)


def init_repo(path: Path, name: str = "demo") -> Repo:
    root = path / name
    root.mkdir(parents=True)
    r = Repo(root)
    r.git("init", "-q", "-b", "main")
    r.git("config", "user.name", NAME)
    r.git("config", "user.email", EMAIL)
    r.git("config", "commit.gpgsign", "false")
    return r


@pytest.fixture
def repo(tmp_path) -> Repo:
    return init_repo(tmp_path)


CLAUDE_COMMIT = (
    "Add order sync\n"
    "\n"
    "We asked Claude to explain the parser; this prose must survive.\n"
    "\n"
    "\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)\n"
    "\n"
    "Co-authored-by: Lukas <lukas@example.com>\n"
    "Signed-off-by: Test Human <human@example.com>\n"
    "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
)
