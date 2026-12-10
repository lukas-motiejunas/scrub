"""Path rules: gitignore semantics (checked against git itself) plus the protected-file guard."""

import subprocess

import pytest

from scrub.paths import is_protected, match, plan

PATTERNS = [
    ".claude/settings.local.json",
    ".claude/**/*.local.*",
    "CLAUDE.local.md",
    ".superpowers/",
    ".remember/",
    ".claude/",
    "CLAUDE.md",
    "docs/*.md",
    "**/build/",
    "a/**/z",
    "*.lo?",
]
PATHS = [
    ".claude/settings.local.json",
    ".claude/settings.json",
    ".claude/hooks/pre.local.sh",
    ".claude/agents/x/y.local.md",
    "sub/.claude/settings.local.json",
    "CLAUDE.local.md",
    "pkg/CLAUDE.local.md",
    "CLAUDE.md",
    "pkg/CLAUDE.md",
    ".superpowers/plan.md",
    "pkg/.superpowers/deep/x.md",
    ".superpowers",
    ".remember/now.md",
    "docs/a.md",
    "docs/sub/a.md",
    "src/build/out.o",
    "build/x",
    "a/z",
    "a/b/c/z",
    "x.log",
    "x.lo",
    "notes.md",
]


@pytest.mark.parametrize("pattern", PATTERNS)
def test_matcher_agrees_with_git_check_ignore(tmp_path, pattern):
    """Our matcher is a reimplementation of gitignore rules; git is the source of truth."""
    root = tmp_path / "r"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / ".gitignore").write_text(pattern + "\n", encoding="utf-8")
    p = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin", "-z"],
        cwd=root, input="\0".join(PATHS).encode() + b"\0", capture_output=True,
    )
    assert p.returncode in (0, 1), p.stderr
    git_says = {x for x in p.stdout.decode().split("\0") if x}
    ours = {path for path in PATHS if match(pattern, path)}
    assert ours == git_says


@pytest.mark.parametrize(
    "path",
    ["LICENSE", "LICENSE.md", "LICENSE-MIT", "licence.txt", "docs/COPYING", "COPYING.LESSER",
     "NOTICE", "NOTICE.txt", "AUTHORS", "AUTHORS.md", "CREDITS", "vendor/x/LICENSE"],
)
def test_licence_family_is_protected(path):
    assert is_protected(path)


@pytest.mark.parametrize("path", ["licenseplate.py", "README.md", "src/notices.py", "AUTHORSHIP.md"])
def test_lookalikes_are_not_protected(path):
    assert not is_protected(path)


def test_plan_sorts_paths_into_removed_kept_and_protected():
    paths = [".claude/settings.json", ".claude/settings.local.json", ".claude/hooks/a.py",
             "CLAUDE.md", "LICENSE", "src/main.py"]
    p = plan(paths, [".claude/", "CLAUDE.md", "LICENSE*"], [".claude/settings.json", ".claude/hooks/"])
    assert p.removed == {".claude/": [".claude/settings.local.json"], "CLAUDE.md": ["CLAUDE.md"]}
    assert p.kept == {".claude/settings.json": [".claude/settings.json"],
                      ".claude/hooks/": [".claude/hooks/a.py"]}
    assert p.protected == {"LICENSE*": ["LICENSE"]}


def test_negated_patterns_are_refused():
    with pytest.raises(ValueError):
        plan(["a"], ["!a"], [])
