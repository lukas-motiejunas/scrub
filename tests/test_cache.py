"""`scrub cache list|fetch|clear` and the gwr download: pinned, verified, never partial.

The network seam is `gwr._open_url`; these tests serve a fake release from memory, with pins
made for it, so no test downloads anything.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
import zipfile
from pathlib import Path

import pytest

from scrub.cli import main
from scrub.pixel import gwr

FILES = {"wmr.exe": b"fake gwr binary\n", "onnxruntime.dll": b"fake runtime\n"}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fake_zip(files: dict[str, bytes], top: str = "wmr-test") -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for name, data in files.items():
            z.writestr(f"{top}/{name}" if top else name, data)
    return b.getvalue()


@pytest.fixture
def fake_release(tmp_path, monkeypatch):
    """A pinned fake asset for this platform, served by a fake _open_url."""
    blob = fake_zip(FILES)
    asset = gwr.Asset(platform="test-x86_64", name="wmr-test.zip",
                      url="https://example.invalid/wmr-test.zip", size=len(blob),
                      sha256=sha(blob), top="wmr-test", exe="wmr.exe",
                      files={n: sha(d) for n, d in FILES.items()})
    served = {"blob": blob, "calls": 0}

    def open_url(url):
        assert url == asset.url
        served["calls"] += 1
        return io.BytesIO(served["blob"])

    monkeypatch.setattr(gwr, "_open_url", open_url)
    monkeypatch.setattr(gwr, "current_asset", lambda: asset)
    monkeypatch.setenv("SCRUB_CACHE_DIR", str(tmp_path / "cache"))
    return asset, served


def run(capsys, *args):
    code = main(list(args))
    out = capsys.readouterr()
    return code, out.out + out.err


def test_the_real_pins_cover_windows_and_linux_x86_64():
    by = {a.platform: a for a in gwr.ASSETS}
    assert set(by) == {"windows-x86_64", "linux-x86_64"}
    assert by["windows-x86_64"].size == 68_994_770
    assert by["linux-x86_64"].size == 115_303_857
    for a in gwr.ASSETS:
        assert a.url.startswith("https://github.com/froggeric/gemini-watermark-and-synthid"
                                "-remover/releases/download/v1.17.1/")
        for digest in [a.sha256, *a.files.values()]:
            assert len(digest) == 64 and int(digest, 16) >= 0
        assert a.exe in a.files


def test_fetch_is_a_dry_run_by_default(fake_release, tmp_path, capsys):
    _asset, served = fake_release
    code, text = run(capsys, "cache", "fetch")
    assert code == 0 and "DRY RUN" in text and "example.invalid" in text
    assert served["calls"] == 0 and not (tmp_path / "cache").exists()


def test_fetch_apply_downloads_verifies_and_list_says_so(fake_release, tmp_path, capsys):
    asset, served = fake_release
    code, text = run(capsys, "cache", "fetch", "--apply")
    assert code == 0, text
    d = tmp_path / "cache" / "gwr" / gwr.VERSION / asset.platform
    assert (d / "wmr.exe").read_bytes() == FILES["wmr.exe"]
    assert not list((tmp_path / "cache").rglob("*.part*"))
    code, text = run(capsys, "cache", "list")
    assert code == 0 and "verified" in text and asset.platform in text
    assert run(capsys, "cache", "fetch", "--apply")[0] == 0
    assert served["calls"] == 1  # already there and verified: no second download


def test_a_wrong_hash_is_refused_and_leaves_nothing(fake_release, tmp_path, capsys):
    _asset, served = fake_release
    served["blob"] = served["blob"][:-1] + b"X"
    code, text = run(capsys, "cache", "fetch", "--apply")
    assert code == 2 and "SHA256" in text
    left = [p for p in (tmp_path / "cache").rglob("*") if p.is_file()]
    assert left == []


def test_a_tampered_file_is_caught_before_the_next_run(fake_release, tmp_path, capsys):
    asset, _ = fake_release
    assert run(capsys, "cache", "fetch", "--apply")[0] == 0
    exe = tmp_path / "cache" / "gwr" / gwr.VERSION / asset.platform / "wmr.exe"
    exe.write_bytes(b"evil\n")
    code, text = run(capsys, "cache", "list")
    assert "MISMATCH" in text
    with pytest.raises(gwr.GwrError, match="does not match its pin"):
        gwr.Gwr(tmp_path / "cache").executable()


def test_an_archive_with_an_escaping_path_is_refused(fake_release, tmp_path, capsys, monkeypatch):
    asset, served = fake_release
    blob = fake_zip({**FILES, "../evil.txt": b"x"})
    served["blob"] = blob
    pinned = gwr.Asset(**{**asset.__dict__, "size": len(blob), "sha256": sha(blob)})
    monkeypatch.setattr(gwr, "current_asset", lambda: pinned)
    code, text = run(capsys, "cache", "fetch", "--apply")
    assert code == 2 and "outside" in text
    assert not (tmp_path / "evil.txt").exists() and not (tmp_path / "cache" / "evil.txt").exists()


def test_tar_symlinks_must_stay_inside(tmp_path):
    b = io.BytesIO()
    with tarfile.open(fileobj=b, mode="w:gz") as t:
        info = tarfile.TarInfo("top/link")
        info.type, info.linkname = tarfile.SYMTYPE, "../../outside"
        t.addfile(info)
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(b.getvalue())
    with pytest.raises(gwr.GwrError):
        gwr.extract(archive, tmp_path / "dest")


def test_clear_is_a_dry_run_then_removes_everything(fake_release, tmp_path, capsys):
    assert run(capsys, "cache", "fetch", "--apply")[0] == 0
    code, text = run(capsys, "cache", "clear")
    assert code == 0 and "DRY RUN" in text
    assert (tmp_path / "cache" / "gwr").exists()
    code, text = run(capsys, "cache", "clear", "--apply")
    assert code == 0 and "-- Undo --" in text
    assert not (tmp_path / "cache" / "gwr").exists()


def test_an_unsupported_platform_is_a_clear_error(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("SCRUB_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(gwr, "platform_key", lambda: "sparc-solaris")
    code, text = run(capsys, "cache", "fetch", "--apply")
    assert code == 2 and "sparc-solaris" in text and "windows-x86_64" in text


def test_cache_root_defaults_to_home_dot_scrub(monkeypatch, tmp_path):
    from scrub.pixel import cache
    monkeypatch.delenv("SCRUB_CACHE_DIR", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert cache.root() == Path(tmp_path) / ".scrub" / "cache"
