"""EXIF (TIFF structure) reader: tag NAMES for the report, the Orientation value to keep, and
the one-field EXIF scrub writes back.

Rulebook: TIFF 6.0 / EXIF 2.32 IFD layout. Every offset is bounds-checked; a loop of IFDs or a
pointer outside the data is a MediaError, never an exception from slicing.
"""

from __future__ import annotations

import struct

from scrub.media.model import ORIENTATION as KEEP, PRIVACY, Item, MediaError

ORIENTATION = 0x0112
_SUB_IFDS = {0x8769: "ExifIFD", 0x8825: "GPSInfo", 0xA005: "InteropIFD"}

# Names shown in reports. Unknown tags are only counted. Values are never read except Orientation.
NAMES = {
    0x010E: "ImageDescription", 0x010F: "Make", 0x0110: "Model", 0x0112: "Orientation",
    0x0131: "Software", 0x0132: "DateTime", 0x013B: "Artist", 0x013C: "HostComputer",
    0x8298: "Copyright", 0x8769: "ExifIFD", 0x8825: "GPSInfo", 0x9003: "DateTimeOriginal",
    0x9004: "DateTimeDigitized", 0x9010: "OffsetTime", 0x927C: "MakerNote",
    0x9286: "UserComment", 0xA005: "InteropIFD", 0xA420: "ImageUniqueID",
    0xA430: "CameraOwnerName", 0xA431: "BodySerialNumber", 0xA432: "LensSpecification",
    0xA433: "LensMake", 0xA434: "LensModel", 0xA435: "LensSerialNumber", 0x9C9B: "XPTitle",
    0x9C9C: "XPComment", 0x9C9D: "XPAuthor", 0x9C9E: "XPKeywords", 0x9C9F: "XPSubject",
    0xC71B: "PreviewDateTime", 0xC62F: "CameraSerialNumber",
}


class Exif:
    def __init__(self, tiff: bytes):
        if len(tiff) < 8 or tiff[:4] not in (b"II*\x00", b"MM\x00*"):
            raise MediaError("EXIF is not a TIFF structure")
        self.tiff = tiff
        self.e = "<" if tiff[:2] == b"II" else ">"
        self.tags: list[tuple[str, int]] = []  # (ifd name, tag)
        self.orientation: int | None = None
        self.has_thumbnail = False
        seen: set[int] = set()
        first = self._u32(4)
        next_ifd = self._ifd("IFD0", first, seen)
        if next_ifd:
            self.has_thumbnail = True
            self._ifd("IFD1", next_ifd, seen)

    def _u16(self, at: int) -> int:
        if at + 2 > len(self.tiff):
            raise MediaError("EXIF offset out of range")
        return struct.unpack_from(self.e + "H", self.tiff, at)[0]

    def _u32(self, at: int) -> int:
        if at + 4 > len(self.tiff):
            raise MediaError("EXIF offset out of range")
        return struct.unpack_from(self.e + "I", self.tiff, at)[0]

    def _ifd(self, name: str, at: int, seen: set[int]) -> int:
        if at in seen or at < 8:
            raise MediaError("EXIF IFD loop or bad offset")
        seen.add(at)
        count = self._u16(at)
        if at + 2 + 12 * count + 4 > len(self.tiff):
            raise MediaError("EXIF IFD runs past the end")
        for k in range(count):
            e = at + 2 + 12 * k
            tag, typ = self._u16(e), self._u16(e + 2)
            self.tags.append((name, tag))
            if name == "IFD0" and tag == ORIENTATION and typ == 3:
                value = self._u16(e + 8)
                self.orientation = value if 1 <= value <= 8 else None
            if tag in _SUB_IFDS:
                self._ifd(_SUB_IFDS[tag], self._u32(e + 8), seen)
        return self._u32(at + 2 + 12 * count)

    def orientation_only(self) -> bool:
        return self.tags == [("IFD0", ORIENTATION)] and not self.has_thumbnail

    def summary(self) -> str:
        names = []
        for _ifd, tag in self.tags:
            n = NAMES.get(tag)
            if n and n not in names:
                names.append(n)
        if self.has_thumbnail:
            names.append("thumbnail")
        other = sum(1 for _i, t in self.tags if t not in NAMES)
        tail = f", {other} other" if other else ""
        return f"{len(self.tags)} tags: {', '.join(names)}{tail}"


def minimal(orientation: int) -> bytes:
    """A big-endian TIFF with one IFD holding only Orientation (SHORT), no next IFD."""
    if not 1 <= orientation <= 8:
        raise ValueError(orientation)
    entry = struct.pack(">HHIHH", ORIENTATION, 3, 1, orientation, 0)
    return b"MM\x00*" + struct.pack(">I", 8) + struct.pack(">H", 1) + entry + struct.pack(">I", 0)


def item(tiff: bytes, kind: str = "EXIF") -> Item:
    """Classify an EXIF body: the one-field orientation EXIF scrub writes is kept; any other
    EXIF is privacy. An unreadable one is still privacy (and the rebuild refuses the file,
    because its orientation can't be carried over)."""
    try:
        ex = Exif(tiff)
    except MediaError:
        return Item(kind, PRIVACY, "unreadable")
    if ex.orientation_only():
        return Item("orientation", KEEP)
    return Item(kind, PRIVACY, ex.summary())


def orientation_of(tiff: bytes) -> int | None:
    try:
        return Exif(tiff).orientation
    except MediaError as e:
        raise MediaError(f"EXIF cannot be parsed ({e}), so its orientation can't be kept; "
                         "left untouched") from None
