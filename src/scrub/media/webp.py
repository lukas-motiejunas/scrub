"""WebP: filter RIFF chunks, then rewrite the VP8X flags and the RIFF size to match.

Rulebook: Google "WebP Container Specification" (RIFF, VP8X flags byte = Rsv:2 I L E X A R:
ICC 0x20, alpha 0x10, EXIF 0x08, XMP 0x04, animation 0x02); C2PA spec for the 'C2PA' chunk.
The EXIF chunk holds a bare TIFF; some writers prefix "Exif\\0\\0", which is accepted on read.
"""

from __future__ import annotations

import struct

from scrub.media import exif, xmp
from scrub.media.model import (ICC, IMAGE, PRIVACY, PROVENANCE, STRUCTURE, Item, MediaError,
                               Part)

FORMAT = "webp"
F_ICC, F_EXIF, F_XMP = 0x20, 0x08, 0x04
_IMAGE = {b"VP8 ", b"VP8L", b"ALPH", b"ANIM", b"ANMF"}


def _chunk(fourcc: bytes, body: bytes) -> bytes:
    return fourcc + struct.pack("<I", len(body)) + body + (b"\x00" if len(body) & 1 else b"")


def exif_part(tiff: bytes) -> bytes:
    return _chunk(b"EXIF", tiff)


def xmp_part(packet: bytes) -> bytes:
    return _chunk(b"XMP ", packet)


def _classify(fourcc: bytes, body: bytes) -> tuple[Item, bytes | None]:
    if fourcc in _IMAGE:
        return Item(fourcc.decode().strip(), IMAGE), None
    if fourcc == b"VP8X":
        return Item("VP8X", STRUCTURE), None
    if fourcc == b"ICCP":
        return Item("ICC profile", ICC), None
    if fourcc == b"EXIF":
        tiff = body[6:] if body.startswith(b"Exif\x00\x00") else body
        return exif.item(tiff), tiff
    if fourcc == b"XMP ":
        return xmp.item(body), body
    if fourcc == b"C2PA":
        return Item("C2PA/JUMBF", PROVENANCE), None
    return Item(f"chunk {fourcc.decode('latin-1')}", PRIVACY), None


def parse(data: bytes) -> list[Part]:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise MediaError("not a WebP (no RIFF/WEBP header)")
    riff_end = 8 + struct.unpack_from("<I", data, 4)[0]
    if riff_end > len(data):
        raise MediaError("truncated: the RIFF size is larger than the file")
    parts = [Part(Item("RIFF header", STRUCTURE), 0, 12)]
    i = 12
    while i < riff_end:
        if i + 8 > riff_end:
            raise MediaError("truncated chunk header")
        fourcc = data[i:i + 4]
        size = struct.unpack_from("<I", data, i + 4)[0]
        end = i + 8 + size + (size & 1)
        if i + 8 + size > riff_end:
            raise MediaError(f"truncated: chunk {fourcc!r} runs past the RIFF end")
        item, payload = _classify(fourcc, data[i + 8:i + 8 + size])
        parts.append(Part(item, i, min(end, riff_end), payload))
        i = end
    if not any(p.item.category == IMAGE for p in parts):
        raise MediaError("no image data (no VP8/VP8L chunk)")
    if riff_end < len(data):
        parts.append(Part(Item("trailing data", PRIVACY, f"{len(data) - riff_end} bytes after "
                                "the RIFF chunk"), riff_end, len(data)))
    return parts


def replacement(part: Part, data: bytes) -> bytes | None:
    return None


def finish(out: bytes, original: bytes) -> bytes:
    """Recompute the RIFF size and the VP8X ICC/EXIF/XMP flags from the chunks that remain."""
    buf = bytearray(out)
    struct.pack_into("<I", buf, 4, len(buf) - 8)
    present, vp8x, i = set(), None, 12
    while i + 8 <= len(buf):
        fourcc = bytes(buf[i:i + 4])
        size = struct.unpack_from("<I", buf, i + 4)[0]
        present.add(fourcc)
        if fourcc == b"VP8X":
            vp8x = i + 8
        i += 8 + size + (size & 1)
    if vp8x is not None:
        flags = buf[vp8x] & ~(F_ICC | F_EXIF | F_XMP)
        flags |= (F_ICC if b"ICCP" in present else 0) | (F_EXIF if b"EXIF" in present else 0)
        flags |= F_XMP if b"XMP " in present else 0
        buf[vp8x] = flags
    return bytes(buf)
