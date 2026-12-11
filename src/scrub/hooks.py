"""`scrub hook install|uninstall` and the code the installed hooks run.

Where: <git common dir>/hooks of THIS clone only (never core.hooksPath, never a template,
never committed), so nobody else's clone changes.

The launcher. Git for Windows ignores the directory part of a shebang and looks the
interpreter's NAME up on PATH (compat/mingw.c parse_interpreter), so an absolute path to
scrub's own Python cannot go in the shebang. Instead the launcher is tiny Python that any
Python 3 can run (`python` on Windows, `python3` elsewhere), and it re-runs
`<the Python that installed it> -m scrub hook run <hook> ...`, passing argv and stdin through.
It runs it with -I (isolated): git starts hooks with cwd = the repo root, and plain
`python -m scrub` would import a `scrub/` package the repo itself ships (a test proves the
hijack, and that -I stops it). If that interpreter is gone, the hook fails closed.

Modes (scrub.toml `hook`, read at commit time): off | warn | strip | block.
pre-push always checks the commits being pushed; uninstall the hooks to stop it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from scrub import __version__, config, gitx
from scrub.check import run_check
from scrub.report import Report, safe

MARKER = "scrub-hook v1"
HOOKS = ("commit-msg", "pre-push", "pre-commit")
# pre-commit is the media hook. Many repos already have one (the pre-commit framework), so a
# foreign pre-commit is skipped and reported instead of failing the whole install.
OPTIONAL = ("pre-commit",)
ZERO = "0" * 40
SCISSORS = b"# ------------------------ >8 ------------------------"


def launcher(hook: str) -> str:
    interpreter = "python" if os.name == "nt" else "python3"
    return f'''#!/usr/bin/env {interpreter}
# {MARKER}: installed by `scrub hook install`; remove with `scrub hook uninstall`.
# Runs scrub with the Python that installed it (see scrub/hooks.py for why).
import subprocess
import sys

PYTHON = {sys.executable!r}
try:
    # -I: git runs hooks from the repo root, and a repo may ship its own scrub/ package.
    sys.exit(subprocess.call([PYTHON, "-I", "-m", "scrub", "hook", "run", "{hook}"] + sys.argv[1:]))
except OSError as e:
    sys.stderr.write("scrub {hook} hook: cannot start %s (%s).\\n"
                     "Reinstall: scrub hook install   Remove: scrub hook uninstall\\n" % (PYTHON, e))
    sys.exit(1)
'''


def hooks_dir(root: Path) -> Path:
    common = Path(gitx.out(["rev-parse", "--git-common-dir"], root).strip())
    return (common if common.is_absolute() else root / common) / "hooks"


def _ours(path: Path) -> bool:
    try:
        return MARKER in path.read_text("utf-8", errors="replace")
    except OSError:
        return False


class HookError(Exception):
    pass


def install(root: Path) -> Report:
    d = hooks_dir(root)
    foreign = [d / h for h in HOOKS if h not in OPTIONAL and (d / h).exists() and not _ours(d / h)]
    if foreign:
        raise HookError(", ".join(str(f) for f in foreign) + " exists and was not installed by "
                        "scrub; nothing was changed. Move it aside or chain it by hand.")
    d.mkdir(parents=True, exist_ok=True)
    r = Report(f"scrub {__version__} hook install | repo {root.name}")
    for h in HOOKS:
        if (d / h).exists() and not _ours(d / h):
            r.protected.append(((d / h).as_posix(), "not installed by scrub; left alone. Media "
                                "hook not installed: chain `scrub hook run pre-commit` by hand"))
            continue
        (d / h).write_text(launcher(h), encoding="utf-8", newline="\n")
        os.chmod(d / h, 0o755)
        r.changed.append((f"wrote {(d / h).as_posix()}", "launcher"))
    cfg = config.load(root)
    r.lines.append(f"commit-msg mode: {cfg.hook} (from {cfg.source}; read at every commit)")
    r.lines.append("pre-push: refuses a push whose new commits have findings (scrub check).")
    r.lines.append(f"pre-commit: [media] hook = {cfg.media.hook} (privacy mode, staged media)")
    hooks_path = gitx.run(["config", "core.hooksPath"], root, check=False).stdout.strip()
    if hooks_path:
        r.protected.append(("core.hooksPath is set", f"{hooks_path.decode()}: git will NOT run "
                            "these hooks until it is unset"))
    r.protected.append(("other clones / other hooks", "untouched: only this clone's .git/hooks"))
    r.undo = ["scrub hook uninstall"]
    return r


def uninstall(root: Path) -> Report:
    d = hooks_dir(root)
    r = Report(f"scrub {__version__} hook uninstall | repo {root.name}")
    for h in HOOKS:
        p = d / h
        if p.exists() and _ours(p):
            p.unlink()
            r.changed.append((f"removed {p.as_posix()}", ""))
        elif p.exists():
            r.protected.append((p.as_posix(), "not installed by scrub; left alone"))
    r.undo = ["scrub hook install"]
    return r


# ---- what the installed hooks run ----

def _split_comment_tail(raw: bytes) -> tuple[bytes, bytes]:
    """Separate the editor's trailing comment block (and anything after the scissors line),
    which git strips after the hook. ASSUMED: core.commentChar is '#'."""
    lines = raw.splitlines(keepends=True)
    end = next((i for i, x in enumerate(lines) if x.rstrip(b"\r\n") == SCISSORS), len(lines))
    while end > 0 and (lines[end - 1].startswith(b"#") or not lines[end - 1].strip()):
        end -= 1
    while end < len(lines) and not lines[end].strip():
        end += 1  # blank lines before the comments stay with the message
    return b"".join(lines[:end]), b"".join(lines[end:])


def run_commit_msg(root: Path, msg_file: Path) -> int:
    try:
        cfg = config.load(root)
    except config.ConfigError as e:
        print(f"scrub commit-msg: {safe(str(e))}\nFix scrub.toml (or bypass once: git commit "
              "--no-verify).", file=sys.stderr)
        return 1  # fail closed: a broken config must not silently let everything through
    if cfg.hook == "off":
        return 0
    raw = msg_file.read_bytes()
    head, tail = _split_comment_tail(raw)
    result = cfg.cleaner().clean(head)
    if not result.changed:
        return 0
    removed = "\n".join(f"  - {safe(line)}   ({rule})" for _k, rule, line in result.removed)
    if cfg.hook == "warn":
        print(f"scrub (warn): would remove from this commit message:\n{removed}", file=sys.stderr)
        return 0
    if cfg.hook == "block":
        print(f"scrub (block): commit refused; the message contains:\n{removed}\n"
              "Remove those lines, or set hook = \"strip\" in scrub.toml.", file=sys.stderr)
        return 1
    new = result.message
    if tail and not new.endswith(b"\n"):
        new += b"\n"
    msg_file.write_bytes(new + tail)
    print(f"scrub (strip): removed from the commit message:\n{removed}", file=sys.stderr)
    return 0


def _exists(root: Path, sha: str) -> bool:
    return gitx.run(["cat-file", "-e", f"{sha}^{{commit}}"], root, check=False).returncode == 0


def run_pre_push(root: Path, stdin: bytes) -> int:
    try:
        cfg = config.load(root)
    except config.ConfigError as e:
        print(f"scrub pre-push: {safe(str(e))}\nPush refused; fix scrub.toml.", file=sys.stderr)
        return 1
    worst = 0
    for line in stdin.decode("utf-8", "replace").splitlines():
        parts = line.split()
        if len(parts) != 4:
            continue
        _local_ref, local_sha, remote_ref, remote_sha = parts
        if local_sha == ZERO:
            continue  # deleting a remote branch pushes no commits
        if remote_sha != ZERO and _exists(root, remote_sha):
            rev_args, label = [f"{remote_sha}..{local_sha}"], f"new commits for {remote_ref}"
        else:  # new branch, or a remote tip we do not have: everything not on a remote yet
            rev_args, label = [local_sha, "--not", "--remotes"], f"commits for {remote_ref} not on any remote"
        code, _data, report = run_check(root, cfg, rev_args, scope_label=label)
        if code:
            print(report.render(), file=sys.stderr)
        worst = max(worst, code)
    if worst:
        print("scrub pre-push: push refused. Fix the commits (scrub git --history --apply, or "
              "amend), then push again. Bypass once: git push --no-verify.", file=sys.stderr)
        return 1
    return 0
