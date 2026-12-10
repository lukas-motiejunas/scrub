"""scrub git (working tree): untrack + .gitignore, files stay on disk. Dry run by default."""

from scrub.cli import main


def personal(repo):
    repo.commit("Initial\n", {
        "README.md": "hi\n",
        "LICENSE": "MIT\n",
        ".claude/settings.json": "{}\n",
        ".claude/settings.local.json": '{"me": 1}\n',
        ".claude/hooks/check.py": "pass\n",
        ".superpowers/plan.md": "plan\n",
        ".remember/now.md": "now\n",
        "CLAUDE.local.md": "mine\n",
    })


def tracked(repo):
    return set(repo.git("ls-files").split())


def scrub(repo, monkeypatch, capsys, *args):
    monkeypatch.chdir(repo.root)
    code = main(["git", *args])
    out = capsys.readouterr()
    return code, out.out, out.err


PERSONAL = {".claude/settings.local.json", ".superpowers/plan.md", ".remember/now.md", "CLAUDE.local.md"}


def test_dry_run_changes_nothing_and_lists_the_paths(repo, monkeypatch, capsys):
    personal(repo)
    before = tracked(repo)
    code, out, _ = scrub(repo, monkeypatch, capsys)
    assert code == 0
    assert tracked(repo) == before
    assert not (repo.root / ".gitignore").exists()
    assert "DRY RUN" in out
    for p in PERSONAL:
        assert p in out


def test_apply_untracks_keeps_files_on_disk_and_updates_gitignore(repo, monkeypatch, capsys):
    personal(repo)
    code, out, _ = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 0, out
    now = tracked(repo)
    assert not (PERSONAL & now)
    assert {"README.md", "LICENSE", ".claude/settings.json", ".claude/hooks/check.py"} <= now
    for p in PERSONAL:
        assert (repo.root / p).exists(), f"{p} must stay on disk"
    ignored = repo.git("check-ignore", *sorted(PERSONAL)).split()
    assert set(ignored) == PERSONAL
    assert ".gitignore" in repo.git("diff", "--cached", "--name-only")  # staged with the untracking
    assert "Undo" in out and "git restore --staged" in out
    # and the repo is now clean for check (paths), apart from nothing in messages
    monkeypatch.chdir(repo.root)
    repo.git("commit", "-q", "-m", "Stop tracking personal tool state")
    assert main(["check"]) == 0


def test_apply_twice_adds_no_duplicate_gitignore_lines(repo, monkeypatch, capsys):
    personal(repo)
    repo.write(".gitignore", "node_modules/")  # no trailing newline
    scrub(repo, monkeypatch, capsys, "--apply")
    repo.git("commit", "-q", "-m", "untrack")
    first = (repo.root / ".gitignore").read_text("utf-8")
    assert first.startswith("node_modules/\n")
    code, out, _ = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 0
    assert (repo.root / ".gitignore").read_text("utf-8") == first
    assert "(nothing)" in out


def test_licence_match_is_an_error_and_changes_nothing(repo, monkeypatch, capsys):
    personal(repo)
    repo.write_config('remove_paths = [".superpowers/", "LICENSE"]\n')
    before = tracked(repo)
    code, out, err = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 2
    assert "LICENSE" in err and "protected" in err.lower()
    assert tracked(repo) == before
    assert not (repo.root / ".gitignore").exists()


def test_whole_claude_dir_keeps_shared_config_tracked_and_not_ignored(repo, monkeypatch, capsys):
    personal(repo)
    repo.write_config("remove_whole_claude_dir = true\n")
    code, out, _ = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 0, out
    now = tracked(repo)
    assert {".claude/settings.json", ".claude/hooks/check.py"} <= now
    assert ".claude/settings.local.json" not in now
    # a NEW shared hook must not be swallowed by the .claude/ ignore rule
    repo.write(".claude/hooks/new.py", "pass\n")
    repo.write(".claude/agents/mine.md", "x\n")
    p = repo.git("check-ignore", "--no-index", ".claude/hooks/new.py", ".claude/settings.json",
                 ".claude/agents/mine.md", check=False)
    assert p.split() == [".claude/agents/mine.md"]


def test_nothing_tracked_still_adds_the_ignore_rules(repo, monkeypatch, capsys):
    repo.commit("Initial\n", {"README.md": "hi\n"})
    repo.write(".remember/now.md", "untracked, not yet ignored\n")
    code, out, err = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 0, err
    assert repo.git("check-ignore", ".remember/now.md").strip() == ".remember/now.md"


def test_undo_command_quotes_hostile_paths_as_literal_pathspecs(repo, monkeypatch, capsys):
    repo.commit("Initial\n", {".superpowers/$(touch pwned) 'x'.md": "p\n"})
    code, out, _ = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 0
    undo = next(line for line in out.splitlines() if "git restore --staged" in line)
    assert """':(literal).superpowers/$(touch pwned) '"'"'x'"'"'.md'""" in undo


def test_symlinked_gitignore_is_refused(repo, monkeypatch, capsys, tmp_path):
    import os
    import pytest
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me\n", encoding="utf-8")
    try:
        os.symlink(outside, repo.root / ".gitignore")
    except OSError:
        pytest.skip("this Windows account cannot create symlinks")
    repo.commit("Initial\n", {".remember/now.md": "x\n"})
    code, _, err = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 2 and "symlink" in err
    assert outside.read_text("utf-8") == "keep me\n"


def test_the_printed_undo_command_really_restores_the_index(repo, monkeypatch, capsys):
    import shlex
    personal(repo)
    repo.write(".claude/hooks/$weird [1].py", "x\n")
    repo.git("add", "-f", "--", ".claude/hooks/$weird [1].py")
    repo.write_config("remove_paths = ['.claude/hooks/', '.superpowers/']\nkeep_paths = []\n")
    repo.git("add", "scrub.toml")
    repo.git("commit", "-q", "-m", "more")
    before = tracked(repo)
    code, out, _ = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 0 and tracked(repo) != before
    undo = next(line for line in out.splitlines() if "git restore --staged" in line)
    argv = shlex.split(undo.split("Before committing:", 1)[1])
    assert argv[0] == "git"
    repo.git(*argv[1:])
    assert tracked(repo) == before
