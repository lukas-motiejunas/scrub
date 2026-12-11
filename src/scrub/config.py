"""scrub.toml: load, validate, and the commented default file `scrub init` writes.

Contract: an unknown key, a wrong type or an unsafe pattern is a ConfigError (exit 2). scrub
never guesses what a misspelt rule meant, because a guess here rewrites history.
Patterns are validated by the same code that applies them (msgfilter.Cleaner, paths.Rule).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from scrub import msgfilter, paths
from scrub.media import settings as media_settings

CONFIG_NAME = "scrub.toml"
HOOK_MODES = ("off", "warn", "strip", "block")
WHOLE_CLAUDE_DIR = [".claude/", "CLAUDE.md"]

# The approved MVP defaults. `scrub init` renders exactly these (a test loads them back).
DEFAULTS: dict = {
    "remove_trailers": ["Co-Authored-By: Claude*", "Co-authored-by: *noreply@anthropic.com*"],
    "remove_lines": ["*Generated with [Claude Code]*", "*Generated with Claude Code*"],
    "remove_paths": [".claude/settings.local.json", ".claude/**/*.local.*", "CLAUDE.local.md",
                     ".superpowers/", ".remember/"],
    "remove_whole_claude_dir": False,
    "keep_paths": [".claude/settings.json", ".claude/hooks/"],
    "hook": "strip",
    "backup_dir": "~/.scrub/backups",
}

_COMMENTS = {
    "remove_trailers": [
        "Trailer lines to remove from commit and tag messages. Matched ONLY in the trailer block",
        "(the last paragraph, when every line is `Token: value`), so prose in the body is never",
        "touched. Globs: `*` and `?` only; `[` is literal. The token is case-insensitive.",
        "Protected in code: Signed-off-by is never removed, and a Co-authored-by line is removed",
        "only when it matches one of these patterns (human co-authors stay).",
    ],
    "remove_lines": [
        "Whole lines to remove anywhere in a message except the subject line.",
        "Same glob rules as above. The badge line Claude Code adds is the default.",
    ],
    "remove_paths": [
        "Personal and tool state. gitignore pattern rules (a trailing / means a directory).",
        "`scrub git` untracks these and adds them to .gitignore; the files stay on disk.",
        "`scrub git --history` removes them from every commit.",
        "Protected in code: LICENSE, LICENCE, COPYING, NOTICE, AUTHORS, CREDITS files are never",
        "removed; a pattern that matches one is an error.",
    ],
    "remove_whole_claude_dir": [
        "true adds `.claude/` and `CLAUDE.md` to remove_paths. keep_paths still wins, so empty",
        "keep_paths too if the shared .claude/settings.json and hooks should go as well.",
    ],
    "keep_paths": [
        "Never removed, even when a remove_paths pattern matches (shared team config).",
    ],
    "hook": [
        "commit-msg hook mode (after `scrub hook install`): off | warn | strip | block.",
    ],
    "backup_dir": [
        "Where `scrub git --history --apply` writes its git bundle BEFORE rewriting.",
        "Keep it outside the repo: an in-repo backup branch gets rewritten too.",
    ],
}


class ConfigError(Exception):
    pass


@dataclass
class Config:
    remove_trailers: list[str]
    remove_lines: list[str]
    remove_paths: list[str]  # effective: includes WHOLE_CLAUDE_DIR when the switch is on
    remove_whole_claude_dir: bool
    keep_paths: list[str]
    hook: str
    backup_dir: Path
    source: str
    media: media_settings.MediaConfig = field(  # the [media] table; defaults when absent
        default_factory=lambda: media_settings.parse({}))

    def cleaner(self) -> msgfilter.Cleaner:
        return msgfilter.Cleaner(self.remove_trailers, self.remove_lines)


def _toml_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, str):
        return _toml_str(v)
    return "[\n" + "".join(f"    {_toml_str(x)},\n" for x in v) + "]"


def render_default() -> str:
    out = [
        "# scrub.toml: what this project removes before sharing. Each owner decides per project.",
        "# Every command is a dry run until you add --apply. Docs: README.md of scrub.",
        "version = 1",
    ]
    for key, value in DEFAULTS.items():
        out.append("")
        out.extend("# " + line for line in _COMMENTS[key])
        out.append(f"{key} = {_toml_value(value)}")
    return "\n".join(out) + "\n" + media_settings.render()


def _str_list(data: dict, key: str) -> list[str]:
    v = data.get(key, DEFAULTS[key])
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError(f"{key} must be a list of strings, got {v!r}")
    return list(v)


def load(root: Path, path: Path | None = None) -> Config:
    path = Path(path) if path else Path(root) / CONFIG_NAME
    if path.exists():
        try:
            data = tomllib.loads(path.read_text("utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise ConfigError(f"{path}: not valid TOML: {e}") from None
        source = str(path)
    else:
        data, source = {}, f"defaults (no {CONFIG_NAME})"

    unknown = sorted(set(data) - set(DEFAULTS) - {"version", "media"})
    if unknown:
        raise ConfigError(f"{source}: unknown key(s) {', '.join(unknown)}; known: {', '.join(DEFAULTS)}")
    if data.get("version", 1) != 1:
        raise ConfigError(f"{source}: version must be 1")
    whole = data.get("remove_whole_claude_dir", DEFAULTS["remove_whole_claude_dir"])
    if not isinstance(whole, bool):
        raise ConfigError("remove_whole_claude_dir must be true or false")
    hook = data.get("hook", DEFAULTS["hook"])
    if hook not in HOOK_MODES:
        raise ConfigError(f"hook must be one of {' | '.join(HOOK_MODES)}, got {hook!r}")
    backup = data.get("backup_dir", DEFAULTS["backup_dir"])
    if not isinstance(backup, str) or not backup.strip():
        raise ConfigError("backup_dir must be a non-empty string")

    remove_paths = _str_list(data, "remove_paths")
    if whole:
        remove_paths += [p for p in WHOLE_CLAUDE_DIR if p not in remove_paths]
    cfg = Config(
        remove_trailers=_str_list(data, "remove_trailers"),
        remove_lines=_str_list(data, "remove_lines"),
        remove_paths=remove_paths,
        remove_whole_claude_dir=whole,
        keep_paths=_str_list(data, "keep_paths"),
        hook=hook,
        backup_dir=Path(backup).expanduser(),
        source=source,
    )
    try:
        cfg.media = media_settings.parse(data.get("media", {}))
    except ValueError as e:
        raise ConfigError(f"{source}: {e}") from None
    try:  # validate with the code that will apply the rules
        cfg.cleaner()
        for p in cfg.remove_paths + cfg.keep_paths:
            paths.Rule.parse(p)
    except ValueError as e:
        raise ConfigError(f"{source}: {e}") from None
    return cfg
