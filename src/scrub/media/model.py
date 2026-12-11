"""Shared vocabulary of the media readers.

Contract: an Item names a piece of metadata by KIND (and, in `detail`, by field NAMES), never
by value. The only values scrub ever handles on purpose are the two it keeps: the orientation
number and the DigitalSourceType URI, and neither is printed.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# Categories decide keep/drop (Policy.drops). IMAGE parts carry the pixels and must come out
# byte-identical; STRUCTURE parts are kept and not reported (JFIF header, VP8X, GIF loop).
PRIVACY = "privacy"        # dropped in every mode
ICC = "icc"                # kept in privacy mode, dropped in full mode
PROVENANCE = "provenance"  # C2PA/JUMBF, DigitalSourceType: kept unless full + provenance=strip
ORIENTATION = "orientation"  # kept in both modes (display correctness, not about a person)
STRUCTURE = "structure"
IMAGE = "image"
KEPT_METADATA = (ICC, PROVENANCE, ORIENTATION)


class MediaError(Exception):
    """The file is malformed, truncated or not understood. It is left untouched (exit 2)."""


class Unsupported(MediaError):
    """A format or feature scrub does not handle yet. Left untouched; skipped, not an error."""


@dataclass(frozen=True)
class Item:
    kind: str       # stable name used in reports and JSON, e.g. "EXIF", "tEXt", "ICC profile"
    category: str
    detail: str = ""  # field names only, e.g. "12 tags: Make, Model, GPSInfo"


@dataclass(frozen=True)
class Part:
    """One segment/chunk/block of a file: bytes data[start:end] and what they are.
    `payload` is the metadata body a rebuild may need (EXIF TIFF bytes, an XMP packet)."""
    item: Item
    start: int
    end: int
    payload: bytes | None = None


@dataclass(frozen=True)
class Policy:
    mode: str = "privacy"     # privacy | full
    provenance: str = "keep"  # keep | strip; strip acts in full mode only

    def drops(self, category: str) -> bool:
        if category == PRIVACY:
            return True
        if category == ICC:
            return self.mode == "full"
        if category == PROVENANCE:
            return self.mode == "full" and self.provenance == "strip"
        return False


@dataclass
class Cleaned:
    format: str
    data: bytes
    removed: list[Item] = field(default_factory=list)
    kept: list[Item] = field(default_factory=list)
