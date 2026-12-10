"""scrub git --history: preview == apply, verified bundle first, never pushes."""

import subprocess

import pytest
from conftest import CLAUDE_COMMIT, init_repo

from scrub import history
from scrub.cli import main
from scrub.config import load


def build(repo, backup):
    repo.write_config(f'backup_dir = "{backup.as_posix()}"\n')
    repo.commit("Initial\n", {"README.md": "hi\n", "LICENSE": "MIT\n",
                              "scrub.toml": (repo.root / "scrub.toml").read_text("utf-8")})
    repo.commit(CLAUDE_COMMIT, {"src/a.py": "a\n", ".superpowers/plan.md": "plan\n",
                                ".claude/settings.json": "{}\n",
                                ".claude/settings.local.json": "{}\n"})
    repo.git("tag", "-a", "v0.1", "-m",
             "Release\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>")
    repo.git("checkout", "-q", "-b", "feature")
    repo.commit("Feature\n\nCo-authored-by: Assistant <noreply@anthropic.com>\n",
                {".remember/now.md": "now\n", "src/b.py": "b\n"})
    repo.git("checkout", "-q", "main")


def refs(repo):
    return repo.git("for-each-ref", "--format=%(refname) %(objectname)")


def scrub(repo, monkeypatch, capsys, *args):
    monkeypatch.chdir(repo.root)
    code = main(["git", "--history", *args])
    out = capsys.readouterr()
    return code, out.out, out.err


PERSONAL = {".superpowers/plan.md", ".claude/settings.local.json", ".remember/now.md"}


def test_dry_run_changes_nothing_and_shows_counts(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    before = refs(repo)
    code, out, _ = scrub(repo, monkeypatch, capsys)
    assert code == 0, out
    assert refs(repo) == before
    assert not (tmp_path / "backups").exists()
    assert "DRY RUN" in out
    assert "Co-Authored-By: Claude*" in out and "1 / 3 commits, 1 tag" in out
    assert "Co-authored-by: *noreply@anthropic.com*" in out
    assert "1 tag" in out
    for p in PERSONAL:
        assert p in out


def test_preview_is_exactly_what_apply_writes(repo, tmp_path, monkeypatch, capsys):
    """Same callback: the cleaned messages the preview computes are the messages after apply."""
    build(repo, tmp_path / "backups")
    cfg = load(repo.root)
    p = history.preview(repo.root, cfg)
    ex = p.messages.examples
    predicted = sorted(after for sha, (_b, after) in ex.items() if sha in p.commits)
    predicted_tag = next(after for sha, (_b, after) in ex.items() if sha in p.tags)
    untouched = sorted(m.encode() for m in repo.messages() if "Claude" not in m and "Assistant" not in m)
    code, out, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 0, out + err
    actual = sorted(m.encode() for m in repo.messages())
    assert actual == sorted(predicted + untouched)
    tag_obj = repo.git("cat-file", "tag", "v0.1").encode()
    assert tag_obj.split(b"\n\n", 1)[1] == predicted_tag


def test_apply_rewrites_every_commit_and_tag_and_keeps_what_is_protected(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    code, out, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 0, out + err
    msgs = repo.messages()
    joined = "\n".join(msgs)
    assert "noreply@anthropic.com" not in joined
    assert "Generated with" not in joined
    assert "Co-authored-by: Lukas <lukas@example.com>" in joined
    assert "Signed-off-by: Test Human <human@example.com>" in joined
    assert "We asked Claude to explain the parser" in joined
    tag_msg = repo.git("cat-file", "-p", "v0.1")
    assert "Claude" not in tag_msg and "Release" in tag_msg
    all_paths = repo.all_paths()
    assert not (PERSONAL & all_paths)
    assert {"README.md", "LICENSE", ".claude/settings.json", "src/a.py", "src/b.py"} <= all_paths
    assert "feature" in repo.git("branch")


def test_apply_writes_a_verified_bundle_with_the_old_history_first(repo, tmp_path, monkeypatch, capsys):
    backups = tmp_path / "backups"
    build(repo, backups)
    old_head = repo.git("rev-parse", "HEAD").strip()
    code, out, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 0, out + err
    bundles = list(backups.glob("demo-*.bundle"))
    assert len(bundles) == 1
    subprocess.run(["git", "bundle", "verify", str(bundles[0])], cwd=repo.root, check=True,
                   capture_output=True)
    # restore exactly as the report says
    restore = next(line.strip() for line in out.splitlines() if line.strip().startswith("git clone"))
    assert str(bundles[0].as_posix()) in restore
    restored = tmp_path / "restored"
    subprocess.run(["git", "clone", "-q", str(bundles[0]), str(restored)], check=True)
    r = subprocess.run(["git", "log", "--all", "--format=%H %B"], cwd=restored,
                       capture_output=True, text=True, encoding="utf-8").stdout
    assert old_head in r and "Co-Authored-By: Claude Opus 5.5" in r


def test_personal_files_stay_on_disk_after_the_rewrite(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    repo.git("checkout", "-q", "feature")
    code, out, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 0, out + err
    for p in PERSONAL:
        assert (repo.root / p).exists(), p


def test_check_exits_1_before_and_0_after_the_history_fix(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    monkeypatch.chdir(repo.root)
    assert main(["check"]) == 1
    assert scrub(repo, monkeypatch, capsys, "--apply", "--yes")[0] == 0
    assert main(["check"]) == 0


def test_never_pushes_and_prints_the_push_commands(tmp_path, monkeypatch, capsys):
    upstream = init_repo(tmp_path, "upstream")
    build(upstream, tmp_path / "backups")
    upstream_refs = refs(upstream)
    clone_dir = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(upstream.root), str(clone_dir)], check=True)
    from conftest import Repo
    work = Repo(clone_dir)
    work.git("config", "user.name", "T")
    work.git("config", "user.email", "t@example.com")
    code, out, err = scrub(work, monkeypatch, capsys, "--apply", "--yes")
    assert code == 0, out + err
    assert refs(upstream) == upstream_refs  # nothing was pushed
    import shlex
    added = next(line.strip() for line in out.splitlines() if "git remote add origin" in line)
    assert shlex.split(added)[-1].replace("\\", "/") == upstream.root.as_posix()
    assert "git push --force-with-lease" in out


def test_dirty_tree_is_refused(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    repo.write("README.md", "changed\n")
    before = refs(repo)
    code, _, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 2 and "clean" in err
    assert refs(repo) == before and not (tmp_path / "backups").exists()


def test_merge_in_progress_is_refused(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    repo.git("checkout", "-q", "-b", "other")
    repo.commit("Other\n", {"README.md": "other\n"})
    repo.git("checkout", "-q", "main")
    repo.commit("Main\n", {"README.md": "main\n"})
    repo.git("merge", "other", check=False)  # conflicts on README.md
    repo.git("add", "README.md")  # resolved but not committed: tree is "clean", merge is not
    before = refs(repo)
    code, _, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 2 and "merge" in err
    assert refs(repo) == before


def test_typed_repo_name_confirms(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    monkeypatch.setattr("builtins.input", lambda prompt="": "demo")
    code, out, err = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 0, out + err
    assert "noreply@anthropic.com" not in "".join(repo.messages())


def test_wrong_typed_name_aborts(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    monkeypatch.setattr("builtins.input", lambda prompt="": "yes")
    before = refs(repo)
    code, _, err = scrub(repo, monkeypatch, capsys, "--apply")
    assert code == 2 and "demo" in err
    assert refs(repo) == before


def test_licence_rule_aborts_before_any_backup_or_rewrite(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    repo.write_config(f'backup_dir = "{(tmp_path / "backups").as_posix()}"\n'
                      'remove_paths = [".superpowers/", "LICENSE"]\n')
    repo.git("commit", "-qam", "config")
    before = refs(repo)
    code, _, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 2 and "LICENSE" in err
    assert refs(repo) == before and not (tmp_path / "backups").exists()


def test_failed_bundle_verify_aborts_the_rewrite(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    monkeypatch.setattr(history, "verify_bundle", lambda root, path: (False, "simulated corruption"))
    before = refs(repo)
    code, _, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 2 and "verify" in err
    assert refs(repo) == before


def test_missing_filter_repo_is_said_clearly(repo, tmp_path, monkeypatch, capsys):
    build(repo, tmp_path / "backups")
    monkeypatch.setattr(history, "FILTER_REPO_CANDIDATES", [["git", "no-such-filter-repo"],
                                                            ["no-such-python-xyz", "-m", "x"]])
    code, _, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 2 and "git-filter-repo" in err and "not found" in err


def test_nothing_to_do_does_not_rewrite(repo, tmp_path, monkeypatch, capsys):
    repo.write_config(f'backup_dir = "{(tmp_path / "backups").as_posix()}"\n')
    repo.commit("Clean\n", {"a.txt": "a\n", "scrub.toml": (repo.root / "scrub.toml").read_text("utf-8")})
    before = refs(repo)
    code, out, _ = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 0 and "Nothing to rewrite" in out
    assert refs(repo) == before and not (tmp_path / "backups").exists()


@pytest.mark.parametrize("url, shown", [
    ("https://user:ghp_secret@github.com/o/r.git", "https://user:***@github.com/o/r.git"),
    ("https://ghp_secret@github.com/o/r.git", "https://***@github.com/o/r.git"),
    ("git@github.com:o/r.git", "git@github.com:o/r.git"),
    ("C:/repos/upstream", "C:/repos/upstream"),
    ("https://u:p@ss@host/r.git", "https://u:***@host/r.git"),
    ("https://host/r.git?token=abc#frag", "https://host/r.git?***"),
    ("https://u:pa/ss@host/r.git", "https://u:***@host/r.git"),
    ("https://u:pa?ss@host/r.git", "https://***"),
    ("https://u:pa#ss@host/r.git", "https://***"),
    ("https://host/r?x=a@b&token=S", "https://***"),
])
def test_printed_remote_urls_never_show_credentials(url, shown):
    assert history.redact_url(url) == shown


def test_commits_left_empty_are_dropped_and_the_report_says_so(repo, tmp_path, monkeypatch, capsys):
    """filter-repo prunes a commit whose only change was a removed path (measured in the
    dogfood run, 2026-12-11); the report must say a commit disappeared, not stay silent."""
    repo.write_config(f'backup_dir = "{(tmp_path / "backups").as_posix()}"\n')
    repo.commit("Initial\n", {"a.txt": "a\n", "scrub.toml": (repo.root / "scrub.toml").read_text("utf-8")})
    repo.commit("Only a plan\n\nCo-Authored-By: Claude <noreply@anthropic.com>\n",
                {".superpowers/plan.md": "p\n"})
    code, out, err = scrub(repo, monkeypatch, capsys, "--apply", "--yes")
    assert code == 0, out + err
    assert repo.messages() == ["Initial\n"]
    assert "2 before, 1 after" in out and "dropped" in out


def test_remote_path_with_spaces_is_reported_and_quoted(tmp_path, monkeypatch, capsys):
    """Found in the dogfood run: `git remote -v` split on whitespace lost a spaced path, so no
    push commands were printed at all."""
    upstream = init_repo(tmp_path / "with space", "upstream")
    build(upstream, tmp_path / "backups")
    clone_dir = tmp_path / "work"
    subprocess.run(["git", "clone", "-q", str(upstream.root), str(clone_dir)], check=True)
    from conftest import Repo
    work = Repo(clone_dir)
    work.git("config", "user.name", "T")
    work.git("config", "user.email", "t@example.com")
    code, out, err = scrub(work, monkeypatch, capsys, "--apply", "--yes")
    assert code == 0, out + err
    url = str(upstream.root)  # git clone records the path as given
    assert "origin" in out and "removed by filter-repo" in out
    added = next(line.strip() for line in out.splitlines() if "git remote add origin" in line)
    import shlex
    assert shlex.split(added)[-1].replace("\\", "/") == url.replace("\\", "/")
