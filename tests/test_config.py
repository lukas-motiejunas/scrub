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
        "docs": {
            "include": ["**/*.md", ".github/**/*.md", "**/*.txt"],
            "patterns": ["*Generated with [Claude Code]*", "*Generated with Claude Code*"],
            "hook": "strip",
        },
        "chars": {
            "mode": "safe",
            "nbsp": "report",
            "spaces": "normalise",
            "bom_at_start": "remove",
            "skip": ["vendor/", "third_party/", "node_modules/", "*.min.*", "*.lock", "uv.lock",
                     "package-lock.json"],
        },
    }


def test_init_writes_a_commented_file_that_loads_back_as_the_defaults(repo, monkeypatch, capsys):
    monkeypatch.chdir(repo.root)
    assert main(["init"]) == 0
    text = (repo.root / "scrub.toml").read_text("utf-8")
    assert text.count("\n# ") >= 5, "the file should explain itself"
    data = tomllib.loads(text)
    data.pop("version")
    data.pop("media")  # the [media] table: tests/test_media_cli.py::test_init_writes_the_media_table
    data.pop("reencode")  # [reencode] and [wmr]: tests/test_pixel_config.py
    data.pop("wmr")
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
        ("[docs]\nincude = []\n", "unknown key"),
        ("[chars]\nmode = 'aggressive'\n", "mode"),
        ("[chars]\nnbsp = 'remove'\n", "nbsp"),
        ("[chars]\nspaces = 'zap'\n", "spaces"),
        ("[chars]\nbom_at_start = 'maybe'\n", "bom_at_start"),
        ("[chars]\nskip = ['!vendor/']\n", "negation"),
        ("[docs]\nhook = 'loud'\n", "hook"),
        ("[docs]\npatterns = ['**']\n", "every line"),
        ("[docs]\npatterns = ['re:(unclosed']\n", "regular expression"),
        ("[docs]\npatterns = ['re:.*']\n", "empty line"),
        ("[docs]\ninclude = ['!x.md']\n", "negation"),
        ("docs = 'yes'\n", "table"),
    ],
)
def test_bad_config_is_an_error_not_a_guess(repo, text, needle):
    repo.write_config(text)
    with pytest.raises(ConfigError, match=needle):
        load(repo.root)


def test_docs_and_chars_tables_load_into_the_config(repo):
    repo.write_config("[docs]\nhook = 'warn'\npatterns = ['re:^Made with AI']\n"
                      "[chars]\nmode = 'report'\nnbsp = 'keep'\nskip = ['gen/']\n")
    cfg = load(repo.root)
    assert cfg.docs.hook == "warn" and cfg.docs.patterns == ["re:^Made with AI"]
    assert cfg.docs.include == DEFAULTS["docs"]["include"]
    assert (cfg.chars.mode, cfg.chars.nbsp, cfg.chars.skip) == ("report", "keep", ["gen/"])
    policy = cfg.chars.policy()
    assert (policy.mode, policy.nbsp, policy.spaces, policy.bom_at_start) == (
        "report", "keep", "normalise", "remove")
