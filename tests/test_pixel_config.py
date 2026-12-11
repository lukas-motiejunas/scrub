"""`[media] pixel`, `[reencode]` and `[wmr]`: defaults are off, bad values are errors (exit 2)."""

from __future__ import annotations

import tomllib

from mediafix import make_jpeg
from test_media_images import media, write_config

from scrub.cli import main


def test_init_writes_pixel_off_and_both_tables(repo, monkeypatch, capsys):
    from scrub.pixel import settings
    monkeypatch.chdir(repo.root)
    assert main(["init"]) == 0
    data = tomllib.loads((repo.root / "scrub.toml").read_text("utf-8"))
    assert data["media"]["pixel"] == "off"
    assert data["reencode"] == settings.REENCODE_DEFAULTS
    assert data["wmr"] == settings.WMR_DEFAULTS
    assert data["wmr"]["allow_model_download"] is False
    assert data["wmr"]["reason"] == ""


def test_pixel_off_is_the_default_without_a_config(tmp_path):
    from scrub import config
    cfg = config.load(tmp_path)
    assert cfg.media.pixel == "off"
    assert cfg.wmr.allow_model_download is False


def test_config_errors_exit_2(tmp_path, monkeypatch, capsys):
    make_jpeg(tmp_path / "a.jpg")
    bad = {
        '[media]\npixel = "wmr"\n': "reason",  # wmr needs a reason
        '[media]\npixel = "wmr"\n[wmr]\nreason = "   "\n': "reason",
        '[media]\npixel = "magic"\n': "pixel",
        '[wmr]\nbackends = ["metadata", "sorcery"]\n': "backends",
        '[wmr]\nbackends = ["visible", "visible"]\n': "twice",
        '[wmr]\nbackends = []\n': "backends",
        '[wmr]\nallow_model_download = "yes"\n': "allow_model_download",
        '[wmr]\nvisible_engine = "photoshop"\n': "visible_engine",
        '[wmr]\nreasons = "typo"\n': "unknown",
        '[reencode]\nquality = 0\n': "quality",
        '[reencode]\nquality = 101\n': "quality",
        '[reencode]\nmax_side = 8\n': "max_side",
        '[reencode]\nnoise = -1\n': "noise",
        '[reencode]\nnoise = 26\n': "noise",
        '[reencode]\nqualty = 80\n': "unknown",
    }
    for text, word in bad.items():
        write_config(tmp_path, text)
        code, out = media(monkeypatch, capsys, tmp_path, "a.jpg")
        assert code == 2, text
        assert "error" in out and word in out, (text, out)


def test_valid_tables_load(tmp_path):
    from scrub import config
    (tmp_path / "scrub.toml").write_text(
        '[media]\npixel = "wmr"\n'
        '[wmr]\nbackends = ["invisible", "metadata"]\nvisible_engine = "gwr"\n'
        'allow_model_download = true\nreason = " my own renders, labelled as AI "\n'
        '[reencode]\nquality = 75\nmax_side = 1024\nnoise = 2.5\n', encoding="utf-8")
    cfg = config.load(tmp_path)
    assert cfg.media.pixel == "wmr"
    assert cfg.wmr.backends == ("invisible", "metadata")
    assert cfg.wmr.visible_engine == "gwr" and cfg.wmr.allow_model_download is True
    assert cfg.wmr.reason == "my own renders, labelled as AI"
    assert (cfg.reencode.quality, cfg.reencode.max_side, cfg.reencode.noise) == (75, 1024, 2.5)
