"""`[media] pixel = "reencode"`: decode, optional resize and noise, re-save; then the usual strip.

Checked with Pillow on the test side. The metadata contract of `scrub media` still holds on
the re-encoded file: privacy fields gone, ICC profile and orientation kept.
"""

from __future__ import annotations

from mediafix import ICC, SECRETS, make_gif, make_jpeg, make_png, pixels
from PIL import Image
from test_media_images import media, media_json, write_config

from scrub.cli import main

REENCODE = '[media]\npixel = "reencode"\n'


def test_dry_run_changes_nothing_and_says_would(tmp_path, monkeypatch, capsys):
    write_config(tmp_path, REENCODE)
    p = make_jpeg(tmp_path / "a.jpg")
    before = p.read_bytes()
    code, text = media(monkeypatch, capsys, tmp_path, "a.jpg")
    assert code == 0
    assert "DRY RUN" in text and "pixel, would run: re-encode by Pillow" in text
    assert p.read_bytes() == before
    assert not (tmp_path / ".scrub").exists()


def test_apply_reencodes_a_jpeg_keeps_icc_and_orientation_and_drops_the_rest(
        tmp_path, monkeypatch, capsys):
    write_config(tmp_path, REENCODE + "[reencode]\nquality = 60\n")
    p = make_jpeg(tmp_path / "a.jpg")
    original = p.read_bytes()
    with Image.open(p) as im:
        q_before = im.quantization
    code, files, data = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 0
    f = files["a.jpg"]
    assert f["status"] == "cleaned" and f["verify"] == "ok"
    assert f["pixel"]["mode"] == "reencode"
    assert f["pixel"]["steps"][0].startswith("re-encode by Pillow")
    assert "JPEG quality 60" in f["pixel"]["steps"][0]
    backups = list((tmp_path / ".scrub" / "backup").glob("*/a.jpg"))
    assert len(backups) == 1 and backups[0].read_bytes() == original
    out = p.read_bytes()
    for secret in SECRETS:
        assert secret.encode() not in out
    with Image.open(p) as im:
        assert im.size == (24, 16)
        assert im.info.get("icc_profile") == ICC
        assert dict(im.getexif()) == {0x0112: 6}
        assert im.quantization != q_before  # really re-encoded, at the new quality


def test_png_without_resize_or_noise_keeps_every_pixel(tmp_path, monkeypatch, capsys):
    write_config(tmp_path, REENCODE)
    p = make_png(tmp_path / "b.png")
    before = pixels(p)
    code, text = media(monkeypatch, capsys, tmp_path, "b.png", "--apply")
    assert code == 0, text
    assert "pixel: re-encode by Pillow" in text and "PNG (lossless)" in text
    assert pixels(p) == before


def test_max_side_resizes_and_noise_changes_pixels(tmp_path, monkeypatch, capsys):
    write_config(tmp_path, REENCODE + "[reencode]\nmax_side = 16\n")
    p = make_png(tmp_path / "b.png")  # 24 x 16
    assert media(monkeypatch, capsys, tmp_path, "b.png", "--apply")[0] == 0
    with Image.open(p) as im:
        assert im.size == (16, 11)
    write_config(tmp_path, REENCODE + "[reencode]\nnoise = 8\n")
    q = make_png(tmp_path / "c.png")
    before = pixels(q)
    code, text = media(monkeypatch, capsys, tmp_path, "c.png", "--apply")
    assert code == 0 and "noise sigma 8" in text
    assert pixels(q) != before
    with Image.open(q) as im:
        assert im.size == (24, 16)


def test_gif_pixels_are_not_reencoded_but_its_metadata_is_still_stripped(
        tmp_path, monkeypatch, capsys):
    write_config(tmp_path, REENCODE)
    g = make_gif(tmp_path / "c.gif")
    before = pixels(g)
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "c.gif", "--apply")
    assert code == 0
    f = files["c.gif"]
    assert f["status"] == "cleaned"
    assert f["pixel"]["skipped"].startswith("GIF")
    assert pixels(g) == before


def test_a_c2pa_manifest_with_provenance_keep_skips_the_file_untouched(
        tmp_path, monkeypatch, capsys):
    write_config(tmp_path, REENCODE)
    p = make_jpeg(tmp_path / "a.jpg", c2pa=True)
    before = p.read_bytes()
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 0
    f = files["a.jpg"]
    assert f["status"] == "skipped" and "C2PA" in f["reason"]
    assert p.read_bytes() == before


def test_a_failed_pixel_verification_restores_the_original(tmp_path, monkeypatch, capsys):
    from scrub.pixel import reencode
    write_config(tmp_path, REENCODE)
    p = make_png(tmp_path / "b.png")
    before = p.read_bytes()
    real = reencode.reencode

    def shrunk(data, fmt, cfg, policy):  # a broken encoder: the size changes unasked
        out, label = real(data, fmt, cfg, policy)
        import io
        im = Image.open(io.BytesIO(out))
        b = io.BytesIO()
        im.resize((10, 10)).save(b, "PNG")
        return b.getvalue(), label

    monkeypatch.setattr(reencode, "reencode", shrunk)
    code, text = media(monkeypatch, capsys, tmp_path, "b.png", "--apply")
    assert code == 2
    assert "size changed" in text
    assert p.read_bytes() == before


def test_check_and_the_pre_commit_hook_never_run_the_pixel_lane(repo, monkeypatch, capsys):
    import io
    from mediafix import picture
    b = io.BytesIO()
    picture().save(b, "PNG")  # no metadata at all: nothing for the strip to do
    repo.write_config(REENCODE)
    (repo.root / "clean.png").write_bytes(b.getvalue())
    repo.git("add", "scrub.toml", "clean.png")
    monkeypatch.chdir(repo.root)
    assert main(["check"]) == 0
    assert main(["hook", "install"]) == 0
    capsys.readouterr()
    repo.git("commit", "-q", "-m", "a clean picture")
    assert (repo.root / "clean.png").read_bytes() == b.getvalue()
    assert repo.git("cat-file", "-s", "HEAD:clean.png").strip() == str(len(b.getvalue()))


def test_pillow_absent_is_a_clear_file_error(tmp_path, monkeypatch, capsys):
    from scrub.pixel import reencode
    write_config(tmp_path, REENCODE)
    p = make_png(tmp_path / "b.png")
    before = p.read_bytes()
    monkeypatch.setattr(reencode, "_pillow", lambda: (_ for _ in ()).throw(
        reencode.PixelError("re-encode needs Pillow: install scrub[wmr] (or pillow)")))
    code, text = media(monkeypatch, capsys, tmp_path, "b.png", "--apply")
    assert code == 2 and "needs Pillow" in text
    assert p.read_bytes() == before

