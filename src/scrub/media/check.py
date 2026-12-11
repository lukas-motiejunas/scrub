"""Media findings for `scrub check` (and so for the pre-push hook): read-only.

Scope: the candidate paths `scrub check` already chose (tracked files, or files added or
modified in a range) that match `[media] include`. ASSUMED: the working-tree copy of each is
read (ffprobe needs a file); the report says so. A file that would change under the
configured mode is a finding; an unreadable or unsupported one is listed as skipped, not an
error, because exit 2 is kept for configuration errors.
"""

from __future__ import annotations

from pathlib import Path

from scrub.config import Config
from scrub.media import run
from scrub.media.model import Policy

SCOPE = "working-tree copies of the media paths in scope"
HINT = "Fix media metadata: scrub media --apply      (backs up to .scrub/backup first)"


def scan(root: Path, cfg: Config, candidates: list[str]) -> tuple[list[dict], list[dict]]:
    policy = Policy(cfg.media.mode, cfg.media.provenance)
    hits: dict[str, list[str]] = {}
    skipped: list[dict] = []
    for rel in candidates:
        path = root / rel
        if not cfg.media.matches(rel) or path.is_symlink() or not path.is_file():
            continue
        r = run.process(path, rel, policy, apply=False, backup=None)
        if r.status == "would clean":
            hits[rel] = run.unique(i.kind for i in r.removed)
        elif r.status in ("skipped", "error"):
            skipped.append({"what": f"media {rel}", "why": r.reason, "paths": [rel]})
    findings = []
    if hits:
        findings.append({"kind": "media", "rule": f"[media] metadata ({cfg.media.mode} mode)",
                         "paths": sorted(hits), "fields": hits})
    return findings, skipped
