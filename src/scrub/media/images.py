"""Images: pick the format by its magic bytes, drop the parts the policy drops, verify.

Contracts:
- No re-encoding. Every IMAGE part (the pixels and what decodes them) is copied byte for byte;
  verify() proves it by comparing those parts of the old and the new file.
- Orientation is kept as a one-field EXIF, DigitalSourceType as a one-property XMP; both are
  written by scrub itself, so no other field of the original can ride along.
- verify() re-reads the written bytes from scratch: every part the policy drops must be gone,
  and a parser-free byte search for EXIF/XMP/IPTC signatures (outside the metadata scrub
  keeps on purpose) must find nothing.
"""

from __future__ import annotations

from scrub.media import exif, gif, jpeg, png, webp, xmp
from scrub.media.model import (IMAGE, KEPT_METADATA, ORIENTATION, PROVENANCE, Cleaned, Item,
                               MediaError, Part, Policy, Unsupported)

FORMATS = {"jpeg": jpeg, "png": png, "webp": webp, "gif": gif}
# HEIF family brands (ISO/IEC 23008-12, AV1 Image File Format): reported, never touched.
_HEIF_BRANDS = {b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"hevm", b"hevs",
                b"mif1", b"msf1", b"avif", b"avis"}
_SIGNATURES = [  # (label, bytes): searched in the output outside kept metadata
    ("EXIF", b"Exif\x00\x00"),
    ("XMP", b"<x:xmpmeta"),
    ("XMP", b"http://ns.adobe.com/xap/1.0/"),
    ("IPTC/Photoshop", b"Photoshop 3.0\x00"),
]


def sniff(data: bytes) -> str | None:
    if data[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if data[:8] == png.SIGNATURE:
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[4:8] == b"ftyp" and data[8:12] in _HEIF_BRANDS:
        return "heif"
    return None


def _module(data: bytes):
    fmt = sniff(data)
    if fmt == "heif":
        raise Unsupported("HEIC/AVIF: not supported yet")
    if fmt is None:
        raise MediaError("not a supported image (unknown or damaged header)")
    return fmt, FORMATS[fmt]


def clean(data: bytes, policy: Policy) -> Cleaned:
    fmt, mod = _module(data)
    parts = mod.parse(data)
    keeps = lambda p: not policy.drops(p.item.category)  # noqa: E731
    have_orientation = any(p.item.kind == "orientation" and keeps(p) for p in parts)
    have_dst = any(p.item.kind == "DigitalSourceType" and keeps(p) for p in parts)
    out: list[bytes] = []
    removed: list[Item] = []
    kept: list[Item] = []
    for p in parts:
        it = p.item
        if keeps(p):
            out.append(data[p.start:p.end])
            if it.category in KEPT_METADATA:
                kept.append(it)
            continue
        removed.append(it)
        rep = mod.replacement(p, data)
        if rep:
            out.append(rep)
        if it.kind in ("EXIF", "eXIf") and not have_orientation and p.payload is not None:
            o = exif.orientation_of(p.payload)
            if o and o != 1:  # 1 is "as stored": nothing to keep
                out.append(mod.exif_part(exif.minimal(o)))
                kept.append(Item("orientation", ORIENTATION))
                have_orientation = True
        if (it.kind == "XMP" and not have_dst and p.payload is not None
                and not policy.drops(PROVENANCE)):
            try:
                dst = xmp.digital_source_type(p.payload)
            except xmp.BadValue as e:
                raise MediaError(f"XMP {e}; it can't be kept on its own, so the file is left "
                                 "untouched") from None
            if dst:
                out.append(mod.xmp_part(xmp.minimal(dst)))
                kept.append(Item("DigitalSourceType", PROVENANCE))
                have_dst = True
    if not removed:
        return Cleaned(fmt, data, [], kept)
    return Cleaned(fmt, mod.finish(b"".join(out), data), removed, kept)


def _essence(data: bytes, parts: list[Part]) -> bytes:
    return b"".join(data[p.start:p.end] for p in parts if p.item.category == IMAGE)


def verify(original: bytes, written: bytes, policy: Policy) -> list[str]:
    """Problems found in `written` (empty list: verified). Never raises for a bad file."""
    try:
        fmt, mod = _module(original)
        if sniff(written) != fmt:
            return ["the written file is no longer the same format"]
        new_parts = mod.parse(written)
        old_parts = mod.parse(original)
    except MediaError as e:
        return [f"re-read failed: {e}"]
    problems = [f"{p.item.kind} survived" for p in new_parts if policy.drops(p.item.category)]
    if _essence(original, old_parts) != _essence(written, new_parts):
        problems.append("image data changed")
    masked = bytearray(written)
    for p in new_parts:
        if p.item.category in KEPT_METADATA:
            masked[p.start:p.end] = bytes(p.end - p.start)
    for label, sig in _SIGNATURES:
        if sig in masked:
            problems.append(f"{label} signature found outside the kept metadata")
    return problems
