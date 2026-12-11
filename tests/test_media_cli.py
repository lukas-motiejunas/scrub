"""`scrub media` safety: dry run, backups, verify-and-restore, the report, config, check, hook."""

from __future__ import annotations

import json
import subprocess

from mediafix import SECRETS, make_jpeg, make_png, xmp_packet
from test_media_images import media, media_json, write_config

from scrub.cli import main


def test_dry_run_changes_nothing_and_writes_no_backup(tmp_path, monkeypatch, capsys):
    p = make_jpeg(tmp_path / "a.jpg")
    q = make_png(tmp_path / "b.png")
    before = (p.read_bytes(), q.read_bytes())
    code, text = media(monkeypatch, capsys, tmp_path, ".")
    assert code == 0
    assert "DRY RUN" in text and "EXIF" in text and "tEXt" in text
    assert (p.read_bytes(), q.read_bytes()) == before
    assert not (tmp_path / ".scrub").exists()


def test_apply_backs_up_the_original_first_in_a_self_ignored_dir(tmp_path, monkeypatch, capsys):
    (tmp_path / "pics").mkdir()
    p = make_jpeg(tmp_path / "pics" / "a.jpg")
    original = p.read_bytes()
    code, _files, data = media_json(monkeypatch, capsys, tmp_path, "pics", "--apply")
    assert code == 0
    backups = list((tmp_path / ".scrub" / "backup").glob("*/pics/a.jpg"))
    assert len(backups) == 1 and backups[0].read_bytes() == original
    assert data["backup"] and backups[0].is_relative_to(data["backup"])
    assert (tmp_path / ".scrub" / ".gitignore").read_text("utf-8").strip() == "*"


def test_report_names_fields_but_never_prints_their_values(tmp_path, monkeypatch, capsys):
    make_jpeg(tmp_path / "a.jpg", xmp=xmp_packet())
    make_png(tmp_path / "b.png")
    for args in ([], ["--apply"]):
        code, text = media(monkeypatch, capsys, tmp_path, ".", *args)
        assert code == 0
        for secret in SECRETS:
            assert secret not in text
    make_jpeg(tmp_path / "c.jpg")
    code, text = media(monkeypatch, capsys, tmp_path, "c.jpg")
    assert "GPSInfo" in text and "BodySerialNumber" in text and "Make" in text
    assert "-- Undo --" in text and "-- Protected / skipped --" in text


def test_json_never_prints_values_either(tmp_path, monkeypatch, capsys):
    make_jpeg(tmp_path / "a.jpg", xmp=xmp_packet())
    _code, text = media(monkeypatch, capsys, tmp_path, ".", "--json")
    for secret in SECRETS:
        assert secret not in text


def test_a_field_that_survives_the_write_restores_the_original(tmp_path, monkeypatch, capsys):
    from scrub.media import images

    real = images.clean

    def leaky(data, policy):  # a broken cleaner: puts a comment back after SOI
        out = real(data, policy)
        out.data = out.data[:2] + b"\xff\xfe\x00\x08leak!!" + out.data[2:]
        return out

    monkeypatch.setattr(images, "clean", leaky)
    p = make_jpeg(tmp_path / "a.jpg")
    original = p.read_bytes()
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 2
    assert files["a.jpg"]["status"] == "failed" and "restored" in files["a.jpg"]["reason"]
    assert "comment" in files["a.jpg"]["reason"]
    assert p.read_bytes() == original


def _break_cleaner(monkeypatch, change):
    from scrub.media import images

    real = images.clean

    def broken(data, policy):
        out = real(data, policy)
        out.data = change(out.data)
        return out

    monkeypatch.setattr(images, "clean", broken)


def test_changed_image_data_fails_and_restores(tmp_path, monkeypatch, capsys):
    def flip_last_scan_byte(d):  # the byte before EOI is entropy-coded data
        return d[:-3] + bytes([d[-3] ^ 0x01]) + d[-2:]
    _break_cleaner(monkeypatch, flip_last_scan_byte)
    p = make_jpeg(tmp_path / "a.jpg")
    original = p.read_bytes()
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 2 and "image data changed" in files["a.jpg"]["reason"]
    assert p.read_bytes() == original


def test_exif_signature_hidden_in_a_kept_segment_fails_and_restores(tmp_path, monkeypatch, capsys):
    # An Adobe APP14 segment is kept (it is needed to decode), so the segment reader alone
    # would pass this; the parser-free signature search must not.
    hidden = b"\xff\xee\x00\x12Adobe" + b"Exif\x00\x00" + b"\x00" * 5
    _break_cleaner(monkeypatch, lambda d: d[:2] + hidden + d[2:])
    p = make_jpeg(tmp_path / "a.jpg")
    original = p.read_bytes()
    code, files, _ = media_json(monkeypatch, capsys, tmp_path, "a.jpg", "--apply")
    assert code == 2 and "EXIF signature" in files["a.jpg"]["reason"]
    assert p.read_bytes() == original


def test_walk_uses_include_case_insensitively_and_skips_the_backup_dir(tmp_path, monkeypatch, capsys):
    (tmp_path / "deep" / "er").mkdir(parents=True)
    make_jpeg(tmp_path / "deep" / "er" / "UP.JPG")
    (tmp_path / "notes.txt").write_text("hi", encoding="utf-8")
    (tmp_path / ".scrub" / "backup" / "x").mkdir(parents=True)
    make_jpeg(tmp_path / ".scrub" / "backup" / "x" / "old.jpg")
    _code, files, _ = media_json(monkeypatch, capsys, tmp_path, ".")
    assert set(files) == {"deep/er/UP.JPG"}


def test_include_from_config_limits_the_walk(tmp_path, monkeypatch, capsys):
    write_config(tmp_path, '[media]\ninclude = ["keep/**/*.png"]\n')
    (tmp_path / "keep").mkdir()
    make_png(tmp_path / "keep" / "a.png")
    make_png(tmp_path / "b.png")
    make_jpeg(tmp_path / "keep" / "c.jpg")
    _code, files, _ = media_json(monkeypatch, capsys, tmp_path, ".")
    assert set(files) == {"keep/a.png"}


def test_config_errors_exit_2(tmp_path, monkeypatch, capsys):
    make_jpeg(tmp_path / "a.jpg")
    for bad in ('[media]\nprovenance = "strip"\n',  # strip needs a reason
                '[media]\nmode = "everything"\n',
                '[media]\nhook = "maybe"\n',
                '[media]\nincluded = ["*.jpg"]\n'):
        write_config(tmp_path, bad)
        code, text = media(monkeypatch, capsys, tmp_path, "a.jpg")
        assert code == 2, bad
        assert "error" in text


def test_init_writes_the_media_table(repo, monkeypatch, capsys):
    import tomllib

    from scrub.media.settings import MEDIA_DEFAULTS
    monkeypatch.chdir(repo.root)
    assert main(["init"]) == 0
    data = tomllib.loads((repo.root / "scrub.toml").read_text("utf-8"))
    assert data["media"] == MEDIA_DEFAULTS
    assert MEDIA_DEFAULTS["mode"] == "privacy" and MEDIA_DEFAULTS["hook"] == "strip"
    assert MEDIA_DEFAULTS["provenance"] == "keep"


# ---- scrub check ----

def test_check_reports_media_findings_then_clean(repo, monkeypatch, capsys):
    make_jpeg(repo.root / "photo.jpg")
    repo.git("add", "photo.jpg")
    repo.commit("Add photo")
    monkeypatch.chdir(repo.root)
    assert main(["check", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    found = [f for f in data["findings"] if f["kind"] == "media"]
    assert found and found[0]["paths"] == ["photo.jpg"]
    assert "EXIF" in found[0]["fields"]["photo.jpg"]
    text_code = main(["check"])
    text = capsys.readouterr().out
    assert text_code == 1 and "photo.jpg" in text
    for secret in SECRETS:
        assert secret not in text
    assert main(["media", "photo.jpg", "--apply"]) == 0
    repo.git("add", "photo.jpg")
    repo.commit("Clean photo")
    capsys.readouterr()
    assert main(["check"]) == 0, capsys.readouterr().out


# ---- pre-commit hook ----

def _install(repo, monkeypatch, capsys, media_hook=None):
    if media_hook:
        repo.write_config(f'[media]\nhook = "{media_hook}"\n')
    monkeypatch.chdir(repo.root)
    assert main(["hook", "install"]) == 0
    capsys.readouterr()


def _commit(repo):
    return subprocess.run(["git", "commit", "-q", "-m", "Add photo"], cwd=repo.root,
                          capture_output=True)


def test_pre_commit_strip_cleans_the_staged_photo(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys)
    assert (repo.root / ".git" / "hooks" / "pre-commit").exists()
    make_jpeg(repo.root / "photo.jpg")
    repo.git("add", "photo.jpg")
    p = _commit(repo)
    assert p.returncode == 0, p.stderr
    blob = subprocess.run(["git", "show", "HEAD:photo.jpg"], cwd=repo.root,
                          capture_output=True).stdout
    for secret in SECRETS:
        assert secret.encode() not in blob
    assert b"Exif\x00\x00" in blob, "orientation stays"
    assert not repo.git("status", "--porcelain", "--", "photo.jpg").strip()


def test_pre_commit_block_refuses_and_changes_nothing(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys, "block")
    p = make_jpeg(repo.root / "photo.jpg")
    original = p.read_bytes()
    repo.git("add", "photo.jpg", "scrub.toml")
    r = _commit(repo)
    assert r.returncode != 0 and b"photo.jpg" in r.stderr
    assert p.read_bytes() == original
    for secret in SECRETS:
        assert secret.encode() not in r.stderr + r.stdout


def test_pre_commit_warn_commits_unchanged(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys, "warn")
    p = make_jpeg(repo.root / "photo.jpg")
    original = p.read_bytes()
    repo.git("add", "photo.jpg", "scrub.toml")
    r = _commit(repo)
    assert r.returncode == 0 and b"photo.jpg" in r.stderr
    assert subprocess.run(["git", "show", "HEAD:photo.jpg"], cwd=repo.root,
                          capture_output=True).stdout == original


def test_pre_commit_strip_refuses_a_partly_staged_photo(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys)
    p = make_jpeg(repo.root / "photo.jpg")
    repo.git("add", "photo.jpg")
    make_jpeg(p, orientation=3)  # changed again after staging
    changed = p.read_bytes()
    r = _commit(repo)
    assert r.returncode != 0 and b"unstaged" in r.stderr
    assert p.read_bytes() == changed


def test_install_skips_a_foreign_pre_commit_instead_of_failing(repo, monkeypatch, capsys):
    hook = repo.root / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho theirs\n", encoding="utf-8")
    monkeypatch.chdir(repo.root)
    assert main(["hook", "install"]) == 0
    out = capsys.readouterr().out
    assert hook.read_text("utf-8") == "#!/bin/sh\necho theirs\n"
    assert "pre-commit" in out and (repo.root / ".git" / "hooks" / "commit-msg").exists()


def test_walk_in_a_repo_skips_gitignored_files(repo, monkeypatch, capsys):
    repo.write(".gitignore", "private/\n")
    (repo.root / "private").mkdir()
    (repo.root / "pics").mkdir()
    make_jpeg(repo.root / "private" / "ignored.jpg")
    make_jpeg(repo.root / "pics" / "tracked.jpg")
    make_jpeg(repo.root / "untracked.jpg")
    repo.git("add", ".gitignore", "pics/tracked.jpg")
    repo.commit("Add a photo")
    _code, files, _ = media_json(monkeypatch, capsys, repo.root, ".")
    assert set(files) == {"pics/tracked.jpg", "untracked.jpg"}
