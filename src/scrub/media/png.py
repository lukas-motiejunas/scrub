"""PNG: filter chunks. Critical chunks and the colour/size ancillaries are copied byte for byte.

Rulebook: PNG 3rd edition (W3C 2025) chunk table; eXIf per the PNG extensions register;
caBX = C2PA JUMBF box. Every chunk CRC is checked on read: a mismatch means a damaged file,
which is left untouched rather than "repaired".
Unknown ancillary chunks are dropped (ASSUMED: like JPEG vendor APPn); an unknown CRITICAL
chunk means scrub does not understand the file, so it is left untouched.
"""

from __future__ import annotations

import struct
import zlib

from scrub.media import exif, xmp
from scrub.media.model import (ICC, IMAGE, PRIVACY, PROVENANCE, STRUCTURE, Item, MediaError,
                               Part)

FORMAT = "png"
MAX_TEXT = 16 << 20  # a compressed iTXt is inflated at most this far (decompression bombs)
SIGNATURE = b"\x89PNG\r\n\x1a\n"
XMP_KEYWORD = b"XML:com.adobe.xmp"
_CRITICAL = {b"IHDR", b"PLTE", b"IDAT", b"IEND"}
# Kept: they change how pixels are shown or animated, and say nothing about a person.
_KEEP = {b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"sBIT", b"bKGD", b"hIST", b"pHYs", b"sPLT",
         b"cICP", b"mDCV", b"mDCv", b"cLLI", b"cLLi", b"acTL", b"fcTL", b"fdAT"}


def chunk(ctype: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + ctype + body + struct.pack(">I", zlib.crc32(ctype + body))


def exif_part(tiff: bytes) -> bytes:
    return chunk(b"eXIf", tiff)


def xmp_part(packet: bytes) -> bytes:
    return chunk(b"iTXt", XMP_KEYWORD + b"\x00\x00\x00\x00\x00" + packet)


def _itxt_text(body: bytes) -> tuple[bytes, bytes | None]:
    """(keyword, text) of an iTXt chunk; text is None when it can't be decoded."""
    keyword, _, rest = body.partition(b"\x00")
    if len(rest) < 2:
        return keyword, None
    compressed, rest = rest[0], rest[2:]
    _lang, _, rest = rest.partition(b"\x00")
    _translated, _, text = rest.partition(b"\x00")
    if compressed:
        d = zlib.decompressobj()
        try:
            text = d.decompress(text, MAX_TEXT)
        except zlib.error:
            return keyword, None
        if d.unconsumed_tail:  # larger than MAX_TEXT: treated as unreadable (still dropped)
            return keyword, None
    return keyword, text


def _keyword(body: bytes) -> str:
    """The chunk's keyword is a field NAME (Latin-1, 1-79 chars per spec); shown, shortened."""
    return body.partition(b"\x00")[0][:40].decode("latin-1")


def _classify(ctype: bytes, body: bytes) -> tuple[Item, bytes | None]:
    if ctype in _CRITICAL:
        return Item(ctype.decode(), IMAGE), None
    if ctype in _KEEP:
        return Item(ctype.decode(), STRUCTURE), None
    if ctype == b"iCCP":
        return Item("ICC profile", ICC), None
    if ctype == b"caBX":
        return Item("C2PA/JUMBF", PROVENANCE), None
    if ctype == b"eXIf":
        return exif.item(body, "eXIf"), body
    if ctype == b"iTXt":
        keyword, text = _itxt_text(body)
        if keyword == XMP_KEYWORD and text is not None:
            return xmp.item(text), text
        return Item("iTXt", PRIVACY, _keyword(body)), None
    if ctype in (b"tEXt", b"zTXt"):
        return Item(ctype.decode(), PRIVACY, _keyword(body)), None
    if ctype == b"tIME":
        return Item("tIME", PRIVACY), None
    if ctype == b"iDOT":  # Apple: offsets into IDAT that dropping earlier chunks would break
        return Item("iDOT", PRIVACY, "Apple decoding hint"), None
    if 65 <= ctype[0] <= 90:
        raise MediaError(f"unknown critical chunk {ctype.decode('latin-1')!r}")
    return Item(f"chunk {ctype.decode('latin-1')}", PRIVACY), None


def parse(data: bytes) -> list[Part]:
    if not data.startswith(SIGNATURE):
        raise MediaError("not a PNG (bad signature)")
    parts = [Part(Item("signature", IMAGE), 0, 8)]
    i, n, first = 8, len(data), True
    while True:
        if i + 12 > n:
            raise MediaError("truncated: the file ends before IEND")
        length = struct.unpack_from(">I", data, i)[0]
        ctype = data[i + 4:i + 8]
        end = i + 12 + length
        if length > 0x7FFFFFFF or end > n:
            raise MediaError("truncated: a chunk runs past the end of the file")
        if not ctype.isalpha() or not ctype.isascii():
            raise MediaError(f"bad chunk type at byte {i}")
        body = data[i + 8:i + 8 + length]
        if struct.unpack_from(">I", data, end - 4)[0] != zlib.crc32(ctype + body):
            raise MediaError(f"CRC mismatch in chunk {ctype.decode()} (damaged file)")
        if first and ctype != b"IHDR":
            raise MediaError("the first chunk is not IHDR")
        first = False
        item, payload = _classify(ctype, body)
        parts.append(Part(item, i, end, payload))
        i = end
        if ctype == b"IEND":
            break
    if i < n:
        parts.append(Part(Item("trailing data", PRIVACY, f"{n - i} bytes after IEND"), i, n))
    return parts


def replacement(part: Part, data: bytes) -> bytes | None:
    return None


def finish(out: bytes, original: bytes) -> bytes:
    return out
