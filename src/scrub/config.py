"""scrub.toml: load, validate, and the commented default file `scrub init` writes.

Contract: an unknown key, a wrong type or an unsafe pattern is a ConfigError (exit 2). scrub
never guesses what a misspelt rule meant, because a guess here rewrites history.
Patterns are validated by the same code that applies them (msgfilter.Cleaner, paths.Rule).
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from scrub import chars, docs, msgfilter, paths
from scrub.media import settings as media_settings
from scrub.pixel import settings as pixel_settings

CONFIG_NAME = "scrub.toml"
HOOK_MODES = ("off", "warn", "strip", "block")
DOCS_HOOK_MODES = ("warn", "strip", "block")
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
    # Tables last: TOML puts every key after a [table] header into that table.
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
    "docs": [
        "`scrub docs`: boilerplate lines to delete from the `include` files (gitignore patterns).",
        "patterns: whole-line globs (`*` and `?` only, `[` is literal) or `re:<regex>` (searched).",
        "Protected in code: a line with Copyright, SPDX, Licensed under, the copyright sign or",
        "Signed-off-by is never deleted; a file where a pattern would delete one is skipped.",
        "hook: the pre-commit hook for everything but bidi/tag characters (those always block):",
        "warn | strip (fix the staged files and re-stage them) | block.",
    ],
    "chars": [
        "The hidden-character engine. Runs on EVERY tracked text file (code, configs, docs, licence",
        "files too: removing an invisible character never changes what a licence says).",
        "mode: off | report | safe. Bidi controls and stray tag characters are always reported",
        "(Trojan Source), even with mode = \"off\", and the hooks always refuse them.",
        "nbsp: report | normalise | keep. NBSP before \u20ac is correct Lithuanian/French typography,",
        "so the default only reports it. In code, outside string literals, safe mode normalises it.",
        "spaces: report | normalise | keep, for the narrow/figure/thin/en/em spaces.",
        "bom_at_start: remove | report | keep (PowerShell scripts always keep theirs).",
        "skip: generated, vendored and lock files (gitignore patterns).",
    ],
}


class ConfigError(Exception):
    pass


@dataclass
class DocsConfig:
    include: list[str]
    patterns: list[str]
    hook: str


@dataclass
class CharsConfig:
    mode: str
    nbsp: str
    spaces: str
    bom_at_start: str
    skip: list[str]

    def policy(self) -> chars.Policy:
        return chars.Policy(self.mode, self.nbsp, self.spaces, self.bom_at_start)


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
    docs: DocsConfig
    chars: CharsConfig
    media: media_settings.MediaConfig = field(  # the [media] table; defaults when absent
        default_factory=lambda: media_settings.parse({}))
    reencode: pixel_settings.ReencodeConfig = field(  # [reencode], read when pixel = reencode
        default_factory=pixel_settings.ReencodeConfig)
    wmr: pixel_settings.WmrConfig = field(  # [wmr], read when pixel = wmr
        default_factory=pixel_settings.WmrConfig)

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
        if isinstance(value, dict):
            out.append(f"[{key}]")
            out.extend(f"{k} = {_toml_value(v)}" for k, v in value.items())
        else:
            out.append(f"{key} = {_toml_value(value)}")
    # [media], [reencode] and [wmr] are rendered by their own modules, after the other tables.
    return ("\n".join(out) + "\n" + media_settings.render() + pixel_settings.render())


def _str_list(data: dict, key: str, defaults: dict = DEFAULTS, where: str = "") -> list[str]:
    v = data.get(key, defaults[key])
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ConfigError(f"{where}{key} must be a list of strings, got {v!r}")
    return list(v)


def _choice(data: dict, key: str, defaults: dict, choices, where: str) -> str:
    v = data.get(key, defaults[key])
    if v not in choices:
        raise ConfigError(f"{where}{key} must be one of {' | '.join(choices)}, got {v!r}")
    return v


def _table(data: dict, name: str, source: str) -> dict:
    t = data.get(name, {})
    if not isinstance(t, dict):
        raise ConfigError(f"{source}: {name} must be a table ([{name}]), got {t!r}")
    unknown = sorted(set(t) - set(DEFAULTS[name]))
    if unknown:
        raise ConfigError(f"{source}: unknown key(s) in [{name}]: {', '.join(unknown)}; "
                          f"known: {', '.join(DEFAULTS[name])}")
    return t


def _docs(data: dict, source: str) -> DocsConfig:
    t, d = _table(data, "docs", source), DEFAULTS["docs"]
    return DocsConfig(include=_str_list(t, "include", d, "docs."),
                      patterns=_str_list(t, "patterns", d, "docs."),
                      hook=_choice(t, "hook", d, DOCS_HOOK_MODES, "docs."))


def _chars(data: dict, source: str) -> CharsConfig:
    t, d = _table(data, "chars", source), DEFAULTS["chars"]
    return CharsConfig(mode=_choice(t, "mode", d, chars.MODES, "chars."),
                       nbsp=_choice(t, "nbsp", d, chars.NBSP_MODES, "chars."),
                       spaces=_choice(t, "spaces", d, chars.SPACE_MODES, "chars."),
                       bom_at_start=_choice(t, "bom_at_start", d, chars.BOM_MODES, "chars."),
                       skip=_str_list(t, "skip", d, "chars."))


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

    tables = ["media", "reencode", "wmr"]  # parsed by their own modules
    unknown = sorted(set(data) - set(DEFAULTS) - {"version", *tables})
    if unknown:
        raise ConfigError(f"{source}: unknown key(s) {', '.join(unknown)}; "
                          f"known: {', '.join([*DEFAULTS, *tables])}")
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
        docs=_docs(data, source),
        chars=_chars(data, source),
    )
    try:
        cfg.media = media_settings.parse(data.get("media", {}))
        cfg.reencode = pixel_settings.parse_reencode(data.get("reencode", {}))
        cfg.wmr = pixel_settings.parse_wmr(data.get("wmr", {}))
        if cfg.media.pixel == "wmr" and not cfg.wmr.reason:
            raise ValueError('[media] pixel = "wmr" needs [wmr] reason (it is printed in '
                             "every report of a run that edits pixels or AI provenance)")
    except ValueError as e:
        raise ConfigError(f"{source}: {e}") from None
    try:  # validate with the code that will apply the rules
        cfg.cleaner()
        for p in cfg.remove_paths + cfg.keep_paths + cfg.docs.include + cfg.chars.skip:
            paths.Rule.parse(p)
        for p in cfg.docs.patterns:
            docs.compile_pattern(p)
    except ValueError as e:
        raise ConfigError(f"{source}: {e}") from None
    return cfg
