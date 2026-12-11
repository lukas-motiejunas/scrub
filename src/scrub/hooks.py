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

Modes, read from scrub.toml at every run:
  commit-msg  `hook`: off | warn | strip | block. Message rules (msgfilter) plus the chars
              engine on the message, in `[chars] mode` (safe fixes only in strip mode).
  pre-commit  ONE hook, two halves, each with its own mode:
              text: every staged text file through textfiles.clean_file (chars + docs
              boilerplate). A bidi control or stray tag character ALWAYS refuses the commit
              (Trojan Source: a human must look at it; even `[chars] mode = "off"` does not
              hide it). The rest follows `[docs] hook`: warn | strip (fix the staged blobs,
              re-stage) | block.
              media: staged media in privacy mode (scrub/media/hook.py), `[media] hook`:
              off | warn | strip | block.
              Contract: both halves are planned read-only first. If either refuses, the commit
              is refused, both are reported, and NOTHING is changed (no half strips). Only
              then does media strip, then text strip.
  pre-push    `scrub check` on the commits being pushed: messages, paths, and the text of the
              files they add or modify. Uninstall the hooks to stop it.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from scrub import __version__, chars, config, docs_cmd, gitx, textfiles
from scrub.check import run_check
from scrub.media import hook as media_hook
from scrub.report import Report, safe

MARKER = "scrub-hook v1"
HOOKS = ("commit-msg", "pre-commit", "pre-push")
# Many repos already have a pre-commit hook (the pre-commit framework), so a foreign one is
# skipped and reported instead of failing the whole install. pre-push still checks the text
# and media of every pushed commit, so the Trojan Source refusal survives the skip.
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
            r.protected.append(((d / h).as_posix(), "not installed by scrub; left alone. The "
                                "text and media pre-commit checks are NOT installed: chain "
                                "`scrub hook run pre-commit` by hand (pre-push still checks)"))
            continue
        (d / h).write_text(launcher(h), encoding="utf-8", newline="\n")
        os.chmod(d / h, 0o755)
        r.changed.append((f"wrote {(d / h).as_posix()}", "launcher"))
    cfg = config.load(root)
    r.lines.append(f"commit-msg mode: {cfg.hook} (from {cfg.source}; read at every commit)")
    r.lines.append(f"pre-commit: staged text files; bidi/tag characters always refuse; the rest: "
                   f"{cfg.docs.hook} ([docs] hook)")
    r.lines.append(f"pre-commit: staged media, privacy mode: {cfg.media.hook} ([media] hook)")
    r.lines.append("pre-push: refuses a push whose new commits have findings (scrub check).")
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
    # chars first (as prose), then the message rules, as `scrub text -` does. surrogateescape:
    # a non-UTF-8 byte stays exactly as it was.
    found = chars.scan(head.decode("utf-8", "surrogateescape"), cfg.chars.policy())
    fixed = found.text.encode("utf-8", "surrogateescape")
    result = cfg.cleaner().clean(fixed)
    hits = [f for f in found.findings if f.counts]
    if not result.changed and not hits:
        return 0
    lines = [f"  - {safe(line)}   ({rule})" for _k, rule, line in result.removed]
    would = cfg.hook != "strip"
    lines += ["  - " + f.render("message", would=would) for f in hits]
    removed = "\n".join(lines)
    if cfg.hook == "warn":
        print(f"scrub (warn): would remove from this commit message:\n{removed}", file=sys.stderr)
        return 0
    if cfg.hook == "block":
        print(f"scrub (block): commit refused; the message contains:\n{removed}\n"
              "Remove those lines, or set hook = \"strip\" in scrub.toml.", file=sys.stderr)
        return 1
    new = result.message
    if new == head:  # only findings that the chars mode reports and does not fix
        print(f"scrub (strip): found in the commit message, left as is ([chars] mode = "
              f"{cfg.chars.mode}):\n{removed}", file=sys.stderr)
        return 0
    if tail and not new.endswith(b"\n"):
        new += b"\n"
    msg_file.write_bytes(new + tail)
    print(f"scrub (strip): removed from the commit message:\n{removed}", file=sys.stderr)
    return 0


def run_pre_commit(root: Path) -> int:
    try:
        cfg = config.load(root)
    except config.ConfigError as e:
        print(f"scrub pre-commit: {safe(str(e))}\nCommit refused; fix scrub.toml (or bypass "
              "once: git commit --no-verify).", file=sys.stderr)
        return 1
    ts = textfiles.scan(root, cfg, "index")
    media = media_hook.plan(root, cfg)
    mode = cfg.docs.hook
    text_refuses = bool(ts.with_findings) and (bool(ts.blocking) or mode == "block")
    if text_refuses or media.refuses:
        if ts.with_findings:
            _text_refusal(ts, mode, by_media=not text_refuses)
        media_hook.report_refusal(media, other_refused=text_refuses)
        return 1
    if media_hook.apply(root, media):
        return 1  # a media strip failed; the text half is left untouched
    if not ts.with_findings:
        return 0
    details = "\n".join(safe(x) for x in docs_cmd.detail_lines(ts, include_noted=False,
                                                                 would=mode != "strip"))
    if mode == "warn":
        print(f"{details}\nscrub pre-commit (warn): committed as staged; `scrub docs --staged "
              "--apply` would fix the above.", file=sys.stderr)
        return 0
    targets = ts.changed
    left = textfiles.restage(root, targets) if targets else []
    msg = [details, f"scrub pre-commit (strip): cleaned and re-staged {len(targets)} file(s)."]
    msg += [f"  {safe(p)}: working-tree copy has other edits; left as is (only the staged "
            "copy was cleaned)" for p in left]
    print("\n".join(msg), file=sys.stderr)
    return 0


def _text_refusal(ts: textfiles.TextScan, mode: str, by_media: bool) -> None:
    details = "\n".join(safe(x) for x in docs_cmd.detail_lines(ts, include_noted=False,
                                                                 would=True))
    if ts.blocking:
        print(f"{details}\nscrub pre-commit: commit refused: bidi control or tag character in "
              "a staged file (BLOCKING: the Trojan Source class; a human must look).\n"
              "Look at each one, then remove them: scrub docs --staged --apply (or by hand), "
              "and commit again.", file=sys.stderr)
    elif not by_media:  # mode == "block"
        print(f"{details}\nscrub pre-commit (block): commit refused. Fix: scrub docs --staged "
              "--apply, review, commit again.", file=sys.stderr)
    else:
        print(f"{details}\nscrub pre-commit ({mode}): text not fixed, because the media check "
              "below refused the commit.", file=sys.stderr)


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
