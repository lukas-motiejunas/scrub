"""`scrub media` on images: pure-Python segment/chunk filtering, no re-encoding.

Each test builds its fixture with Pillow and checks the result with Pillow or a test-side
reader (tests/mediafix.py), never with scrub's own reader, so a shared bug can't hide.
"""

from __future__ import annotations

import json
import struct

import pytest
from mediafix import (DST, ICC, PERSON, SECRETS, SERIAL, c2pa_app11, insert_after_soi,
                      jpeg_markers, make_gif, make_jpeg, make_png, make_webp, png_chunks,
                      pixels, riff_chunks, xmp_packet)
from PIL import Image

from scrub.cli import main


def media(monkeypatch, capsys, cwd, *args):
    monkeypatch.chdir(cwd)
    code = main(["media", *map(str, args)])
    out = capsys.readouterr()
    return code, out.out + out.err


def media_json(monkeypatch, capsys, cwd, *args):
    code, text = media(monkeypatch, capsys, cwd, *args, "--json")
    data = json.loads(text)
    return code, {f["path"]: f for f in data["files"]}, data


def write_config(cwd, text):
    (cwd / "scrub.toml").write_text(text, encoding="utf-8")


# ---- JPEG ----

def test_jpeg_privacy_drops_exif_xmp_iptc_comment_vendor_keeps_icc_and_orientation(
        tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "photo.jpg", xmp=xmp_packet())
    before_pixels, before = pixels(p), p.read_bytes()
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "photo.jpg", "--apply")
    assert code == 0
    f = files["photo.jpg"]
    assert f["status"] == "cleaned" and f["verify"] == "ok"
    assert set(f["removed"]) >= {"EXIF", "XMP", "IPTC/Photoshop", "comment", "vendor APP12"}
    assert set(f["kept"]) >= {"ICC profile", "orientation"}
    after = p.read_bytes()
    assert len(after) < len(before) and f["bytes_before"] == len(before)
    assert f["bytes_after"] == len(after)
    assert pixels(p) == before_pixels  # decoded pixels identical
    for secret in SECRETS:
        assert secret.encode() not in after
    with Image.open(p) as im:
        assert im.info.get("icc_profile") == ICC
        ex = im.getexif()
        assert dict(ex) == {0x0112: 6}, "the one EXIF field left is Orientation"
        assert not ex.get_ifd(0x8825) and not ex.get_ifd(0x8769)
        assert "comment" not in im.info and "xmp" not in im.info
    markers = [m for m, _ in jpeg_markers(after)]
    assert 0xED not in markers and 0xFE not in markers and 0xEC not in markers


def test_jpeg_entropy_data_is_byte_identical(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg")
    before = p.read_bytes()
    media(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    after = p.read_bytes()
    assert after != before
    sos = lambda d: d[d.index(b"\xff\xda"):]  # noqa: E731 - scan header + entropy data + EOI
    assert sos(after) == sos(before)


def test_jpeg_without_orientation_gets_no_exif_at_all(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg", orientation=None)
    media(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert b"Exif\x00\x00" not in p.read_bytes()


def test_jpeg_full_mode_drops_icc_too_and_keeps_orientation(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg")
    before_pixels = pixels(p)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--mode", "full", "--apply")
    assert code == 0
    assert "ICC profile" in files["a.jpg"]["removed"]
    with Image.open(p) as im:
        assert "icc_profile" not in im.info
        assert dict(im.getexif()) == {0x0112: 6}
    assert pixels(p) == before_pixels


def test_jpeg_c2pa_kept_in_privacy_mode_with_the_invalidation_warning(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg", c2pa=True)
    code, text = media(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 0
    assert c2pa_app11() in p.read_bytes()
    assert "C2PA" in text and "may invalidate" in text


def test_jpeg_c2pa_kept_in_full_mode_without_provenance_strip(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg", c2pa=True)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--mode", "full", "--apply")
    assert code == 0 and "ICC profile" in files["a.jpg"]["removed"]
    assert c2pa_app11() in p.read_bytes()


def test_provenance_strip_in_full_mode_drops_c2pa_and_prints_the_reason(tmp_path, monkeypatch, capsys):
    write_config(tmp_path, '[media]\nmode = "full"\nprovenance = "strip"\n'
                           'provenance_reason = "profile openly labelled as AI"\n')
    p = make_jpeg(tmp_path / "a.jpg", c2pa=True)
    code, text = media(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 0
    assert b"JP\x00\x01" not in p.read_bytes()
    assert "profile openly labelled as AI" in text


def test_provenance_strip_is_ignored_in_privacy_mode(tmp_path, monkeypatch, capsys):
    write_config(tmp_path, '[media]\nprovenance = "strip"\nprovenance_reason = "why"\n')
    p = make_jpeg(tmp_path / "a.jpg", c2pa=True)
    code, text = media(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 0 and "ignored in privacy mode" in text
    assert c2pa_app11() in p.read_bytes()


def test_xmp_digital_source_type_is_kept_alone_in_privacy_mode(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg", xmp=xmp_packet(with_dst=True))
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 0
    assert "DigitalSourceType" in files["a.jpg"]["kept"]
    after = p.read_bytes()
    assert DST.encode() in after and PERSON.encode() not in after
    with Image.open(p) as im:
        xmp = im.info["xmp"]
    assert DST in (xmp.decode() if isinstance(xmp, bytes) else xmp)


def test_jpeg_second_run_changes_nothing(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg", xmp=xmp_packet(with_dst=True), c2pa=True)
    media(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    once = p.read_bytes()
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 0 and files["a.jpg"]["status"] == "clean"
    assert p.read_bytes() == once


# ---- PNG ----

def test_png_privacy_drops_text_exif_time_keeps_iccp_phys(tmp_path, monkeypatch, capsys):
    p = make_png(tmp_path / "shot.png", c2pa=True)
    before_pixels = pixels(p)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "shot.png", "--apply")
    assert code == 0
    f = files["shot.png"]
    assert set(f["removed"]) >= {"tEXt", "zTXt", "iTXt", "eXIf", "tIME"}
    after = p.read_bytes()
    chunks = png_chunks(after)
    for gone in (b"tEXt", b"zTXt", b"iTXt", b"tIME"):
        assert gone not in chunks
    assert b"iCCP" in chunks and b"pHYs" in chunks and b"caBX" in chunks
    assert chunks.count(b"eXIf") == 1, "orientation stays, alone"
    assert pixels(p) == before_pixels
    for secret in SECRETS:
        assert secret.encode() not in after
    with Image.open(p) as im:
        assert dict(im.getexif()) == {0x0112: 6}


def test_png_full_mode_drops_iccp(tmp_path, monkeypatch, capsys):
    p = make_png(tmp_path / "shot.png", orientation=None)
    media(monkeypatch, capsys, tmp_path, "shot.png", "--mode", "full", "--apply")
    chunks = png_chunks(p.read_bytes())
    assert b"iCCP" not in chunks and b"eXIf" not in chunks and b"pHYs" in chunks


def test_png_xmp_with_digital_source_type_keeps_only_that(tmp_path, monkeypatch, capsys):
    p = make_png(tmp_path / "a.png", xmp=xmp_packet(with_dst=True))
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.png", "--apply")
    assert code == 0 and "DigitalSourceType" in files["a.png"]["kept"]
    after = p.read_bytes()
    assert DST.encode() in after and PERSON.encode() not in after


# ---- WebP ----

def test_webp_drops_exif_xmp_keeps_iccp_and_fixes_vp8x_flags(tmp_path, monkeypatch, capsys):
    p = make_webp(tmp_path / "a.webp", orientation=None)
    before_pixels = pixels(p)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.webp", "--apply")
    assert code == 0
    assert set(files["a.webp"]["removed"]) >= {"EXIF", "XMP"}
    after = p.read_bytes()
    chunks = riff_chunks(after)
    assert b"EXIF" not in chunks and b"XMP " not in chunks and b"ICCP" in chunks
    flags = after[20]
    assert flags & 0x08 == 0 and flags & 0x04 == 0 and flags & 0x20 == 0x20
    assert struct.unpack("<I", after[4:8])[0] == len(after) - 8
    assert pixels(p) == before_pixels
    for secret in SECRETS:
        assert secret.encode() not in after


def test_webp_full_mode_drops_iccp_and_clears_its_flag(tmp_path, monkeypatch, capsys):
    p = make_webp(tmp_path / "a.webp", orientation=None)
    media(monkeypatch, capsys, tmp_path, "a.webp", "--mode", "full", "--apply")
    after = p.read_bytes()
    assert b"ICCP" not in riff_chunks(after) and after[20] & 0x20 == 0
    with Image.open(p) as im:
        im.load()


def test_webp_keeps_orientation_as_minimal_exif(tmp_path, monkeypatch, capsys):
    p = make_webp(tmp_path / "a.webp", orientation=8)
    media(monkeypatch, capsys, tmp_path, "a.webp", "--apply")
    after = p.read_bytes()
    assert after[20] & 0x08 == 0x08
    with Image.open(p) as im:
        assert dict(im.getexif()) == {0x0112: 8}


# ---- GIF ----

def test_gif_drops_comment_and_app_extensions_keeps_loop(tmp_path, monkeypatch, capsys):
    p = make_gif(tmp_path / "a.gif")
    before_pixels = pixels(p)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.gif", "--apply")
    assert code == 0
    assert set(files["a.gif"]["removed"]) >= {"comment", "application extension"}
    after = p.read_bytes()
    assert b"NETSCAPE2.0" in after and b"ACMEINC1" not in after
    for secret in SECRETS:
        assert secret.encode() not in after
    assert pixels(p) == before_pixels
    with Image.open(p) as im:
        assert im.info.get("loop") == 0 and im.n_frames == 2


# ---- broken input, unsupported formats ----

@pytest.mark.parametrize("cut", [0.5, 0.97])
def test_truncated_jpeg_is_left_untouched_with_an_error(tmp_path, monkeypatch, capsys, cut):
    p = make_jpeg(tmp_path / "a.jpg")
    data = p.read_bytes()
    p.write_bytes(data[: int(len(data) * cut)])
    before = p.read_bytes()
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 2 and files["a.jpg"]["status"] == "error"
    assert p.read_bytes() == before


def test_png_with_a_bad_crc_is_left_untouched(tmp_path, monkeypatch, capsys):
    p = make_png(tmp_path / "a.png")
    data = bytearray(p.read_bytes())
    data[data.index(PERSON.encode()) + 2] ^= 0x20  # one letter inside tEXt: only the CRC knows
    p.write_bytes(bytes(data))
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.png", "--apply")
    assert code == 2 and files["a.png"]["status"] == "error"
    assert p.read_bytes() == bytes(data)


def test_garbage_with_an_image_extension_is_an_error_not_a_write(tmp_path, monkeypatch, capsys):
    p = tmp_path / "fake.png"
    p.write_bytes(b"not an image at all")
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "fake.png", "--apply")
    assert code == 2 and files["fake.png"]["status"] == "error"
    assert p.read_bytes() == b"not an image at all"


def test_heic_is_reported_not_supported_and_untouched(tmp_path, monkeypatch, capsys):
    p = tmp_path / "a.heic"
    data = struct.pack(">I", 24) + b"ftypheic" + b"\x00\x00\x00\x00mif1heic" + b"\x00" * 40
    p.write_bytes(data)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.heic", "--apply")
    assert code == 0
    assert files["a.heic"]["status"] == "skipped"
    assert "not supported yet" in files["a.heic"]["reason"]
    assert p.read_bytes() == data


def test_jpeg_with_exif_that_cannot_be_parsed_is_left_untouched(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg", iptc=False, vendor=False)
    data = p.read_bytes()
    i = data.index(b"Exif\x00\x00") + 6
    broken = data[:i] + b"XX" + data[i + 2:]  # not II/MM: the orientation can't be read
    p.write_bytes(broken)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 2 and "orientation" in files["a.jpg"]["reason"]
    assert p.read_bytes() == broken


def test_a_compressed_text_chunk_is_inflated_only_up_to_a_cap():
    import zlib

    from scrub.media import png
    bomb = zlib.compress(b"\x00" * (png.MAX_TEXT + 1), 9)
    body = png.XMP_KEYWORD + b"\x00\x01\x00\x00\x00" + bomb
    assert png._itxt_text(body) == (png.XMP_KEYWORD, None)
    ok = png.XMP_KEYWORD + b"\x00\x01\x00\x00\x00" + zlib.compress(b"<x:xmpmeta/>")
    assert png._itxt_text(ok) == (png.XMP_KEYWORD, b"<x:xmpmeta/>")


def test_no_temp_file_is_left_behind(tmp_path, monkeypatch, capsys):
    make_jpeg(tmp_path / "a.jpg")
    make_png(tmp_path / "b.png")
    media(monkeypatch, capsys, tmp_path, ".", "--apply")
    assert not list(tmp_path.rglob("*scrub-tmp*"))
