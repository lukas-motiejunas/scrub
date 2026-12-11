"""XMP: find IPTC DigitalSourceType (provenance) and write the one-property packet scrub keeps.

Rulebook: IPTC Photo Metadata 2023 (Iptc4xmpExt:DigitalSourceType, a URI from the IPTC
digital-source-type vocabulary). The three RDF spellings are recognised: attribute, element
with rdf:resource, element text. No XML parser: the packet is only searched, never rebuilt.
"""

from __future__ import annotations

import re

from scrub.media.model import PRIVACY, PROVENANCE, Item

_FORMS = [
    re.compile(rb"[\w.-]*:?DigitalSourceType\s*=\s*[\"']([^\"']*)[\"']"),
    re.compile(rb"<[\w.-]*:?DigitalSourceType\b[^>]*?\brdf:resource\s*=\s*[\"']([^\"']*)[\"']"),
    re.compile(rb"<[\w.-]*:?DigitalSourceType\s*>\s*([^<]*?)\s*<"),
]
_URI = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:[^\s\"'<>&]{1,255}")


class BadValue(ValueError):
    """DigitalSourceType is present but not a plain URI, so it can't be kept on its own."""


def digital_source_type(packet: bytes) -> str | None:
    if b"DigitalSourceType" not in packet:
        return None
    for rx in _FORMS:
        m = rx.search(packet)
        if m:
            value = m.group(1).decode("utf-8", "replace").strip()
            if _URI.fullmatch(value):
                return value
            raise BadValue("DigitalSourceType is not a plain URI")
    raise BadValue("DigitalSourceType is present in a form scrub does not read")


def minimal(dst: str) -> bytes:
    if not _URI.fullmatch(dst):
        raise BadValue("DigitalSourceType is not a plain URI")
    return (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" '
        'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/">'
        f"<Iptc4xmpExt:DigitalSourceType>{dst}</Iptc4xmpExt:DigitalSourceType>"
        '</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="r"?>'
    ).encode("utf-8")


def is_minimal(packet: bytes) -> bool:
    """True when the packet is exactly what scrub writes: DigitalSourceType and nothing else."""
    try:
        dst = digital_source_type(packet)
    except BadValue:
        return False
    return dst is not None and packet == minimal(dst)


def item(packet: bytes, kind: str = "XMP") -> Item:
    if is_minimal(packet):
        return Item("DigitalSourceType", PROVENANCE)
    try:
        has_dst = digital_source_type(packet) is not None
    except BadValue:
        has_dst = True
    return Item(kind, PRIVACY, "includes DigitalSourceType" if has_dst else "")
