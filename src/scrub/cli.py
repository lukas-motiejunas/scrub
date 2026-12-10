"""Command line entry point. Exit codes: 0 ok/clean, 1 findings, 2 error (CLAUDE.md rule 7)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from scrub import __version__, config, gitx
from scrub.report import Report


def _root() -> Path:
    return gitx.toplevel(Path.cwd()) or Path.cwd()


def cmd_init(args) -> int:
    root = _root()
    target = root / config.CONFIG_NAME
    if target.exists():
        print(f"scrub: error: {target} exists; scrub init never overwrites it", file=sys.stderr)
        return 2
    target.write_text(config.render_default(), encoding="utf-8", newline="\n")
    r = Report(f"scrub {__version__} init")
    r.changed.append((f"wrote {target}", "1 file, the approved defaults"))
    r.protected.append(("existing scrub.toml", "never overwritten (none existed)"))
    r.undo.append(f"delete {target}")
    print(r.render())
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="scrub", description=__doc__)
    p.add_argument("--version", action="version", version=f"scrub {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    s = sub.add_parser("init", help="write a commented scrub.toml with the defaults")
    s.set_defaults(func=cmd_init)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a cp1252 console must not crash on an emoji
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (config.ConfigError, gitx.GitError) as e:
        print(f"scrub: error: {e}", file=sys.stderr)
        return 2
