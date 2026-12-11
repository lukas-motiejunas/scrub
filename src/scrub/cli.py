"""Command line entry point. Exit codes: 0 ok/clean, 1 findings, 2 error (CLAUDE.md rule 7)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from scrub import __version__, config, gitx, hooks
from scrub.check import run_check
from scrub.docs_cmd import DocsError, run_docs, run_text
from scrub.history import HistoryError, run_history
from scrub.media.run import run_media
from scrub.report import Report, safe
from scrub.worktree import ProtectedPathError, run_worktree


def _root() -> Path:
    return gitx.toplevel(Path.cwd()) or Path.cwd()


def _repo() -> Path:
    root = gitx.toplevel(Path.cwd())
    if root is None:
        raise gitx.GitError(f"{Path.cwd()} is not a git repository (or any parent)")
    return root


def _config(args, root: Path) -> config.Config:
    return config.load(root, getattr(args, "config", None))


def cmd_check(args) -> int:
    root = _repo()
    cfg = _config(args, root)
    rev_args = [args.range] if args.range else None
    code, data, report = run_check(root, cfg, rev_args, scope_label=args.range)
    if args.json:
        print(json.dumps(data, indent=2))  # ASCII: escapes every control char
    else:
        print(report.render())
    return code


def cmd_init(args) -> int:
    root = _root()
    target = root / config.CONFIG_NAME
    try:  # "x": exclusive create, so an existing file or symlink is never written through
        with open(target, "x", encoding="utf-8", newline="\n") as f:
            f.write(config.render_default())
    except FileExistsError:
        print(f"scrub: error: {target} exists; scrub init never overwrites it", file=sys.stderr)
        return 2
    r = Report(f"scrub {__version__} init")
    r.changed.append((f"wrote {target}", "1 file, the approved defaults"))
    r.protected.append(("existing scrub.toml", "never overwritten (none existed)"))
    r.undo.append(f"delete {target}")
    print(r.render())
    return 0


def cmd_git(args) -> int:
    root = _repo()
    cfg = _config(args, root)
    if args.history:
        code, report = run_history(root, cfg, apply=args.apply, yes=args.yes)
        print(report.render())
        return code
    print(run_worktree(root, cfg, apply=args.apply).render())
    return 0


def cmd_docs(args) -> int:
    root = _repo()
    cfg = _config(args, root)
    code, report = run_docs(root, cfg, args.paths, Path.cwd(), apply=args.apply,
                            staged=args.staged)
    print(report.render())
    return code


def cmd_text(args) -> int:
    if args.source != "-":
        raise DocsError("scrub text reads stdin only: `scrub text -`. For files use scrub docs.")
    cfg = _config(args, _root())
    out, report = run_text(cfg, sys.stdin.buffer.read())
    sys.stdout.buffer.write(out)
    sys.stdout.flush()
    print(report.render(), file=sys.stderr)
    return 0


def cmd_hook(args) -> int:
    root = _repo()
    if args.action == "install":
        print(hooks.install(root).render())
        return 0
    if args.action == "uninstall":
        print(hooks.uninstall(root).render())
        return 0
    # "run": what the installed launchers call; not for humans.
    name, rest = (args.hook_args[0], args.hook_args[1:]) if args.hook_args else ("", [])
    if name == "commit-msg" and len(rest) == 1:
        return hooks.run_commit_msg(root, Path(rest[0]))
    if name == "pre-commit":
        return hooks.run_pre_commit(root)  # text and media, one hook (see scrub/hooks.py)
    if name == "pre-push":
        return hooks.run_pre_push(root, sys.stdin.buffer.read())
    raise hooks.HookError(f"unknown hook invocation: {args.hook_args}")


def cmd_media(args) -> int:
    root = _root()
    cfg = _config(args, root)
    code, data, report = run_media(root, cfg, args.paths, apply=args.apply, mode=args.mode,
                                   verify=args.verify)
    print(json.dumps(data, indent=2) if args.json else report.render())  # ASCII JSON
    return code


def cmd_cache(args) -> int:
    from scrub.pixel.cache import run_cache
    code, report = run_cache(args.action, apply=args.apply)
    print(report.render())
    return code


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="scrub", description=__doc__)
    p.add_argument("--version", action="version", version=f"scrub {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, help="path to scrub.toml (default: repo root)")
    s = sub.add_parser("init", help="write a commented scrub.toml with the defaults")
    s.set_defaults(func=cmd_init)
    s = sub.add_parser("check", parents=[common],
                       help="read-only audit; exit 0 clean, 1 findings, 2 error")
    s.add_argument("range", nargs="?",
                   help="commits to check, e.g. origin/main..HEAD (default: all of HEAD)")
    s.add_argument("--json", action="store_true", help="machine-readable output for CI")
    s.set_defaults(func=cmd_check)
    s = sub.add_parser("git", parents=[common],
                       help="untrack personal/tool paths (+ .gitignore); --history rewrites history")
    s.add_argument("--apply", action="store_true", help="act (default is a dry run)")
    s.add_argument("--history", action="store_true",
                   help="rewrite every commit and tag (git-filter-repo), after a verified bundle")
    s.add_argument("--yes", action="store_true",
                   help="with --history --apply: skip typing the repo name (for scripts)")
    s.set_defaults(func=cmd_git)
    s = sub.add_parser("docs", parents=[common],
                       help="hidden characters in every tracked text file + [docs] boilerplate")
    s.add_argument("paths", nargs="*", help="limit to these paths (default: all tracked files)")
    s.add_argument("--apply", action="store_true", help="act (default is a dry run)")
    s.add_argument("--all-text", action="store_true",
                   help="alias kept for clarity: chars always cover every text file")
    s.add_argument("--staged", action="store_true",
                   help="work on the staged blobs (what the pre-commit hook does)")
    s.set_defaults(func=cmd_docs)
    s = sub.add_parser("text", parents=[common],
                       help="filter stdin to stdout with the same rules (PR bodies, messages)")
    s.add_argument("source", help="`-` (stdin)")
    s.set_defaults(func=cmd_text)
    s = sub.add_parser("hook", parents=[common],
                       help="install/uninstall commit-msg, pre-commit and pre-push hooks in this clone")
    s.add_argument("action", choices=["install", "uninstall", "run"])
    s.add_argument("hook_args", nargs="*", help=argparse.SUPPRESS)
    s.set_defaults(func=cmd_hook)
    s = sub.add_parser("media", parents=[common],
                       help="strip photo/video metadata (pixels untouched unless [media] pixel)")
    s.add_argument("paths", nargs="*", type=Path,
                   help="files or folders (default: the current folder; folders use [media] include)")
    s.add_argument("--apply", action="store_true", help="act (default is a dry run)")
    s.add_argument("--mode", choices=["privacy", "full"], help="override [media] mode")
    s.add_argument("--json", action="store_true", help="machine-readable output")
    s.add_argument("--verify", action="store_true",
                   help="with [media] pixel: run the local detectors (raiw identify, gwr detect) "
                        "before and after, and quote what they say")
    s.set_defaults(func=cmd_media)
    s = sub.add_parser("cache", help="scrub's download cache (~/.scrub/cache): list, fetch gwr, "
                                     "clear")
    s.add_argument("action", choices=["list", "fetch", "clear"])
    s.add_argument("--apply", action="store_true", help="act (fetch and clear are dry runs)")
    s.set_defaults(func=cmd_cache)
    return p


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # a cp1252 console must not crash on an emoji
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (config.ConfigError, gitx.GitError, ProtectedPathError, HistoryError,
            hooks.HookError, DocsError) as e:
        text = "\n".join(safe(line) for line in str(e).splitlines())
        print(f"scrub: error: {text}", file=sys.stderr)
        return 2
