"""The pre-commit hook for staged media, always in privacy mode. `[media] hook` decides:
  off   nothing;
  warn  print what would be removed, commit as is;
  strip clean each staged file in place (backup first, verified), then `git add` it again;
  block refuse the commit while a staged file has metadata to remove.

Contracts:
- What is checked is the STAGED content (the index blob), not the working tree.
- strip only touches a file whose working-tree copy is exactly the staged one; otherwise
  re-adding it would stage unrelated edits, so the commit is refused and nothing changes.
- Fail closed like the other hooks: a broken scrub.toml, or a staged file scrub can't read in
  strip/block mode, refuses the commit (bypass once: git commit --no-verify).
  ASSUMED exception: "ffmpeg not available" and unsupported formats only warn, because the
  machine, not the content, is the problem.
- Messages name fields, never values.
"""

from __future__ import annotations

import sys
from pathlib import Path

from scrub import config, gitx
from scrub.media import run, video
from scrub.media.model import Policy
from scrub.report import safe


def _say(text: str) -> None:
    print("\n".join(safe(line) for line in text.split("\n")), file=sys.stderr)


def _staged(root: Path) -> list[str]:
    out = gitx.out(["diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"], root)
    return [p for p in out.split("\0") if p]


def _same_as_index(root: Path, rel: str) -> bool:
    path = root / rel
    if path.is_symlink() or not path.is_file():
        return False
    index = gitx.out(["rev-parse", f":{rel}"], root).strip()
    work = gitx.out(["hash-object", "--", rel], root).strip()
    return index == work


def run_pre_commit(root: Path) -> int:
    try:
        cfg = config.load(root)
    except config.ConfigError as e:
        _say(f"scrub pre-commit: {e}\nFix scrub.toml (or bypass once: git commit --no-verify).")
        return 1
    mode = cfg.media.hook
    if mode == "off":
        return 0
    policy = Policy("privacy", cfg.media.provenance)
    todo, refuse, notes = [], [], []
    for rel in _staged(root):
        if not cfg.media.matches(rel):
            continue
        same = _same_as_index(root, rel)
        path = root / rel
        if path.suffix.lower() in video.EXTENSIONS:
            if not same:
                notes.append(f"{rel}: video with unstaged changes; not checked")
                continue
            r = run.process_video(path, rel, policy, apply=False, backup=None)
        else:
            blob = gitx.run(["cat-file", "blob", f":{rel}"], root).stdout
            r = run.process_image(path, rel, policy, apply=False, backup=None, data=blob)
        if r.status == "would clean":
            todo.append((rel, r, same))
        elif r.status == "skipped":
            notes.append(f"{rel}: {r.reason}")
        elif r.status == "error":
            (notes if mode == "warn" else refuse).append(f"{rel}: {r.reason}")
    for n in notes:
        _say(f"scrub pre-commit (note): {n}")
    listing = "\n".join(f"  - {rel}: {', '.join(run.unique(i.kind for i in r.removed))}"
                        for rel, r, _ in todo)
    if mode == "warn":
        if todo:
            _say(f"scrub (warn): staged media carry metadata:\n{listing}")
        return 0
    if mode == "block":
        if todo or refuse:
            _say("scrub (block): commit refused; staged media carry metadata:\n" + listing
                 + "".join(f"\n  - {x}" for x in refuse)
                 + "\nClean them: scrub media <paths> --apply, then git add them.")
            return 1
        return 0
    # strip
    dirty = [rel for rel, _r, same in todo if not same]
    if dirty or refuse:
        _say("scrub (strip): commit refused; nothing was changed.\n"
             + "".join(f"  - {rel}: has unstaged changes; stage or discard them first\n"
                       for rel in dirty)
             + "".join(f"  - {x}\n" for x in refuse)
             + "Bypass once: git commit --no-verify")
        return 1
    backup = run.Backup(root)
    failed = []
    for rel, _r, _same in todo:
        r = run.process(root / rel, rel, policy, apply=True, backup=backup)
        if r.status != "cleaned":
            failed.append(f"{rel}: {r.status}: {r.reason}")
            continue
        gitx.run(["add", "--", rel], root)
    if failed:
        _say("scrub (strip): commit refused:\n" + "\n".join(f"  - {x}" for x in failed))
        return 1
    if todo:
        _say(f"scrub (strip): removed from staged media (originals in {backup.dir}):\n{listing}")
    return 0
