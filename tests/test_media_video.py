"""`scrub media` on video/audio: ffmpeg stream copy, verified by ffprobe and per-stream hashes.

Fixtures are made with the ffmpeg scrub finds (PATH, else WSL). Without one, the tests that
need it skip and say why; the "not available" path is tested with the finder switched off.
"""

from __future__ import annotations

import json
import struct

import pytest
from mediafix import SECRETS
from test_media_images import media_json

from scrub.media import video

FF = video.find_ffmpeg()
needs_ffmpeg = pytest.mark.skipif(FF is None, reason="no ffmpeg on PATH and none in WSL "
                                  f"{video.WSL_DISTRO}: video tests need one")

GEN = {
    "mp4": ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=10:duration=1", "-f", "lavfi",
            "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac"],
    "mkv": ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=10:duration=1", "-f", "lavfi",
            "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac"],
    "mp3": ["-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", "libmp3lame"],
}


def make_video(path, ext):
    meta = ["-metadata", f"title={SECRETS[2]}", "-metadata", f"comment={SECRETS[0]}",
            "-metadata", "location=+54.6872+025.2797/", "-metadata", f"artist={SECRETS[1]}"]
    FF.run("ffmpeg", ["-v", "error", "-y", *GEN[ext], *meta, FF.path(path)])
    return path


def tags(path):
    out = FF.run("ffprobe", ["-v", "error", "-show_entries", "format_tags:stream_tags",
                             "-of", "json", FF.path(path)])
    data = json.loads(out)
    found = dict(data.get("format", {}).get("tags", {}))
    for s in data.get("streams", []):
        found.update(s.get("tags", {}))
    return found


def streamhash(path):
    return FF.run("ffmpeg", ["-v", "error", "-i", FF.path(path), "-map", "0", "-c", "copy",
                             "-f", "streamhash", "-hash", "sha256", "-"]).split()


@needs_ffmpeg
@pytest.mark.parametrize("ext", ["mp4", "mkv", "mp3"])
def test_video_metadata_removed_streams_bit_identical(tmp_path, monkeypatch, capsys, ext):
    p = make_video(tmp_path / f"clip.{ext}", ext)
    assert "title" in tags(p) or "TITLE" in tags(p)
    hashes = streamhash(p)
    code, files, data = media_json(monkeypatch, capsys, tmp_path, p.name, "--apply")
    assert code == 0, files
    f = files[p.name]
    assert f["status"] == "cleaned" and f["verify"] == "ok"
    assert {"title", "comment", "artist"} <= {k.lower() for k in f["removed"]}
    assert streamhash(p) == hashes
    left = {k.lower() for k in tags(p)}
    assert not left & {"title", "comment", "artist", "location", "location-eng"}
    text = json.dumps(data)
    for secret in SECRETS:
        assert secret not in text
    assert "+54.6872" not in text
    assert list((tmp_path / ".scrub" / "backup").glob(f"*/clip.{ext}"))


@needs_ffmpeg
def test_video_dry_run_changes_nothing(tmp_path, monkeypatch, capsys):
    p = make_video(tmp_path / "clip.mp4", "mp4")
    before = p.read_bytes()
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "clip.mp4")
    assert code == 0 and files["clip.mp4"]["status"] == "would clean"
    assert p.read_bytes() == before
    assert not (tmp_path / ".scrub").exists()


@needs_ffmpeg
def test_reencoded_streams_fail_verification_and_the_original_stays(tmp_path, monkeypatch, capsys):
    p = make_video(tmp_path / "clip.mp4", "mp4")
    original = p.read_bytes()

    def reencode(tool, src, dst):  # a broken writer: drops tags but also re-encodes video
        tool.run("ffmpeg", ["-v", "error", "-nostdin", "-y", "-i", tool.path(src), "-map", "0",
                            "-map_metadata", "-1", "-c:v", "libx264", "-crf", "40", "-c:a",
                            "copy", "-fflags", "+bitexact", tool.path(dst)])

    monkeypatch.setattr(video, "write_clean", reencode)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "clip.mp4", "--apply")
    assert code == 2 and files["clip.mp4"]["status"] == "failed"
    assert "streamhash" in files["clip.mp4"]["reason"]
    assert p.read_bytes() == original
    assert not list(tmp_path.glob(".clip.scrub-tmp*"))


def test_no_ffmpeg_reports_it_and_changes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(video, "find_ffmpeg", lambda: None)
    p = tmp_path / "clip.mp4"
    data = struct.pack(">I", 16) + b"ftypisom" + b"\x00\x00\x02\x00" + b"\x00" * 64
    p.write_bytes(data)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "clip.mp4", "--apply")
    assert code == 0
    assert files["clip.mp4"]["status"] == "skipped"
    assert files["clip.mp4"]["reason"] == "video: ffmpeg not available"
    assert p.read_bytes() == data


def test_mp4_with_a_c2pa_box_is_skipped_while_provenance_is_kept(tmp_path, monkeypatch, capsys):
    p = tmp_path / "clip.mp4"
    c2pa = (struct.pack(">I", 8 + 16 + 8) + b"uuid" + bytes.fromhex("d8fec3d61b0e483c92975828877ec481")
            + b"manifest")
    data = struct.pack(">I", 16) + b"ftypisom" + b"\x00\x00\x02\x00" + c2pa
    p.write_bytes(data)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "clip.mp4", "--apply")
    assert code == 0
    assert files["clip.mp4"]["status"] == "skipped" and "C2PA" in files["clip.mp4"]["reason"]
    assert p.read_bytes() == data
