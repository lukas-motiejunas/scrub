# STATUS

Last updated 2026-12-11. Everything under "Proven" was run on the owner's PC (Windows 10, git
2.45.1.windows.1, uv 0.13.13, Python 3.13.7 for scrub, git-filter-repo a40bce548d2c under
Python 3.8.10). Nothing here was run on Linux.

## Proven (2026-12-11)

`uv run pytest -q` -> **130 passed in 38.87s**. Each test builds throwaway repos under pytest's
tmp dir with git's global/system config switched off and HOME pointed into tmp.

| Spec item | Test(s) |
| --- | --- |
| Trailer and badge removed; human co-author and Signed-off-by survive | `test_msgfilter.py::test_trailer_and_badge_removed_human_and_signoff_survive`, `test_history.py::test_apply_rewrites_every_commit_and_tag_and_keeps_what_is_protected`, `test_hooks.py::test_commit_msg_strip_mode_strips_ai_trailer_keeps_human_and_signoff` |
| A prose mention survives | `test_msgfilter.py::test_prose_mention_in_body_survives` (+ 2 more), and the history/hook tests above |
| Personal folders untracked, still on disk, `.gitignore` updated | `test_worktree.py::test_apply_untracks_keeps_files_on_disk_and_updates_gitignore` (checked with `git check-ignore`) |
| LICENSE protection is an error | `test_worktree.py::test_licence_match_is_an_error_and_changes_nothing`, `test_check.py::test_protected_licence_match_is_an_error_exit_2`, `test_history.py::test_licence_rule_aborts_before_any_backup_or_rewrite`, `test_paths.py::test_licence_family_is_protected` (12 names) |
| History rewrite removes trailers and paths in all commits (and tags); bundle exists and verifies | `test_history.py::test_apply_rewrites_every_commit_and_tag_...`, `test_apply_writes_a_verified_bundle_with_the_old_history_first` (also clones the bundle and finds the old HEAD) |
| Preview == apply (same callback) | `test_history.py::test_preview_is_exactly_what_apply_writes` |
| `check` exits 1 then 0 after the fix | `test_check.py::test_check_exits_1_then_0_after_the_fix`, `test_history.py::test_check_exits_1_before_and_0_after_the_history_fix` |
| commit-msg strips; block mode refuses; warn; off | `test_hooks.py` (real `git commit` through Git for Windows' hook runner) |
| pre-push refuses on findings | `test_hooks.py::test_pre_push_refuses_on_findings`, `..._a_claude_trailer` (real `git push` to a temp bare repo, refused, bare repo stays empty) |
| `--apply` guards: dirty tree, merge in progress, typed name, failed bundle verify, missing filter-repo | `test_history.py` (one test each) |
| Never pushes | `test_history.py::test_never_pushes_and_prints_the_push_commands` (upstream refs unchanged) |
| Signed-off-by / catch-all Co-authored-by patterns refused | `test_msgfilter.py`, `test_config.py` |
| Path matcher == gitignore | `test_paths.py::test_matcher_agrees_with_git_check_ignore` (11 patterns x 22 paths vs `git check-ignore --no-index`) |
| msgfilter parses as Python 3.8 | `test_msgfilter.py::test_module_parses_as_python_3_8`; filter-repo really runs it under 3.8 in every apply test |
| Hostile repo content | `test_hooks.py::test_a_scrub_package_inside_the_repo_cannot_hijack_the_hook`, `test_check.py::test_a_git_exe_inside_the_repo_is_never_run`, `test_check.py::test_terminal_control_characters_...`, `test_report.py`, `test_worktree.py::test_symlinked_gitignore_is_refused`, `test_history.py::test_printed_remote_urls_never_show_credentials` |

Measured by hand, 2026-12-11:
- `uv tool install <this folder>` and `uvx --from <this folder> scrub --version` both print
  `scrub 0.1.0` (with `UV_TOOL_DIR`/`UV_TOOL_BIN_DIR` pointed at a temp dir).
- The installed commit-msg launcher runs under `py -3.8` (the PC's default `python`) and strips
  a Claude trailer: exit 0, message cleaned.
- The fallback `py -3.8 -I -m git_filter_repo --version` prints `a40bce548d2c`, exit 0.
- `scrub check` on this repo: exit 0 (11 commits, 29 paths at the time).

## Dogfood (2026-12-11, real output)

Run with the `scrub.exe` from `uv tool install` (temp tool dir) on a temp clone of this repo at
commit 81a8c78. `$T` = the temp dir. The only config change moves `backup_dir` into `$T`,
passed with `--config` from outside the clone, so the clone stays untouched. The
`.superpowers/` file needs `git add -f` because this repo's own `.gitignore` ignores it.

```text
== setup: temp clone of the scrub repo; config only moves backup_dir into the temp dir ==
$ cat $T/dogfood.toml
backup_dir = "$T/backups"
[exit 0]

$ git remote -v
origin	<path-to>/scrub (fetch)
origin	<path-to>/scrub (push)
[exit 0]

== step 1: commit with a Claude trailer + a .superpowers/ file ==
$ git add -f .superpowers/plan.md notes/dogfood.md
[exit 0]

$ git commit -q -m Add dogfood notes -m Testing scrub on itself; this prose mentions Claude and must survive. -m 🤖 Generated with [Claude Code](https://claude.com/claude-code) -m Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
[exit 0]

$ git log -1 --format=%B
Add dogfood notes

Testing scrub on itself; this prose mentions Claude and must survive.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

[exit 0]

$ git show --stat --format=%h HEAD
b940cc9

 .superpowers/plan.md | 1 +
 notes/dogfood.md     | 1 +
 2 files changed, 2 insertions(+)
[exit 0]

== step 2: scrub check (must exit 1) ==
$ $T/bin/scrub.exe check --config $T/dogfood.toml
scrub 0.1.0 check | repo clone | config: $T\dogfood.toml
Scanned 15 commits (HEAD) and 32 paths (tracked files (git ls-files)).
Example b940cc9758:
  | Add dogfood notes
  | 
  | Testing scrub on itself; this prose mentions Claude and must survive.
  |-🤖 Generated with [Claude Code](https://claude.com/claude-code)
  |-Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

-- Findings --
  - *Generated with [Claude Code]*   1 commit
  - Co-Authored-By: Claude*          1 commit
  - .superpowers/                    1 path
  -     .superpowers/plan.md         
-- Protected / skipped --
  (nothing)
-- Undo --
  check is read-only; it changed nothing.
  Fix tracked paths:   scrub git --apply            (untrack + .gitignore, files stay on disk)
  Fix past commits:    scrub git --history --apply  (rewrites history after a verified backup)
[exit 1]

== step 3: scrub git --history --apply --yes ==
$ $T/bin/scrub.exe git --history --apply --yes --config $T/dogfood.toml
scrub 0.1.0 git --history | repo clone | 15 commits, 0 annotated tags | config: $T\dogfood.toml
git-filter-repo: a40bce548d2c via `C:\Program Files\Git\mingw64\bin\git.exe filter-repo`
Example b940cc9758:
  | Add dogfood notes
  | 
  | Testing scrub on itself; this prose mentions Claude and must survive.
  |-🤖 Generated with [Claude Code](https://claude.com/claude-code)
  |-Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
Backup: $T/backups/clone-20261210T235607Z.bundle (git bundle verify: ok)
Commits: 15 before, 15 after.
Re-scan after rewrite: 0 message(s) and 0 path(s) still match (clean).
They are untracked now; run `scrub git --apply` to add the ignore rules.

-- Changed --
  - *Generated with [Claude Code]*   1 / 15 commits
  - Co-Authored-By: Claude*          1 / 15 commits
  - .superpowers/                    1 path(s), in 1 commit(s)
  -     .superpowers/plan.md         
-- Protected / skipped --
  = personal files on disk           1 put back after filter-repo's reset --hard (copies in $T/backups/clone-20261210T235607Z-files)
  = remote(s) origin                 removed by filter-repo; scrub never pushes
-- Undo --
  Restore the old history into a new folder:
    git clone $T/backups/clone-20261210T235607Z.bundle clone-restored
  (The bundle holds every ref as it was before the rewrite; filter-repo's old->new id map is in $T/clone/.git/filter-repo/commit-map.)
  To publish the rewrite (YOU run these; scrub never pushes):
    git remote add origin '<path-to>/scrub'
    git fetch origin
    git push --force-with-lease origin --all
    git push --force-with-lease origin --tags
[exit 0]

== step 4: scrub check (must exit 0) ==
$ $T/bin/scrub.exe check --config $T/dogfood.toml
scrub 0.1.0 check | repo clone | config: $T\dogfood.toml
Scanned 15 commits (HEAD) and 31 paths (tracked files (git ls-files)).

-- Findings --
  (nothing)
-- Protected / skipped --
  (nothing)
-- Undo --
  check is read-only; it changed nothing.
  Fix tracked paths:   scrub git --apply            (untrack + .gitignore, files stay on disk)
  Fix past commits:    scrub git --history --apply  (rewrites history after a verified backup)
[exit 0]

$ git log -1 --format=%B
Add dogfood notes

Testing scrub on itself; this prose mentions Claude and must survive.

[exit 0]

$ git show --stat --format=%h HEAD
adcf593

 notes/dogfood.md | 1 +
 1 file changed, 1 insertion(+)
[exit 0]

$ git log --all --oneline -- .superpowers
[exit 0]

$ ls .superpowers
plan.md
[exit 0]

$ git remote -v
[exit 0]

== step 5: restore from the bundle ==
$ git bundle verify $T/backups/clone-20261210T235607Z.bundle
The bundle contains these 4 refs:
b940cc97581d09004dfb3852decd45e0a72f0e85 refs/heads/master
81a8c786ef4e441d942ef435d6996d1dc85cd5f2 refs/remotes/origin/HEAD
81a8c786ef4e441d942ef435d6996d1dc85cd5f2 refs/remotes/origin/master
b940cc97581d09004dfb3852decd45e0a72f0e85 HEAD
The bundle records a complete history.
The bundle uses this hash algorithm: sha1
$T/backups/clone-20261210T235607Z.bundle is okay
[exit 0]

$ git clone -q $T/backups/clone-20261210T235607Z.bundle $T/restored
[exit 0]

$ git log -1 --format=%B
Add dogfood notes

Testing scrub on itself; this prose mentions Claude and must survive.

🤖 Generated with [Claude Code](https://claude.com/claude-code)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>

[exit 0]

$ git ls-tree -r --name-only HEAD -- .superpowers notes
.superpowers/plan.md
notes/dogfood.md
[exit 0]

== the scrub repo itself was not touched ==
$ git log -1 --format=%h
81a8c78
[exit 0]

$ git remote -v
[exit 0]

```

Earlier dogfood runs found two bugs, fixed test-first before this run:
- A commit whose only file was `.superpowers/…` became empty and filter-repo dropped it, message
  and all, but the report said nothing. It now prints the commit count before and after.
- The remote path has spaces, so parsing `git remote -v` lost it and no push commands were
  printed. Now one `git remote get-url` call per remote, and the URL is shell-quoted.

## Not built (out of the approved MVP)

- The proposal's `docs`/`text` and `media` commands, `--report FILE`, and `[tool.scrub]` in
  `pyproject.toml`.
- `rich` output (plain ASCII report instead; costs no dependency).
- `scrub init` does not print the Claude Code `attribution` snippet; the README mentions the
  setting instead.
- Replace-instead-of-delete for trailers (proposal open question 1).

## Not checked

- **Linux**: no run at all. The `python3` shebang path, file modes and the hooks are untested there.
- **Signed commits/tags**: not tested. filter-repo drops signatures (per its docs, not measured).
- **`git worktree` checkouts, submodules, bare repos, non-UTF-8 commit encodings, and a
  `core.commentChar` other than `#`**: not tested.
- **`core.hooksPath` warning in `scrub hook install`**: written, not tested.
- **Large repos**: no timing beyond the test suite (largest test repo: about 5 commits).
- **Claude Code `attribution` setting** named in the README: taken from the proposal, not
  re-checked against the docs today.

## ASSUMED (decided during the build, nobody to ask; each is easy to change)

1. Git identity is repo-local `Lukas Motiejūnas <lukas-motiejunas@users.noreply.github.com>`;
   the owner may swap it for his numbered no-reply address before the first push.
2. `scrub.toml` uses flat top-level keys plus `version = 1` (the proposal sketched a `[git]` table).
3. `keep_paths` still wins when `remove_whole_claude_dir = true`; empty `keep_paths` to remove
   the shared `.claude/settings.json` and hooks too.
4. `scrub git --apply` writes **every** `remove_paths` rule to `.gitignore`, not only the ones that
   matched tracked files, so new files are ignored too. It stages; it never commits.
5. `scrub git --history --apply` puts personal files back on disk after filter-repo's
   `reset --hard`, but does not edit `.gitignore`; it tells you to run `scrub git --apply`.
6. filter-repo runs with `--force` (our verified bundle replaces its fresh-clone check) and
   `--replace-refs update-no-add` (no new replace refs; existing ones are kept up to date).
7. `scrub hook install` acts at once (no dry run; `uninstall` is the undo). `hook = "off"` turns
   off only commit-msg; pre-push checks whenever it is installed.
8. Hooks fail closed on a broken `scrub.toml` or a missing interpreter (bypass: `--no-verify`).
   They need `python` (Windows) or `python3` (Linux) on PATH to start the launcher.
9. Licence protection: the names LICENSE, LICENCE, COPYING, NOTICE, AUTHORS, CREDITS,
   case-insensitive, alone or followed by `.`, `-` or `_`, at any depth.
10. Message rules: the trailer block is strict (every line `Token: value`); line rules never
    remove the subject line, a `Signed-off-by:` line, or a `Co-authored-by:` line.
11. `scrub check RANGE` checks paths **added or modified** in the range; without a range, the
    tracked files.
12. On Windows only `.exe`/`.com` are run, found on PATH, never in the current directory.
13. Remote URLs are over-redacted when ambiguous (`scheme://***`).
14. Tests prove "pre-push lets clean commits through" by calling the hook as git does, without
    a real successful push (fence: never push). The refusal tests do a real `git push` to a temp
    bare repo, which refuses.
15. `--json` output is ASCII-escaped so control characters can't reach a terminal.
