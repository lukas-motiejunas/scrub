"""`[media] pixel = "wmr"`: the three bundled backends, the same safety as `scrub media`, and
honest reports (what ran, never "watermark removed").

Tests that need a real backend are marked (see tests/pixelfix.py) and skip with the reason.
The real runs print their report (`pytest -s` shows it); STATUS.md quotes them.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from mediafix import pixels
from pixelfix import (AI_SOFTWARE, REAL_CACHE, corner_change, make_marked_png, needs_gwr,
                      needs_raiw)
from test_media_images import media, media_json, write_config

REASON = "test renders of our own, published labelled as AI"


def wmr_config(cwd: Path, backends: list[str], **extra) -> None:
    lines = ['[media]', 'pixel = "wmr"', '[wmr]',
             "backends = [" + ", ".join(f'"{b}"' for b in backends) + "]",
             f'reason = "{REASON}"']
    lines += [f"{k} = {v}" for k, v in extra.items()]
    write_config(cwd, "\n".join(lines) + "\n")


def no_false_claim(text: str) -> None:
    assert "watermark removed" not in text.lower()
    assert "watermarks removed" not in text.lower()


# ---- the vendored metadata backend (stdlib, always available) ----

def test_metadata_backend_removes_ai_metadata_and_c2pa_and_rescans(tmp_path, monkeypatch, capsys):
    wmr_config(tmp_path, ["metadata"])
    p = make_marked_png(tmp_path / "m.png")
    before_pixels = pixels(p)
    code, text = media(monkeypatch, capsys, tmp_path, "m.png")
    assert code == 0 and "DRY RUN" in text
    assert "pixel, would run: AI-metadata removal by watermarks-remover (vendored c88e396)" in text
    assert AI_SOFTWARE.encode() in p.read_bytes()
    code, text = media(monkeypatch, capsys, tmp_path, "m.png", "--apply")
    assert code == 0, text
    out = p.read_bytes()
    assert b"caBX" not in out and AI_SOFTWARE.encode() not in out
    assert "re-scan by watermarks-remover: no C2PA or AI metadata found" in text
    assert pixels(p) == before_pixels  # metadata only: the pixels are untouched
    no_false_claim(text)


def test_a_rescan_that_still_finds_ai_metadata_restores_the_original(
        tmp_path, monkeypatch, capsys):
    from scrub.pixel import wr
    wmr_config(tmp_path, ["metadata"])
    p = make_marked_png(tmp_path / "m.png")
    before = p.read_bytes()
    monkeypatch.setattr(wr, "strip", lambda data: (data, ["(a broken backend: no change)"]))
    # scrub's own strip still drops the tEXt chunk (privacy) and keeps caBX (provenance =
    # keep), so the file is written, and only the re-scan can see that caBX survived.
    code, text = media(monkeypatch, capsys, tmp_path, "m.png", "--apply")
    assert code == 2
    assert "re-scan by watermarks-remover still finds" in text and "caBX" in text
    assert p.read_bytes() == before
    # Nothing to write at all (the tEXt chunk gone too): the re-scan still decides.
    p.write_bytes(_without_text(before))
    code, text = media(monkeypatch, capsys, tmp_path, "m.png", "--apply")
    assert code == 2 and "re-scan by watermarks-remover still finds" in text


def _without_text(png: bytes) -> bytes:
    import struct

    from mediafix import png_chunks
    out, i = png[:8], 8
    while i < len(png):
        n = struct.unpack(">I", png[i:i + 4])[0]
        if png[i + 4:i + 8] != b"tEXt":
            out += png[i:i + 12 + n]
        i += 12 + n
    assert b"tEXt" not in png_chunks(out) and b"caBX" in png_chunks(out)
    return out


def test_reason_and_backends_are_printed_in_every_report(tmp_path, monkeypatch, capsys):
    wmr_config(tmp_path, ["metadata"])
    make_marked_png(tmp_path / "m.png")
    for args in ([], ["--apply"]):
        code, text = media(monkeypatch, capsys, tmp_path, "m.png", *args)
        assert code == 0
        assert f"pixel = wmr, reason: {REASON}" in text
        assert "backends: metadata" in text
    code, _files, data = media_json(monkeypatch, capsys, tmp_path, "m.png")
    assert data["pixel"] == {"mode": "wmr", "reason": REASON, "backends": ["metadata"],
                             "visible_engine": "raiw", "allow_model_download": False}


def test_raiw_absent_is_a_clear_error_and_the_file_is_untouched(tmp_path, monkeypatch, capsys):
    from scrub.pixel import raiw
    wmr_config(tmp_path, ["visible"])
    p = make_marked_png(tmp_path / "m.png")
    before = p.read_bytes()
    monkeypatch.setattr(raiw, "available", lambda: (False, "remove-ai-watermarks is not "
                        "installed in scrub's environment: install scrub[wmr]"))
    code, text = media(monkeypatch, capsys, tmp_path, "m.png", "--apply")
    assert code == 2 and "scrub[wmr]" in text
    assert p.read_bytes() == before


def test_gwr_is_never_downloaded_in_a_dry_run(tmp_path, monkeypatch, capsys):
    from scrub.pixel import gwr
    monkeypatch.setenv("SCRUB_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(gwr, "_open_url", lambda url: pytest.fail("network in a dry run"))
    wmr_config(tmp_path, ["visible"], visible_engine='"gwr"')
    p = make_marked_png(tmp_path / "m.png", ai_metadata=False)
    before = p.read_bytes()
    code, text = media(monkeypatch, capsys, tmp_path, "m.png")
    assert code == 0
    assert "--apply downloads it" in text
    assert p.read_bytes() == before and not (tmp_path / "cache").exists()


# ---- what is passed to gwr (no binary needed) ----

def test_synthid_always_gets_regen_no_download_unless_allowed():
    from scrub.pixel import gwr
    off = gwr.synthid_args(Path("in.png"), Path("out.png"), allow_model_download=False)
    on = gwr.synthid_args(Path("in.png"), Path("out.png"), allow_model_download=True)
    assert off[0] == "synthid" and "--regen-no-download" in off
    assert "--regen-no-download" not in on
    for args in (off, on, gwr.remove_args(Path("in.png"), Path("out.png")),
                 gwr.detect_args(Path("in.png"))):
        assert "--no-update-check" in args  # no network call for the update check either


def test_gwr_child_environment_keeps_its_caches_inside_scrubs_cache(tmp_path):
    from scrub.pixel import gwr
    env = gwr.child_env(tmp_path / "cache")
    home = str(tmp_path / "cache" / "gwr" / "home")
    assert env["HOME"] == home and env["USERPROFILE"] == home
    assert env["XDG_CACHE_HOME"].startswith(home)
    assert env["WMR_NO_UPDATE_CHECK"] == "1"


# ---- real backends ----

@needs_raiw
def test_visible_by_raiw_on_a_drawn_gemini_style_mark(tmp_path, monkeypatch, capsys):
    wmr_config(tmp_path, ["visible", "metadata"])
    p = make_marked_png(tmp_path / "m.png")
    original = tmp_path / "original.png"
    original.write_bytes(p.read_bytes())
    code, text = media(monkeypatch, capsys, tmp_path, "m.png", "--verify")
    print(text)
    assert code == 0 and p.read_bytes() == original.read_bytes()
    assert "visible-mark removal by remove-ai-watermarks" in text
    code, text = media(monkeypatch, capsys, tmp_path, "m.png", "--apply", "--verify")
    print(text)
    assert code == 0, text
    assert "visible-mark removal by remove-ai-watermarks" in text
    assert "Google Gemini visible watermark" in text
    assert "verify, raiw identify before:" in text and "verify, raiw identify after:" in text
    inside, outside = corner_change(original, p)
    assert inside > 3 and outside < 1.5, (inside, outside)
    assert b"caBX" not in p.read_bytes() and AI_SOFTWARE.encode() not in p.read_bytes()
    no_false_claim(text)


@needs_gwr
def test_visible_by_gwr_on_a_drawn_gemini_style_mark(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("SCRUB_CACHE_DIR", str(REAL_CACHE))
    wmr_config(tmp_path, ["visible", "metadata"], visible_engine='"gwr"')
    p = make_marked_png(tmp_path / "m.png")
    original = tmp_path / "original.png"
    original.write_bytes(p.read_bytes())
    code, text = media(monkeypatch, capsys, tmp_path, "m.png", "--apply", "--verify")
    print(text)
    assert code == 0, text
    assert "visible-mark removal by gwr 1.17.1" in text
    assert "Visible watermark detected" in text  # gwr's own log line, verbatim
    assert "verify, gwr detect after:" in text
    inside, outside = corner_change(original, p)
    assert inside > 3 and outside < 1.5, (inside, outside)
    no_false_claim(text)


@needs_gwr
def test_invisible_without_models_fails_closed_and_touches_nothing(
        tmp_path, monkeypatch, capsys, isolated_git):
    monkeypatch.setenv("SCRUB_CACHE_DIR", str(REAL_CACHE))
    wmr_config(tmp_path, ["invisible"])
    p = make_marked_png(tmp_path / "m.png", ai_metadata=False)
    before = p.read_bytes()
    code, text = media(monkeypatch, capsys, tmp_path, "m.png", "--apply")
    print(text)
    assert code == 2
    assert "--regen-no-download" in text
    assert "SynthID regen unavailable" in text  # gwr's own words, verbatim
    assert p.read_bytes() == before
    assert not (isolated_git / ".cache" / "wmr").exists()  # gwr's cache stays in scrub's
    no_false_claim(text)


@pytest.mark.parametrize("engine", [pytest.param("raiw", marks=needs_raiw),
                                    pytest.param("gwr", marks=needs_gwr)])
def test_an_unmarked_image_stays_byte_identical(engine, tmp_path, monkeypatch, capsys):
    from pixelfix import background
    monkeypatch.setenv("SCRUB_CACHE_DIR", str(REAL_CACHE))
    wmr_config(tmp_path, ["visible"], visible_engine=f'"{engine}"')
    p = tmp_path / "plain.png"
    background(800, 600).save(p)
    before = p.read_bytes()
    code, text = media(monkeypatch, capsys, tmp_path, "plain.png", "--apply")
    print(text)
    assert code == 0 and p.read_bytes() == before
    assert "clean" in text
    assert ("no known mark found" if engine == "raiw" else "No watermarks found") in text
    assert not (tmp_path / ".scrub").exists()  # nothing written, so no backup either
