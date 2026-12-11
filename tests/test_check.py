"""scrub check: read-only audit. Exit 0 clean, 1 findings, 2 error. --json for CI."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

from conftest import CLAUDE_COMMIT

from scrub.cli import main


def run(repo, monkeypatch, capsys, *args):
    monkeypatch.chdir(repo.root)
    code = main(["check", *args])
    out = capsys.readouterr()
    return code, out.out, out.err


def dirty(repo):
    repo.commit("Initial\n", {"README.md": "hi\n", "LICENSE": "MIT\n"})
    repo.commit(CLAUDE_COMMIT, {"src/a.py": "a\n", ".superpowers/plan.md": "p\n",
                                ".claude/settings.json": "{}\n"})


def test_clean_repo_exits_0(repo, monkeypatch, capsys):
    repo.commit("Initial\n\nSigned-off-by: Test Human <human@example.com>\n", {"README.md": "hi\n"})
    code, out, _ = run(repo, monkeypatch, capsys)
    assert code == 0, out
    assert "Signed-off-by (DCO sign-off)" in out


def test_findings_exit_1_with_counts_per_rule(repo, monkeypatch, capsys):
    dirty(repo)
    code, out, _ = run(repo, monkeypatch, capsys)
    assert code == 1
    assert "Co-Authored-By: Claude*" in out and "1 commit" in out
    assert "*Generated with [Claude Code]*" in out
    assert ".superpowers/" in out and ".superpowers/plan.md" in out
    assert "human co-author" in out  # protected, reported


def test_keep_paths_win_and_are_reported(repo, monkeypatch, capsys):
    dirty(repo)
    repo.write_config("remove_whole_claude_dir = true\n")
    code, out, _ = run(repo, monkeypatch, capsys, "--json")
    import json as j
    data = j.loads(out)
    assert {"what": "keep_paths .claude/settings.json", "why": "keep_paths wins",
            "paths": [".claude/settings.json"]} in data["protected"]
    assert all(".claude/settings.json" not in f.get("paths", []) for f in data["findings"])


def test_json_output(repo, monkeypatch, capsys):
    dirty(repo)
    code, out, _ = run(repo, monkeypatch, capsys, "--json")
    data = json.loads(out)
    assert code == data["exit_code"] == 1
    kinds = {(f["kind"], f["rule"]) for f in data["findings"]}
    assert kinds == {("trailer", "Co-Authored-By: Claude*"),
                     ("line", "*Generated with [Claude Code]*"),
                     ("path", ".superpowers/")}
    path_finding = next(f for f in data["findings"] if f["kind"] == "path")
    assert path_finding["paths"] == [".superpowers/plan.md"]
    assert data["errors"] == []


def test_check_exits_1_then_0_after_the_fix(repo, monkeypatch, capsys):
    dirty(repo)
    assert run(repo, monkeypatch, capsys)[0] == 1
    # Fix by hand: untrack the personal folder, reword the message. (The scrub fixes are
    # tested end to end in test_history.py.)
    repo.git("rm", "-q", "--cached", "-r", ".superpowers")
    repo.git("commit", "-q", "--amend", "-m", "Add order sync\n\nSigned-off-by: Test Human <human@example.com>")
    code, out, _ = run(repo, monkeypatch, capsys)
    assert code == 0, out
    assert (repo.root / ".superpowers" / "plan.md").exists()


def test_protected_licence_match_is_an_error_exit_2(repo, monkeypatch, capsys):
    repo.commit("Initial\n", {"LICENSE": "MIT\n", "README.md": "hi\n"})
    repo.write_config('remove_paths = ["LICENSE*"]\n')
    code, out, err = run(repo, monkeypatch, capsys)
    assert code == 2
    assert "LICENSE" in out and "protected" in out.lower()


def test_range_limits_the_messages_scanned(repo, monkeypatch, capsys):
    repo.commit(CLAUDE_COMMIT)
    repo.commit("Clean follow-up\n")
    assert run(repo, monkeypatch, capsys, "HEAD~1..HEAD")[0] == 0
    assert run(repo, monkeypatch, capsys, "HEAD")[0] == 1


def test_range_checks_paths_added_in_the_range_not_the_whole_tree(repo, monkeypatch, capsys):
    repo.commit("Old\n", {".remember/now.md": "x\n"})
    repo.commit("New\n", {"a.txt": "a\n"})
    assert run(repo, monkeypatch, capsys, "HEAD~1..HEAD")[0] == 0
    assert run(repo, monkeypatch, capsys)[0] == 1


def test_not_a_repo_is_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert main(["check"]) == 2
    assert "not a git repository" in capsys.readouterr().err


def test_empty_repo_is_clean(repo, monkeypatch, capsys):
    assert run(repo, monkeypatch, capsys)[0] == 0


def test_terminal_control_characters_in_messages_are_neutralised(repo, monkeypatch, capsys):
    repo.commit("Evil\x1b]0;pwned\x07\n\nBody \x1b[2J\n\nCo-Authored-By: Claude \x1b[31m<noreply@anthropic.com>\n")
    code, out, _ = run(repo, monkeypatch, capsys)
    assert code == 1
    assert "\x1b" not in out and "\x07" not in out
    assert "\\x1b" in out  # shown, not executed


@pytest.mark.skipif(sys.platform != "win32", reason="CreateProcess searches cwd only on Windows")
def test_a_git_exe_inside_the_repo_is_never_run(repo, monkeypatch, capsys):
    """Windows CreateProcess looks in the current directory before PATH; scrub must not."""
    # Some shells (Claude Code's, for one) set this and hide the bug; a normal user's does not.
    monkeypatch.delenv("NoDefaultCurrentDirectoryInExePath", raising=False)
    repo.commit("Initial\n")
    shutil.copy(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", repo.root / "git.exe")
    code, out, err = run(repo, monkeypatch, capsys)
    assert code == 0, err


# ---- text files: chars and docs boilerplate ----

BADGE = "\U0001F916 Generated with [Claude Code](https://claude.com/claude-code)"


def test_check_finds_hidden_characters_and_boilerplate_in_tracked_files(repo, monkeypatch, capsys):
    repo.commit("Initial\n", {"README.md": f"Hi\u200b\n\n{BADGE}\n", "src/a.py": "x = 1\u202e\n"})
    code, out, _ = run(repo, monkeypatch, capsys, "--json")
    data = json.loads(out)
    assert code == data["exit_code"] == 1
    kinds = {(f["kind"], f["rule"]): f for f in data["findings"]}
    assert kinds[("chars", "zero-width")]["paths"] == ["README.md"]
    assert kinds[("chars", "bidi")]["blocking"] is True
    assert kinds[("docs", "*Generated with [Claude Code]*")]["paths"] == ["README.md"]
    zw = next(c for c in data["chars"] if c["codepoint"] == "U+200B")
    assert (zw["path"], zw["line"], zw["col"], zw["name"]) == ("README.md", 1, 3, "ZERO WIDTH SPACE")
    assert "\\u200b" in zw["context"]
    assert data["docs"][0]["path"] == "README.md" and data["docs"][0]["line"] == 3
    assert data["scope"]["text_files_scanned"] == 2


def test_check_text_output_escapes_and_points_at_scrub_docs(repo, monkeypatch, capsys):
    repo.commit("Initial\n", {"a.md": "x\u202ey\n"})
    code, out, _ = run(repo, monkeypatch, capsys)
    assert code == 1
    assert "a.md:1:2 U+202E" in out and "BLOCKING" in out and "\u202e" not in out
    assert "scrub docs --apply" in out


def test_noted_nbsp_alone_is_clean_and_listed(repo, monkeypatch, capsys):
    repo.commit("Initial\n", {"kaina.md": "10\u00a0\u20ac\n"})
    code, out, _ = run(repo, monkeypatch, capsys)
    assert code == 0, out
    assert "noted nbsp" in out


def test_check_range_reads_files_from_the_tip_of_the_range(repo, monkeypatch, capsys):
    repo.commit("Old\n", {"old.md": "a\u200bb\n"})
    repo.commit("New\n", {"new.md": "clean\n"})
    assert run(repo, monkeypatch, capsys, "HEAD~1..HEAD")[0] == 0
    assert run(repo, monkeypatch, capsys)[0] == 1
    repo.commit("Newer\n", {"new.md": "dirty\u2066\n"})
    assert run(repo, monkeypatch, capsys, "HEAD~1..HEAD")[0] == 1


# ---- the blocking classes cannot be skipped away (security review, 2026-12-11) ----

@pytest.mark.parametrize("setup", ["vendor", "attr-binary", "attr-generated", "not-utf8"])
def test_bidi_is_found_even_in_files_skipped_for_other_classes(repo, monkeypatch, capsys, setup):
    if setup == "vendor":
        repo.commit("v\n", {"vendor/x.js": "var a = 1;\u202e\n"})
        path = "vendor/x.js"
    elif setup == "attr-binary":
        repo.commit("b\n", {".gitattributes": "*.py binary\n", "a.py": "x = 1\u202e\n"})
        path = "a.py"
    elif setup == "attr-generated":
        repo.commit("g\n", {".gitattributes": "*.py linguist-generated\n", "a.py": "x\u2066\n"})
        path = "a.py"
    else:
        (repo.root / "l1.txt").write_bytes(b"caf\xe9 \xe2\x80\xae\n")
        repo.git("add", "l1.txt")
        repo.git("commit", "-q", "-m", "latin1")
        path = "l1.txt"
    code, out, _ = run(repo, monkeypatch, capsys, "--json")
    data = json.loads(out)
    assert code == 1
    bidi = [c for c in data["chars"] if c["class"] == "bidi"]
    assert [c["path"] for c in bidi] == [path]


def test_zero_width_in_a_vendored_file_is_still_skipped(repo, monkeypatch, capsys):
    repo.commit("v\n", {"vendor/x.js": "var a\u200b = 1;\n"})
    assert run(repo, monkeypatch, capsys)[0] == 0


def test_range_finds_a_bidi_added_and_removed_inside_the_range(repo, monkeypatch, capsys):
    repo.commit("Base\n", {"a.py": "x = 1\n"})
    repo.commit("Sneak\n", {"a.py": "x = 1\u202e\n"})
    repo.commit("Hide\n", {"a.py": "x = 1\n"})
    code, out, _ = run(repo, monkeypatch, capsys, "HEAD~2..HEAD")
    assert code == 1, out
    assert "U+202E" in out and "a.py" in out
