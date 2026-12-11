"""The media half of the pre-commit hook (scrub/hooks.py runs both halves), always in
privacy mode. `[media] hook` decides:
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
- Two steps, so the combined hook keeps "a refused commit changes nothing" across both halves:
  plan() only reads; apply() writes, and runs only when neither half refuses.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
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


@dataclass
class Plan:
    mode: str
    policy: Policy
    todo: list = field(default_factory=list)  # (rel, FileResult, working copy == index)
    refuse: list = field(default_factory=list)  # unreadable, in strip/block mode
    notes: list = field(default_factory=list)

    @property
    def dirty(self) -> list[str]:
        return [rel for rel, _r, same in self.todo if not same]

    @property
    def refuses(self) -> bool:
        if self.mode == "block":
            return bool(self.todo or self.refuse)
        if self.mode == "strip":
            return bool(self.dirty or self.refuse)
        return False

    def listing(self) -> str:
        return "\n".join(f"  - {rel}: {', '.join(run.unique(i.kind for i in r.removed))}"
                         for rel, r, _ in self.todo)


def plan(root: Path, cfg: config.Config) -> Plan:
    """Read-only: what the hook would do with the staged media."""
    p = Plan(cfg.media.hook, Policy("privacy", cfg.media.provenance))
    if p.mode == "off":
        return p
    for rel in _staged(root):
        if not cfg.media.matches(rel):
            continue
        same = _same_as_index(root, rel)
        path = root / rel
        if path.suffix.lower() in video.EXTENSIONS:
            if not same:
                p.notes.append(f"{rel}: video with unstaged changes; not checked")
                continue
            r = run.process_video(path, rel, p.policy, apply=False, backup=None)
        else:
            blob = gitx.run(["cat-file", "blob", f":{rel}"], root).stdout
            r = run.process_image(path, rel, p.policy, apply=False, backup=None, data=blob)
        if r.status == "would clean":
            p.todo.append((rel, r, same))
        elif r.status == "skipped":
            p.notes.append(f"{rel}: {r.reason}")
        elif r.status == "error":
            (p.notes if p.mode == "warn" else p.refuse).append(f"{rel}: {r.reason}")
    return p


def report_refusal(p: Plan, other_refused: bool) -> None:
    """The commit is refused (by this half, the text half, or both); nothing was changed."""
    for n in p.notes:
        _say(f"scrub pre-commit (note): {n}")
    if p.mode == "block" and p.refuses:
        _say("scrub (block): commit refused; staged media carry metadata:\n" + p.listing()
             + "".join(f"\n  - {x}" for x in p.refuse)
             + "\nClean them: scrub media <paths> --apply, then git add them.")
    elif p.mode == "strip" and p.refuses:
        _say("scrub (strip): commit refused; nothing was changed.\n"
             + "".join(f"  - {rel}: has unstaged changes; stage or discard them first\n"
                       for rel in p.dirty)
             + "".join(f"  - {x}\n" for x in p.refuse)
             + "Bypass once: git commit --no-verify")
    elif p.todo and other_refused:
        _say("scrub (media): staged media carry metadata; not stripped, because the commit "
             f"was refused:\n{p.listing()}")


def apply(root: Path, p: Plan) -> int:
    """Called only when neither half of the hook refuses. Returns 1 if a strip failed."""
    for n in p.notes:
        _say(f"scrub pre-commit (note): {n}")
    if p.mode == "warn":
        if p.todo:
            _say(f"scrub (warn): staged media carry metadata:\n{p.listing()}")
        return 0
    if p.mode != "strip" or not p.todo:
        return 0
    backup = run.Backup(root)
    failed = []
    for rel, _r, _same in p.todo:
        r = run.process(root / rel, rel, p.policy, apply=True, backup=backup)
        if r.status != "cleaned":
            failed.append(f"{rel}: {r.status}: {r.reason}")
            continue
        gitx.run(["add", "--", rel], root)
    if failed:
        _say("scrub (strip): commit refused:\n" + "\n".join(f"  - {x}" for x in failed))
        return 1
    _say(f"scrub (strip): removed from staged media (originals in {backup.dir}):\n{p.listing()}")
    return 0
