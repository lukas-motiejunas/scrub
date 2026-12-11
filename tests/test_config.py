"""scrub.toml: defaults, `scrub init`, and validation that refuses unsafe rules at load time."""

import tomllib

import pytest

from scrub.cli import main
from scrub.config import DEFAULTS, ConfigError, load


def test_defaults_are_the_approved_mvp_values():
    assert DEFAULTS == {
        "remove_trailers": ["Co-Authored-By: Claude*", "Co-authored-by: *noreply@anthropic.com*"],
        "remove_lines": ["*Generated with [Claude Code]*", "*Generated with Claude Code*"],
        "remove_paths": [".claude/settings.local.json", ".claude/**/*.local.*", "CLAUDE.local.md",
                         ".superpowers/", ".remember/"],
        "remove_whole_claude_dir": False,
        "keep_paths": [".claude/settings.json", ".claude/hooks/"],
        "hook": "strip",
        "backup_dir": "~/.scrub/backups",
    }


def test_init_writes_a_commented_file_that_loads_back_as_the_defaults(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo.root)
    assert main(["init"]) == 0
    text = (repo.root / "scrub.toml").read_text("utf-8")
    assert text.count("\n# ") >= 5, "the file should explain itself"
    data = tomllib.loads(text)
    data.pop("version")
    data.pop("media")  # the [media] table: tests/test_media_cli.py::test_init_writes_the_media_table
    assert data == DEFAULTS
    out = capsys.readouterr().out
    assert "Changed" in out and "Undo" in out and "scrub.toml" in out


def test_init_refuses_to_overwrite(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo.root)
    repo.write_config("hook = 'warn'\n")
    assert main(["init"]) == 2
    assert (repo.root / "scrub.toml").read_text("utf-8") == "hook = 'warn'\n"
    assert "exists" in capsys.readouterr().err


def test_missing_file_means_defaults(repo):
    cfg = load(repo.root)
    assert cfg.remove_paths == DEFAULTS["remove_paths"]
    assert cfg.source == "defaults (no scrub.toml)"


def test_whole_claude_dir_switch_adds_claude_dir_and_claude_md(repo):
    repo.write_config("remove_whole_claude_dir = true\n")
    cfg = load(repo.root)
    assert cfg.remove_paths[-2:] == [".claude/", "CLAUDE.md"]
    assert cfg.keep_paths == DEFAULTS["keep_paths"]


def test_backup_dir_tilde_is_expanded(repo, isolated_git):
    cfg = load(repo.root)
    assert cfg.backup_dir == isolated_git / ".scrub" / "backups"


@pytest.mark.parametrize(
    "text, needle",
    [
        ("remove_trailer = []\n", "unknown key"),
        ("hook = 'loud'\n", "hook"),
        ("remove_trailers = ['Signed-off-by: *']\n", "Signed-off-by"),
        ("remove_trailers = ['Co-authored-by: *']\n", "human"),
        ("remove_paths = '.claude/'\n", "list"),
        ("remove_paths = ['!x']\n", "negation"),
        ("remove_whole_claude_dir = 'yes'\n", "true or false"),
        ("not toml at all [\n", "TOML"),
    ],
)
def test_bad_config_is_an_error_not_a_guess(repo, text, needle):
    repo.write_config(text)
    with pytest.raises(ConfigError, match=needle):
        load(repo.root)
