"""GIF: drop comment and application extensions, except the loop count (NETSCAPE2.0 and its
alias ANIMEXTS1.0). Image descriptors, colour tables, LZW data, graphic-control and
plain-text extensions are copied byte for byte.

Rulebook: GIF89a specification; XMP part 3 ("XMP DataXMP" application extension);
ASSUMED: an application extension whose identifier starts with "C2PA" is a C2PA manifest.
Not supported yet: keeping a DigitalSourceType that sits in a GIF's XMP (the file is skipped).
"""

from __future__ import annotations

from scrub.media import xmp
from scrub.media.model import (IMAGE, PRIVACY, PROVENANCE, STRUCTURE, Item, MediaError, Part,
                               Unsupported)

FORMAT = "gif"
_LOOP_IDS = (b"NETSCAPE2.0", b"ANIMEXTS1.0")


def exif_part(tiff: bytes) -> bytes:  # GIF has no EXIF
    raise MediaError("GIF has no EXIF")


def xmp_part(packet: bytes) -> bytes:
    raise Unsupported("GIF: keeping DigitalSourceType from XMP is not supported yet")


def _sub_blocks(data: bytes, i: int) -> int:
    """Index just after the block terminator of the sub-block chain starting at i."""
    n = len(data)
    while True:
        if i >= n:
            raise MediaError("truncated inside a data sub-block chain")
        size = data[i]
        i += 1
        if size == 0:
            return i
        i += size


def parse(data: bytes) -> list[Part]:
    if data[:6] not in (b"GIF87a", b"GIF89a") or len(data) < 13:
        raise MediaError("not a GIF (bad header)")
    packed = data[10]
    i = 13 + (3 * (2 << (packed & 7)) if packed & 0x80 else 0)
    if i > len(data):
        raise MediaError("truncated global colour table")
    parts = [Part(Item("header", IMAGE), 0, i)]
    n, saw_image = len(data), False
    while True:
        if i >= n:
            raise MediaError("truncated: the file ends before the GIF trailer")
        intro = data[i]
        if intro == 0x3B:
            parts.append(Part(Item("trailer", IMAGE), i, i + 1))
            i += 1
            break
        if intro == 0x2C:
            if i + 10 > n:
                raise MediaError("truncated image descriptor")
            p = data[i + 9]
            j = i + 10 + (3 * (2 << (p & 7)) if p & 0x80 else 0)
            end = _sub_blocks(data, j + 1)  # +1: the LZW minimum code size byte
            parts.append(Part(Item("image", IMAGE), i, end))
            saw_image = True
            i = end
            continue
        if intro != 0x21 or i + 2 > n:
            raise MediaError(f"unknown block 0x{intro:02X} at byte {i}")
        label = data[i + 1]
        end = _sub_blocks(data, i + 2)
        if label in (0xF9, 0x01):  # graphic control, plain text: part of the picture
            item = Item("extension", IMAGE)
        elif label == 0xFE:
            item = Item("comment", PRIVACY)
        elif label == 0xFF:
            ident = data[i + 3:i + 14] if data[i + 2] == 11 else b""
            if ident in _LOOP_IDS:
                item = Item("loop count", STRUCTURE)
            elif ident == b"XMP DataXMP":
                packet = data[i + 14:end]
                parts.append(Part(xmp.item(packet), i, end, packet))
                i = end
                continue
            elif ident.startswith(b"C2PA"):
                item = Item("C2PA/JUMBF", PROVENANCE)
            else:
                item = Item("application extension", PRIVACY)
        else:
            raise MediaError(f"unknown extension label 0x{label:02X}")
        parts.append(Part(item, i, end))
        i = end
    if not saw_image:
        raise MediaError("no image data")
    if i < n:
        parts.append(Part(Item("trailing data", PRIVACY, f"{n - i} bytes after the trailer"), i, n))
    return parts


def replacement(part: Part, data: bytes) -> bytes | None:
    return None


def finish(out: bytes, original: bytes) -> bytes:
    return out
