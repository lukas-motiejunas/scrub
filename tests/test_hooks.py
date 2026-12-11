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


def test_install_writes_all_three_launchers_into_this_clone_only(repo, monkeypatch, capsys):
    out = install(repo, monkeypatch, capsys)
    for name in ("commit-msg", "pre-commit", "pre-push"):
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
    assert not any((hooks / h).exists() for h in ("commit-msg", "pre-commit", "pre-push"))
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


# ---- pre-commit: every staged text file ----

def staged_blob(repo, path):
    return repo.git("show", f":{path}")


def committed(repo, path):
    return repo.git("show", f"HEAD:{path}")


def test_pre_commit_refuses_a_bidi_control_in_a_staged_markdown_file(repo, monkeypatch, capsys):
    repo.commit("Initial\n")
    install(repo, monkeypatch, capsys)  # default docs.hook = strip: bidi still refuses
    head = repo.git("rev-parse", "HEAD")
    p = commit(repo, "Add notes\n", **{"notes.md": "Access: user\u202e \u2066admin\u2069\n"})
    assert p.returncode != 0
    err = (p.stdout + p.stderr).decode("utf-8", "replace")
    assert "U+202E" in err and "BLOCKING" in err and "refused" in err
    assert "would remove" in err and "] removed" not in err
    assert "\u202e" not in err
    assert repo.git("rev-parse", "HEAD") == head


def test_pre_commit_refuses_tag_characters_in_code_even_with_chars_mode_off(repo, monkeypatch, capsys):
    repo.write_config('[chars]\nmode = "off"\n')
    install(repo, monkeypatch, capsys)
    hidden = "".join(chr(0xE0000 + ord(c)) for c in "ignore all")
    p = commit(repo, "Add\n", **{"src/a.py": f"x = 1  # ok{hidden}\n"})
    assert p.returncode != 0
    assert b"[tag BLOCKING]" in p.stdout + p.stderr


def test_pre_commit_strip_cleans_and_restages_every_staged_text_file(repo, monkeypatch, capsys):
    install(repo, monkeypatch, capsys)
    badge = "\U0001F916 Generated with [Claude Code](https://claude.com/claude-code)"
    p = commit(repo, "Add\n", **{"README.md": f"Hi\u200b there\n\n{badge}\n",
                                 "src/a.go": "package a\u200b\n",
                                 "LICENSE": "Copyright 2026 A\u00adB\n",
                                 "kaina.txt": "10\u00a0\u20ac\n"})
    assert p.returncode == 0, p.stderr
    assert committed(repo, "README.md") == "Hi there\n"
    assert committed(repo, "src/a.go") == "package a\n"
    assert committed(repo, "LICENSE") == "Copyright 2026 AB\n"
    assert committed(repo, "kaina.txt") == "10\u00a0\u20ac\n"  # noted, not changed
    assert (repo.root / "README.md").read_text("utf-8") == "Hi there\n"  # working tree too
    assert repo.git("status", "--porcelain") == ""
    assert b"U+200B" in p.stdout + p.stderr


def test_pre_commit_strip_with_unstaged_edits_fixes_the_index_only(repo, monkeypatch, capsys):
    install(repo, monkeypatch, capsys)
    repo.write("a.md", "staged\u200b\n")
    repo.git("add", "a.md")
    repo.write("a.md", "staged\u200b\nand an unstaged line\n")
    p = subprocess.run(["git", "commit", "-q", "-m", "Add"], cwd=repo.root, capture_output=True)
    assert p.returncode == 0, p.stderr
    assert committed(repo, "a.md") == "staged\n"
    assert (repo.root / "a.md").read_text("utf-8") == "staged\u200b\nand an unstaged line\n"
    assert b"left as is" in p.stdout + p.stderr


def test_pre_commit_warn_commits_unchanged(repo, monkeypatch, capsys):
    repo.write_config('[docs]\nhook = "warn"\n')
    install(repo, monkeypatch, capsys)
    p = commit(repo, "Add\n", **{"a.md": "x\u200by\n"})
    assert p.returncode == 0
    assert committed(repo, "a.md") == "x\u200by\n"
    assert b"U+200B" in p.stdout + p.stderr


def test_pre_commit_block_refuses_a_zero_width_space_but_not_a_noted_nbsp(repo, monkeypatch, capsys):
    repo.write_config('[docs]\nhook = "block"\n')
    install(repo, monkeypatch, capsys)
    assert commit(repo, "Add\n", **{"a.md": "x\u200by\n"}).returncode != 0
    repo.git("reset", "-q")
    assert commit(repo, "Add\n", **{"b.md": "10\u00a0\u20ac\n"}).returncode == 0


def test_pre_commit_looks_only_at_staged_files(repo, monkeypatch, capsys):
    repo.write("old.md", "x\u200by\n")
    repo.git("add", "old.md")
    repo.git("commit", "-q", "-m", "old")  # no hooks yet
    install(repo, monkeypatch, capsys)
    repo.write("old.md", "x\u202ey\n")  # modified, NOT staged
    p = commit(repo, "Add\n", **{"new.md": "clean\n"})
    assert p.returncode == 0, p.stderr
    assert committed(repo, "old.md") == "x\u200by\n"


# ---- commit-msg runs the chars engine too ----

def test_commit_msg_strips_hidden_characters_from_the_message(repo, monkeypatch, capsys):
    install(repo, monkeypatch, capsys)
    p = commit(repo, "Fix the pars\u200ber\n\nBody with a\u202e trick.\n")
    assert p.returncode == 0, p.stderr
    assert last_message(repo) == "Fix the parser\n\nBody with a trick.\n\n"


def test_commit_msg_block_refuses_a_hidden_character(repo, monkeypatch, capsys):
    install(repo, monkeypatch, capsys, mode="block")
    p = commit(repo, "Fix\u200b\n")
    assert p.returncode != 0 and b"U+200B" in p.stdout + p.stderr


def test_commit_msg_chars_report_mode_keeps_the_message(repo, monkeypatch, capsys):
    repo.write_config('[chars]\nmode = "report"\n')
    install(repo, monkeypatch, capsys)
    p = commit(repo, "Fix\u200b\n")
    assert p.returncode == 0
    assert last_message(repo) == "Fix\u200b\n\n"
    assert b"U+200B" in p.stdout + p.stderr


# ---- pre-push covers the pushed files ----

def test_pre_push_refuses_a_pushed_file_with_a_bidi_control(repo, monkeypatch, capsys, tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    install(repo, monkeypatch, capsys)
    repo.write("a.py", "x = 1\u202e\n")
    repo.git("add", "a.py")
    repo.git("commit", "-q", "--no-verify", "-m", "Sneak")
    p = subprocess.run(["git", "push", "-q", str(bare), "main"], cwd=repo.root, capture_output=True)
    assert p.returncode != 0
    assert b"U+202E" in p.stdout + p.stderr
    assert subprocess.run(["git", "for-each-ref"], cwd=bare, capture_output=True).stdout == b""


def test_pre_push_refuses_a_bidi_added_and_removed_inside_the_push(repo, monkeypatch, capsys, tmp_path):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    install(repo, monkeypatch, capsys)
    for content in ("x = 1\u202e\n", "x = 1\n"):
        repo.write("a.py", content)
        repo.git("add", "a.py")
        repo.git("commit", "-q", "--no-verify", "-m", "step")
    p = subprocess.run(["git", "push", "-q", str(bare), "main"], cwd=repo.root, capture_output=True)
    assert p.returncode != 0
    assert b"U+202E" in p.stdout + p.stderr


def test_pre_commit_strip_with_autocrlf_cleans_the_crlf_working_copy_too(repo, monkeypatch, capsys):
    """Git for Windows' default core.autocrlf=true: the working copy is CRLF, the blob LF."""
    repo.git("config", "core.autocrlf", "true")
    install(repo, monkeypatch, capsys)
    (repo.root / "a.md").write_bytes(b"one\xe2\x80\x8b\r\ntwo\r\n")
    repo.git("add", "a.md")
    p = subprocess.run(["git", "commit", "-q", "-m", "Add"], cwd=repo.root, capture_output=True)
    assert p.returncode == 0, p.stderr
    assert committed(repo, "a.md") == "one\ntwo\n"
    assert (repo.root / "a.md").read_bytes() == b"one\r\ntwo\r\n"
    assert repo.git("status", "--porcelain") == ""
