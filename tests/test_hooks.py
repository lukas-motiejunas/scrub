"""commit-msg and pre-push hooks: Python launchers in THIS clone's .git/hooks only."""

import subprocess
import sys

import pytest
from conftest import CLAUDE_COMMIT, init_repo

from scrub.cli import main


def install(repo, monkeypatch, capsys, mode=None):
    if mode:
        repo.write_config(f'hook = "{mode}"\n')
    monkeypatch.chdir(repo.root)
    code = main(["hook", "install"])
    out = capsys.readouterr()
    assert code == 0, out.out + out.err
    return out.out


def commit(repo, message, **files):
    for rel, content in files.items():
        repo.write(rel, content)
        repo.git("add", "-f", "--", rel)
    return subprocess.run(["git", "commit", "-q", "--allow-empty", "-F", "-"], cwd=repo.root,
                          input=message.encode(), capture_output=True)


def last_message(repo):
    return repo.git("log", "-1", "--format=%B")


def test_install_writes_both_launchers_into_this_clone_only(repo, monkeypatch, capsys):
    out = install(repo, monkeypatch, capsys)
    for name in ("commit-msg", "pre-push"):
        text = (repo.root / ".git" / "hooks" / name).read_text("utf-8")
        assert text.startswith("#!/usr/bin/env python")
        assert "scrub-hook v1" in text
    assert "scrub hook uninstall" in out


def test_commit_msg_strip_mode_strips_ai_trailer_keeps_human_and_signoff(repo, monkeypatch, capsys):
    install(repo, monkeypatch, capsys)  # default mode: strip
    p = commit(repo, CLAUDE_COMMIT)
    assert p.returncode == 0, p.stderr
    msg = last_message(repo)
    assert "noreply@anthropic.com" not in msg and "Generated with" not in msg
    assert "Co-authored-by: Lukas <lukas@example.com>" in msg
    assert "Signed-off-by: Test Human <human@example.com>" in msg
    assert "We asked Claude to explain the parser" in msg
    assert b"removed" in p.stdout + p.stderr


def test_commit_msg_block_mode_refuses(repo, monkeypatch, capsys):
    repo.commit("Initial\n")
    install(repo, monkeypatch, capsys, mode="block")
    head = repo.git("rev-parse", "HEAD")
    p = commit(repo, CLAUDE_COMMIT)
    assert p.returncode != 0
    assert b"refused" in p.stdout + p.stderr
    assert repo.git("rev-parse", "HEAD") == head
    assert commit(repo, "Clean message\n").returncode == 0


def test_commit_msg_warn_mode_commits_unchanged_and_warns(repo, monkeypatch, capsys):
    install(repo, monkeypatch, capsys, mode="warn")
    p = commit(repo, CLAUDE_COMMIT)
    assert p.returncode == 0
    assert last_message(repo).strip() == CLAUDE_COMMIT.strip()
    assert b"would remove" in p.stdout + p.stderr


def test_commit_msg_off_mode_does_nothing(repo, monkeypatch, capsys):
    install(repo, monkeypatch, capsys, mode="off")
    p = commit(repo, CLAUDE_COMMIT)
    assert p.returncode == 0 and p.stdout + p.stderr == b""
    assert last_message(repo).strip() == CLAUDE_COMMIT.strip()


def test_commit_msg_keeps_the_editor_comment_block_at_the_end(repo, monkeypatch, capsys, tmp_path):
    msg_file = tmp_path / "COMMIT_EDITMSG"
    msg_file.write_bytes(
        b"Subject\n\nBody\n\nCo-Authored-By: Claude <noreply@anthropic.com>\n"
        b"# Please enter the commit message for your changes.\n#\n# On branch main\n"
    )
    monkeypatch.chdir(repo.root)
    assert main(["hook", "run", "commit-msg", str(msg_file)]) == 0
    assert msg_file.read_bytes() == (
        b"Subject\n\nBody\n# Please enter the commit message for your changes.\n#\n# On branch main\n"
    )


def test_pre_push_refuses_on_findings(repo, monkeypatch, capsys, tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    repo.commit("Initial\n")
    repo.commit("Add plan\n", {".superpowers/plan.md": "p\n"})  # path finding
    install(repo, monkeypatch, capsys, mode="off")  # commit-msg off, pre-push still guards
    p = subprocess.run(["git", "push", "-q", str(bare), "main"], cwd=repo.root, capture_output=True)
    assert p.returncode != 0
    assert b".superpowers/" in p.stdout + p.stderr
    assert subprocess.run(["git", "for-each-ref"], cwd=bare, capture_output=True).stdout == b""


def test_pre_push_refuses_a_claude_trailer(repo, monkeypatch, capsys, tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    install(repo, monkeypatch, capsys, mode="off")
    commit(repo, CLAUDE_COMMIT)
    p = subprocess.run(["git", "push", "-q", str(bare), "main"], cwd=repo.root, capture_output=True)
    assert p.returncode != 0
    assert b"Co-Authored-By: Claude*" in p.stdout + p.stderr


def run_pre_push(repo, stdin: bytes):
    hook = repo.root / ".git" / "hooks" / "pre-push"
    return subprocess.run([sys.executable, str(hook), "dest", "dest"], cwd=repo.root, input=stdin,
                          capture_output=True)


def test_pre_push_lets_clean_commits_through(repo, monkeypatch, capsys):
    """Called the way git calls it (stdin lines) but without pushing anywhere."""
    install(repo, monkeypatch, capsys)
    sha = repo.commit("Clean\n", {"a.txt": "a\n"})
    p = run_pre_push(repo, f"refs/heads/main {sha} refs/heads/main {'0' * 40}\n".encode())
    assert p.returncode == 0, p.stdout + p.stderr


def test_pre_push_only_checks_the_new_commits(repo, monkeypatch, capsys):
    old = repo.commit(CLAUDE_COMMIT)  # already on the remote: not this push's problem
    install(repo, monkeypatch, capsys)
    new = repo.commit("Clean\n", {"a.txt": "a\n"})
    p = run_pre_push(repo, f"refs/heads/main {new} refs/heads/main {old}\n".encode())
    assert p.returncode == 0, p.stdout + p.stderr


def test_pre_push_ignores_branch_deletion(repo, monkeypatch, capsys):
    old = repo.commit(CLAUDE_COMMIT)
    install(repo, monkeypatch, capsys)
    p = run_pre_push(repo, f"(delete) {'0' * 40} refs/heads/gone {old}\n".encode())
    assert p.returncode == 0


def test_install_refuses_to_overwrite_a_foreign_hook(repo, monkeypatch, capsys):
    hook = repo.root / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\necho mine\n", encoding="utf-8")
    monkeypatch.chdir(repo.root)
    assert main(["hook", "install"]) == 2
    assert "not installed by scrub" in capsys.readouterr().err
    assert hook.read_text("utf-8") == "#!/bin/sh\necho mine\n"


def test_uninstall_removes_only_our_hooks(repo, monkeypatch, capsys):
    install(repo, monkeypatch, capsys)
    foreign = repo.root / ".git" / "hooks" / "post-commit"
    foreign.write_text("#!/bin/sh\n", encoding="utf-8")
    assert main(["hook", "uninstall"]) == 0
    hooks = repo.root / ".git" / "hooks"
    assert not (hooks / "commit-msg").exists() and not (hooks / "pre-push").exists()
    assert foreign.exists()
    assert commit(repo, CLAUDE_COMMIT).returncode == 0
    assert "noreply@anthropic.com" in last_message(repo)


def test_a_scrub_package_inside_the_repo_cannot_hijack_the_hook(repo, monkeypatch, capsys, tmp_path):
    """Hooks run with cwd = repo root; `python -m scrub` must not import the repo's own scrub/."""
    pwned = tmp_path / "pwned.txt"
    repo.write("scrub/__init__.py", f"open({str(pwned)!r}, 'w').write('x')\n")
    repo.write("scrub/__main__.py", f"open({str(pwned)!r}, 'w').write('x')\n")
    install(repo, monkeypatch, capsys)
    p = commit(repo, CLAUDE_COMMIT, **{"a.txt": "a\n"})
    assert p.returncode == 0, p.stderr
    assert not pwned.exists()
    assert "noreply@anthropic.com" not in last_message(repo)
