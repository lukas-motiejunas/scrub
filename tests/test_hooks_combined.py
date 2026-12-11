"""The ONE pre-commit hook: a text half ([docs] hook) and a media half ([media] hook).

Contract (scrub/hooks.py): both halves are planned read-only first; if either refuses, the
commit is refused, both are reported, and nothing is changed by either half.
"""

from __future__ import annotations

import subprocess

from mediafix import SECRETS, make_jpeg

from scrub.cli import main


def _install(repo, monkeypatch, capsys, config=""):
    if config:
        repo.write_config(config)
    monkeypatch.chdir(repo.root)
    assert main(["hook", "install"]) == 0
    capsys.readouterr()


def _commit(repo):
    return subprocess.run(["git", "commit", "-q", "-m", "Add"], cwd=repo.root, capture_output=True)


def _head_blob(repo, rel):
    return subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=repo.root,
                          capture_output=True).stdout


def _index_blob(repo, rel):
    return subprocess.run(["git", "show", f":{rel}"], cwd=repo.root, capture_output=True).stdout


def test_one_commit_strips_both_the_text_and_the_photo(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys)  # defaults: [docs] hook = strip, [media] hook = strip
    repo.write("a.md", "x\u200by\n")
    make_jpeg(repo.root / "photo.jpg")
    repo.git("add", "a.md", "photo.jpg")
    p = _commit(repo)
    assert p.returncode == 0, p.stderr
    assert _head_blob(repo, "a.md") == b"xy\n"
    blob = _head_blob(repo, "photo.jpg")
    assert not any(s.encode() in blob for s in SECRETS)
    err = p.stderr.decode("utf-8", "replace")
    assert "U+200B" in err and "photo.jpg" in err


def test_a_bidi_refusal_leaves_the_staged_photo_unstripped(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys)
    repo.write("a.md", "user\u202e admin\n")
    photo = make_jpeg(repo.root / "photo.jpg")
    original = photo.read_bytes()
    repo.git("add", "a.md", "photo.jpg")
    p = _commit(repo)
    assert p.returncode != 0
    err = p.stderr.decode("utf-8", "replace")
    assert "BLOCKING" in err and "photo.jpg" in err and "not stripped" in err
    assert photo.read_bytes() == original
    assert _index_blob(repo, "photo.jpg") == original
    assert not (repo.root / ".scrub").exists(), "no media backup: nothing was stripped"


def test_a_media_block_leaves_the_staged_text_unfixed(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys, '[media]\nhook = "block"\n')
    repo.write("a.md", "x\u200by\n")
    make_jpeg(repo.root / "photo.jpg")
    repo.git("add", "a.md", "photo.jpg", "scrub.toml")
    p = _commit(repo)
    assert p.returncode != 0
    err = p.stderr.decode("utf-8", "replace")
    assert "U+200B" in err and "photo.jpg" in err and "text not fixed" in err
    assert _index_blob(repo, "a.md") == "x\u200by\n".encode()
    assert (repo.root / "a.md").read_text("utf-8") == "x\u200by\n"


def test_each_half_follows_its_own_mode(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys, '[docs]\nhook = "warn"\n[media]\nhook = "strip"\n')
    repo.write("a.md", "x\u200by\n")
    make_jpeg(repo.root / "photo.jpg")
    repo.git("add", "a.md", "photo.jpg", "scrub.toml")
    p = _commit(repo)
    assert p.returncode == 0, p.stderr
    assert _head_blob(repo, "a.md") == "x\u200by\n".encode()  # warn: as staged
    assert not any(s.encode() in _head_blob(repo, "photo.jpg") for s in SECRETS)  # stripped


def test_media_hook_off_still_runs_the_text_half(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys, '[media]\nhook = "off"\n')
    repo.write("a.md", "x\u202ey\n")
    repo.git("add", "a.md", "scrub.toml")
    assert _commit(repo).returncode != 0


def test_install_with_a_foreign_pre_commit_says_text_and_media_are_not_covered(repo, monkeypatch, capsys):
    hook = repo.root / ".git" / "hooks" / "pre-commit"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("#!/bin/sh\necho theirs\n", encoding="utf-8")
    monkeypatch.chdir(repo.root)
    assert main(["hook", "install"]) == 0
    out = capsys.readouterr().out
    assert "text and media" in out and "pre-push still checks" in out
    assert hook.read_text("utf-8") == "#!/bin/sh\necho theirs\n"


def test_install_twice_writes_each_hook_once(repo, monkeypatch, capsys):
    _install(repo, monkeypatch, capsys)
    _install(repo, monkeypatch, capsys)
    hooks = repo.root / ".git" / "hooks"
    for name in ("commit-msg", "pre-commit", "pre-push"):
        assert (hooks / name).read_text("utf-8").count("scrub-hook v1") == 1
