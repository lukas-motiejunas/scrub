"""The `[media]` table of scrub.toml: parse, validate, render for `scrub init`.

Contract (same rulebook as scrub/config.py): an unknown key or a wrong value is an error,
never a guess. `provenance = "strip"` without a `provenance_reason` is an error, because the
reason is printed in every report that strips provenance.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MODES = ("privacy", "full")
HOOK_MODES = ("off", "warn", "strip", "block")  # "off" is ASSUMED, to match the top-level hook
PROVENANCE = ("keep", "strip")
PIXEL = ("off", "reencode", "wmr")  # off: pixels are never touched (the default)

MEDIA_DEFAULTS: dict = {
    "include": ["**/*.{jpg,jpeg,png,webp,gif,mp4,mov,m4a,mkv,webm,mp3}"],
    "mode": "privacy",
    "hook": "strip",
    "provenance": "keep",
    "pixel": "off",
}
_KNOWN = set(MEDIA_DEFAULTS) | {"provenance_reason"}

_RENDER = """
[media]
# `scrub media [paths]` strips photo/video metadata. Images: pure Python, pixels untouched.
# Video/audio: ffmpeg stream copy (found on PATH, else in WSL), streams verified unchanged.
# Matched against paths relative to the repo root, case-insensitively; {a,b} alternatives.
include = ["**/*.{jpg,jpeg,png,webp,gif,mp4,mov,m4a,mkv,webm,mp3}"]
# privacy: drop EXIF/XMP/IPTC/comments, keep the ICC profile and the orientation.
# full: also drop the ICC profile.
mode = "privacy"
# pre-commit hook for staged media (privacy mode): off | warn | strip | block.
hook = "strip"
# C2PA manifests and IPTC DigitalSourceType are kept. "strip" drops them in full mode only
# and needs provenance_reason, which every report prints.
provenance = "keep"
# provenance_reason = "profile openly labelled as AI"
# pixel: off | reencode | wmr. Only `scrub media` reads it (never check or the hooks).
# off: the pixels are never touched. reencode: see [reencode]. wmr: see [wmr] (needs a reason).
pixel = "off"
"""


@dataclass(frozen=True)
class MediaConfig:
    include: tuple[str, ...]
    mode: str
    hook: str
    provenance: str
    provenance_reason: str
    pixel: str = "off"

    def matches(self, rel_posix: str) -> bool:
        return any(rx.fullmatch(rel_posix) for rx in _compiled(self.include))


def parse(data) -> MediaConfig:
    if not isinstance(data, dict):
        raise ValueError("[media] must be a table")
    unknown = sorted(set(data) - _KNOWN)
    if unknown:
        raise ValueError(f"[media]: unknown key(s) {', '.join(unknown)}; known: "
                         f"{', '.join(sorted(_KNOWN))}")
    include = data.get("include", MEDIA_DEFAULTS["include"])
    if not isinstance(include, list) or not all(isinstance(x, str) and x for x in include):
        raise ValueError(f"[media] include must be a list of non-empty strings, got {include!r}")
    for key, allowed in (("mode", MODES), ("hook", HOOK_MODES), ("provenance", PROVENANCE),
                         ("pixel", PIXEL)):
        v = data.get(key, MEDIA_DEFAULTS[key])
        if v not in allowed:
            raise ValueError(f"[media] {key} must be one of {' | '.join(allowed)}, got {v!r}")
    reason = data.get("provenance_reason", "")
    if not isinstance(reason, str):
        raise ValueError("[media] provenance_reason must be a string")
    provenance = data.get("provenance", MEDIA_DEFAULTS["provenance"])
    if provenance == "strip" and not reason.strip():
        raise ValueError('[media] provenance = "strip" needs provenance_reason (it is printed '
                         "in every report that strips provenance)")
    cfg = MediaConfig(tuple(include), data.get("mode", MEDIA_DEFAULTS["mode"]),
                      data.get("hook", MEDIA_DEFAULTS["hook"]), provenance, reason.strip(),
                      data.get("pixel", MEDIA_DEFAULTS["pixel"]))
    _compiled(cfg.include)  # validate the globs now
    return cfg


def render() -> str:
    return _RENDER


# ---- include globs ----
# Rulebook: `*` and `?` stay inside one path segment, `**/` matches zero or more directories,
# `{a,b}` expands (nesting allowed), everything else is literal. Case-insensitive, because
# cameras write IMG_0001.JPG and Windows/macOS file systems don't care about case.

def expand_braces(pattern: str) -> list[str]:
    start = pattern.find("{")
    if start < 0:
        if "}" in pattern:
            raise ValueError(f"[media] include {pattern!r}: unbalanced '}}'")
        return [pattern]
    depth = 0
    for end in range(start, len(pattern)):
        depth += {"{": 1, "}": -1}.get(pattern[end], 0)
        if depth == 0:
            break
    else:
        raise ValueError(f"[media] include {pattern!r}: unbalanced '{{'")
    body, parts, level, last = pattern[start + 1:end], [], 0, 0
    for i, ch in enumerate(body):
        level += {"{": 1, "}": -1}.get(ch, 0)
        if ch == "," and level == 0:
            parts.append(body[last:i])
            last = i + 1
    parts.append(body[last:])
    rest = pattern[end + 1:]
    return [x for part in parts for x in expand_braces(pattern[:start] + part + rest)]


def glob_regex(pattern: str) -> re.Pattern:
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out), re.IGNORECASE | re.DOTALL)


_CACHE: dict[tuple[str, ...], list[re.Pattern]] = {}


def _compiled(include: tuple[str, ...]) -> list[re.Pattern]:
    if include not in _CACHE:
        _CACHE[include] = [glob_regex(p.lstrip("/")) for pat in include
                           for p in expand_braces(pat)]
    return _CACHE[include]
