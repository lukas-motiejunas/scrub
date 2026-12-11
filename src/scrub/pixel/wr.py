"""The `metadata` backend: the vendored watermarks-remover (scrub/vendor/watermarks_remover).

Contract: called as code, stdlib only, no subprocess. scrub calls the per-format parsers
(strip_png, inspect_png, ...) directly and never inspect_image/clean_image, because those also
run exiftool or c2patool when they happen to be on PATH, and scrub runs no app it did not
install. strip runs in the "less aggressive" mode (strip_all_metadata=False): it drops what
looks like C2PA or AI provenance and leaves the rest to scrub's own privacy strip, which runs
next and keeps the ICC profile and orientation.
"""

from __future__ import annotations

import sys

UPSTREAM = "watermarks-remover (vendored c88e396)"
_FORMATS = ("png", "jpeg", "webp", "gif")
_mod = None


def load():
    """Import the vendored module once. Upstream's common.py reconfigures the std streams to
    UTF-8 when it is imported; scrub puts them back as they were (encoding and errors)."""
    global _mod
    if _mod is None:
        streams = [(s, s.encoding, s.errors) for s in (sys.stdin, sys.stdout, sys.stderr)
                   if s is not None and hasattr(s, "reconfigure")]
        try:
            from scrub.vendor.watermarks_remover import image_meta
        finally:
            for s, enc, err in streams:
                if (s.encoding, s.errors) != (enc, err):
                    try:
                        s.reconfigure(encoding=enc, errors=err)
                    except (OSError, ValueError):
                        pass
        _mod = image_meta
    return _mod


def _fmt(m, data: bytes) -> str:
    fmt = m.detect_format(data)
    if fmt not in _FORMATS:
        raise ValueError(f"watermarks-remover: format {fmt!r} is not handled here")
    return fmt


def strip(data: bytes) -> tuple[bytes, list[str]]:
    """(cleaned bytes, upstream's own action strings)."""
    m = load()
    fmt = _fmt(m, data)
    if fmt == "png":
        return m.strip_png(data, strip_all_text=False)
    if fmt == "jpeg":
        return m.strip_jpeg(data, strip_all_app=False)
    if fmt == "webp":
        return m.strip_webp(data, strip_all_metadata=False)
    return m.strip_gif(data, strip_all_metadata=False)


def inspect(data: bytes) -> list[str]:
    """Upstream's findings for C2PA/AI metadata (empty: it found none)."""
    m = load()
    fmt = _fmt(m, data)
    has_c2pa, has_ai, findings = getattr(m, f"inspect_{fmt}")(data)
    return findings if (has_c2pa or has_ai) else []
