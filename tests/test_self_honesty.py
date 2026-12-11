"""The toolkit is honest about itself: scrub's own files hold no raw hidden characters.

Read-only: walks this repo's files on disk (no git command runs against the real repo), skipping
what .gitignore excludes from the repo (.venv, caches, personal tool state).
"""

from pathlib import Path

from scrub import chars

REPO = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", ".venv", "__pycache__", ".pytest_cache", "dist", "build", ".superpowers",
             ".remember", ".claude"}


def hidden_in_tree(root: Path) -> list[str]:
    found = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts) or not p.is_file():
            continue
        data = p.read_bytes()
        if b"\0" in data[:8000]:
            continue  # binary
        text = data.decode("utf-8")  # every text file here must be UTF-8
        result = chars.scan(text, chars.Policy(mode="report"), path=rel.as_posix())
        found += [f.render(rel.as_posix()) for f in result.findings if f.counts]
    return found


def test_the_scan_bites(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "x.py").write_text("a = 1\u200b\n", encoding="utf-8")
    assert len(hidden_in_tree(tmp_path)) == 1


def test_this_repo_has_no_raw_hidden_characters():
    assert (REPO / "src" / "scrub" / "chars.py").exists()
    assert hidden_in_tree(REPO) == []
