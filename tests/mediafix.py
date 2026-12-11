"""Media fixtures built in the tests (Pillow is a dev-only dependency; scrub never imports it).

Every fixture carries the same fake private values, so one search proves the report never
prints them. None of them is real: the GPS position, serial and name are invented.
"""

from __future__ import annotations

import io
import struct
import zlib
from pathlib import Path

from PIL import Image, ImageCms, PngImagePlugin

SERIAL = "SN-SECRET-12345"
MAKE = "FakeCamCo"
PERSON = "Jane Secret-Name"
COMMENT = "secret-comment-text"
GPS_LAT = (54.0, 41.0, 13.37)  # fake
GPS_LON = (25.0, 17.0, 47.11)  # fake
SECRETS = [SERIAL, MAKE, PERSON, COMMENT, "13.37", "47.11"]
DST = "http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia"

ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def xmp_packet(with_dst: bool = False) -> bytes:
    dst = (f'<Iptc4xmpExt:DigitalSourceType rdf:resource="{DST}"/>' if with_dst else "")
    return (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
        'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:Iptc4xmpExt="http://iptc.org/std/Iptc4xmpExt/2008-02-29/">'
        f'<dc:creator><rdf:Seq><rdf:li>{PERSON}</rdf:li></rdf:Seq></dc:creator>{dst}'
        '</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>'
    ).encode("utf-8")


def exif(orientation: int | None = 6) -> Image.Exif:
    e = Image.Exif()
    e[0x010F] = MAKE  # Make
    e[0x0110] = "Model-X"  # Model
    if orientation is not None:
        e[0x0112] = orientation
    e.get_ifd(0x8769)[0xA431] = SERIAL  # BodySerialNumber
    e.get_ifd(0x8825).update({1: "N", 2: GPS_LAT, 3: "E", 4: GPS_LON})  # GPSInfo
    return e


def picture(size=(24, 16), mode="RGB") -> Image.Image:
    im = Image.new(mode, size)
    im.putdata([((x * 10) % 256, (y * 15) % 256, (x * y) % 256)[: len(mode)] if mode != "P"
                else (x + y) % 16 for y in range(size[1]) for x in range(size[0])])
    return im


def pixels(path: Path) -> list[bytes]:
    """Decoded pixels of every frame (independent of scrub's own readers)."""
    out = []
    with Image.open(path) as im:
        for i in range(getattr(im, "n_frames", 1)):
            im.seek(i)
            out.append(im.convert("RGBA").tobytes())
    return out


# ---- JPEG ----

def _jpeg_segment(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + struct.pack(">H", len(payload) + 2) + payload


def iptc_app13() -> bytes:
    iim = b"\x1c\x02\x50" + struct.pack(">H", len(PERSON)) + PERSON.encode()  # By-line
    res = b"8BIM\x04\x04\x00\x00" + struct.pack(">I", len(iim)) + iim
    return _jpeg_segment(0xED, b"Photoshop 3.0\x00" + res)


def c2pa_app11() -> bytes:
    jumd = b"jumd" + bytes.fromhex("6332706100110010800000aa00389b71") + b"\x03c2pa\x00"
    jumb = struct.pack(">I", 8 + 4 + len(jumd)) + b"jumb" + struct.pack(">I", 4 + len(jumd)) + jumd
    return _jpeg_segment(0xEB, b"JP" + b"\x00\x01" + b"\x00\x00\x00\x01" + jumb)


def insert_after_soi(data: bytes, *segments: bytes) -> bytes:
    assert data[:2] == b"\xff\xd8"
    return data[:2] + b"".join(segments) + data[2:]


def make_jpeg(path: Path, *, orientation: int | None = 6, xmp: bytes | None = None,
              iptc: bool = True, c2pa: bool = False, icc: bool = True,
              comment: bool = True, vendor: bool = True) -> Path:
    b = io.BytesIO()
    kw = {"exif": exif(orientation), "quality": 90}
    if icc:
        kw["icc_profile"] = ICC
    if comment:
        kw["comment"] = COMMENT.encode()
    picture().save(b, "JPEG", **kw)
    extra = []
    if xmp is not None:
        extra.append(_jpeg_segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00" + xmp))
    if iptc:
        extra.append(iptc_app13())
    if c2pa:
        extra.append(c2pa_app11())
    if vendor:
        extra.append(_jpeg_segment(0xEC, b"Ducky\x00" + PERSON.encode()))  # APP12 vendor junk
    path.write_bytes(insert_after_soi(b.getvalue(), *extra))
    return path


def jpeg_markers(data: bytes) -> list[tuple[int, bytes]]:
    """(marker, first 12 payload bytes) up to SOS. A test-side reader, not scrub's."""
    out, i = [], 2
    while i < len(data):
        assert data[i] == 0xFF, f"bad marker at {i}"
        m = data[i + 1]
        if m == 0xDA:
            break
        n = struct.unpack(">H", data[i + 2:i + 4])[0]
        out.append((m, data[i + 4:i + 4 + 12]))
        i += 2 + n
    return out


# ---- PNG ----

def png_chunk(ctype: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", zlib.crc32(ctype + data))


def png_chunks(data: bytes) -> list[bytes]:
    out, i = [], 8
    while i < len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        out.append(data[i + 4:i + 8])
        i += 12 + n
    return out


def make_png(path: Path, *, icc: bool = True, c2pa: bool = False, xmp: bytes | None = None,
             orientation: int | None = 6) -> Path:
    info = PngImagePlugin.PngInfo()
    info.add_text("Author", PERSON)
    info.add_text("Comment", COMMENT, zip=True)  # zTXt
    info.add_itxt("Description", f"by {PERSON}")
    if xmp is not None:
        info.add_itxt("XML:com.adobe.xmp", xmp.decode("utf-8"))
    b = io.BytesIO()
    kw = {"pnginfo": info, "exif": exif(orientation), "dpi": (144, 144)}
    if icc:
        kw["icc_profile"] = ICC
    picture().save(b, "PNG", **kw)
    data = b.getvalue()
    iend = data.rindex(b"IEND") - 4
    extra = png_chunk(b"tIME", struct.pack(">HBBBBB", 2026, 12, 11, 1, 2, 3))
    if c2pa:
        extra += png_chunk(b"caBX", b"\x00\x00\x00\x10jumb" + b"c2pa-fake-manif")
    path.write_bytes(data[:iend] + extra + data[iend:])
    return path


# ---- WebP ----

def make_webp(path: Path, *, icc: bool = True, orientation: int | None = 6) -> Path:
    kw = {"lossless": True, "exif": exif(orientation), "xmp": xmp_packet()}
    if icc:
        kw["icc_profile"] = ICC
    picture().save(path, "WEBP", **kw)
    return path


def riff_chunks(data: bytes) -> list[bytes]:
    out, i = [], 12
    while i < len(data):
        n = struct.unpack("<I", data[i + 4:i + 8])[0]
        out.append(data[i:i + 4])
        i += 8 + n + (n & 1)
    return out


# ---- GIF ----

def gif_app_ext(ident: bytes, payload: bytes) -> bytes:
    assert len(ident) == 11
    return b"\x21\xff\x0b" + ident + bytes([len(payload)]) + payload + b"\x00"


def make_gif(path: Path) -> Path:
    frames = [picture(mode="P"), picture(mode="P").rotate(180)]
    b = io.BytesIO()
    frames[0].save(b, "GIF", save_all=True, append_images=frames[1:], loop=0, duration=100,
                   comment=COMMENT.encode())
    data = b.getvalue()
    assert data.endswith(b"\x3b")
    path.write_bytes(data[:-1] + gif_app_ext(b"ACMEINC11.0", PERSON.encode()) + b"\x3b")
    return path
