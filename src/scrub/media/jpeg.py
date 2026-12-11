"""JPEG: walk the marker segments; metadata segments are dropped whole, everything that
carries the image (DQT, DHT, SOFn, DRI, SOS + entropy-coded data, EOI) is copied byte for byte.

Rulebook: ITU T.81 (JPEG), JFIF 1.02, EXIF 2.32 (APP1), XMP part 3 (APP1), ICC.1 (APP2),
Photoshop IRB (APP13), JPEG XT / C2PA JUMBF (APP11 "JP"), Adobe (APP14).
Orientation is never applied to the pixels: a lossless rotation needs a DCT-domain transform
(jpegtran), which scrub does not have. Instead a one-field EXIF keeps it (see images.py).
"""

from __future__ import annotations

import struct

from scrub.media import exif, xmp
from scrub.media.model import (ICC, IMAGE, PRIVACY, PROVENANCE, STRUCTURE, Item, MediaError,
                               Part)

FORMAT = "jpeg"
EXIF_ID = b"Exif\x00\x00"
XMP_ID = b"http://ns.adobe.com/xap/1.0/\x00"
XMP_EXT_ID = b"http://ns.adobe.com/xmp/extension/\x00"
_STANDALONE = set(range(0xD0, 0xD8)) | {0x01}  # RSTn, TEM: no length field


def _segment(marker: int, payload: bytes) -> bytes:
    if len(payload) + 2 > 0xFFFF:
        raise MediaError("segment too large for JPEG")
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def exif_part(tiff: bytes) -> bytes:
    return _segment(0xE1, EXIF_ID + tiff)


def xmp_part(packet: bytes) -> bytes:
    return _segment(0xE1, XMP_ID + packet)


def _classify(marker: int, payload: bytes) -> tuple[Item, bytes | None]:
    n = marker - 0xE0
    if marker == 0xE0:
        if payload.startswith(b"JFIF\x00"):
            thumb = len(payload) >= 14 and (payload[12] or payload[13])
            return (Item("JFIF thumbnail", PRIVACY) if thumb else Item("JFIF", STRUCTURE)), None
        if payload.startswith(b"JFXX\x00"):
            return Item("JFIF thumbnail", PRIVACY), None
    elif marker == 0xE1:
        if payload.startswith(EXIF_ID):
            body = payload[len(EXIF_ID):]
            return exif.item(body), body
        if payload.startswith(XMP_ID):
            body = payload[len(XMP_ID):]
            return xmp.item(body), body
        if payload.startswith(XMP_EXT_ID):
            return Item("XMP extension", PRIVACY), None
    elif marker == 0xE2:
        if payload.startswith(b"ICC_PROFILE\x00"):
            return Item("ICC profile", ICC), None
        if payload.startswith(b"MPF\x00"):
            return Item("MPF", PRIVACY, "multi-picture index"), None
        if payload.startswith(b"FPXR"):
            return Item("FlashPix", PRIVACY), None
    elif marker == 0xEB and payload.startswith(b"JP"):
        return Item("C2PA/JUMBF", PROVENANCE), None
    elif marker == 0xED and payload.startswith(b"Photoshop 3.0\x00"):
        return Item("IPTC/Photoshop", PRIVACY), None
    elif marker == 0xEE and payload.startswith(b"Adobe"):
        return Item("Adobe APP14", STRUCTURE), None  # colour transform: needed to decode
    elif marker == 0xFE:
        return Item("comment", PRIVACY), None
    if 0xE0 <= marker <= 0xEF:
        return Item(f"vendor APP{n}", PRIVACY), None
    return Item(f"marker {marker:02X}", IMAGE), None


def parse(data: bytes) -> list[Part]:
    n = len(data)
    if data[:3] != b"\xff\xd8\xff":
        raise MediaError("not a JPEG (no SOI marker)")
    parts = [Part(Item("SOI", IMAGE), 0, 2)]
    i, saw_sos = 2, False
    while True:
        start = i
        if i >= n:
            raise MediaError("truncated: the file ends before the EOI marker")
        if data[i] != 0xFF:
            raise MediaError(f"expected a marker at byte {i}")
        while i + 1 < n and data[i + 1] == 0xFF:
            i += 1  # fill bytes belong to the next segment and are kept with it
        if i + 1 >= n:
            raise MediaError("truncated inside a marker")
        marker = data[i + 1]
        if marker == 0xD9:
            parts.append(Part(Item("EOI", IMAGE), start, i + 2))
            i += 2
            break
        if marker == 0xD8:
            raise MediaError("a second SOI marker: not a single JPEG stream")
        if marker in _STANDALONE:
            parts.append(Part(Item(f"marker {marker:02X}", IMAGE), start, i + 2))
            i += 2
            continue
        if i + 4 > n:
            raise MediaError("truncated segment header")
        length = struct.unpack_from(">H", data, i + 2)[0]
        end = i + 2 + length
        if length < 2 or end > n:
            raise MediaError(f"truncated: segment {marker:02X} runs past the end of the file")
        if marker == 0xDA:  # SOS: entropy-coded data follows until a real marker
            saw_sos = True
            j = end
            while True:
                k = data.find(b"\xff", j)
                if k < 0 or k + 1 >= n:
                    raise MediaError("truncated: the scan data has no end marker")
                nxt = data[k + 1]
                if nxt == 0x00 or 0xD0 <= nxt <= 0xD7:
                    j = k + 2  # byte stuffing or a restart marker: still scan data
                    continue
                end = k
                break
            parts.append(Part(Item("scan", IMAGE), start, end))
            i = end
            continue
        item, payload = _classify(marker, data[i + 4:end])
        parts.append(Part(item, start, end, payload))
        i = end
    if not saw_sos:
        raise MediaError("no image data (no SOS segment)")
    if i < n:
        parts.append(Part(Item("trailing data", PRIVACY, f"{n - i} bytes after EOI"), i, n))
    return parts


def replacement(part: Part, data: bytes) -> bytes | None:
    """What to write in place of a dropped part (None: nothing). A JFIF header that carried a
    thumbnail keeps its density fields, minus the thumbnail (a thumbnail can show the uncropped
    picture)."""
    seg = data[part.start:part.end]
    k = seg.find(b"\xff\xe0")
    if part.item.kind == "JFIF thumbnail" and k >= 0 and seg[k + 4:k + 9] == b"JFIF\x00":
        return _segment(0xE0, seg[k + 4:k + 16] + b"\x00\x00")
    return None


def finish(out: bytes, original: bytes) -> bytes:
    return out
