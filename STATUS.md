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

## Media (branch `media`, 2026-12-11)

`scrub media [paths]`, the `[media]` table, media findings in `scrub check`, and the media
pre-commit hook. Measured on the same PC; ffmpeg 6.1.1 in WSL Ubuntu-24.04 (none on PATH).

`uv run pytest -q` -> **180 passed in 70.65s** (130 before + 50 media tests; the 7 video tests
ran, none skipped). The media tests alone: 50 passed in 13.98s.

| Spec item | Test(s) |
| --- | --- |
| Decoded pixels identical (Pillow decode before/after) | `test_media_images.py`: the JPEG, PNG, WebP (lossless) and GIF (2 frames) tests; the JPEG scan data byte-identical: `test_jpeg_entropy_data_is_byte_identical` |
| Kept / dropped per mode | JPEG privacy, full; PNG privacy, full; WebP privacy, full, orientation; GIF (one test each in `test_media_images.py`) |
| Orientation kept as a one-field EXIF | `dict(im.getexif()) == {0x0112: 6}` in the JPEG/PNG tests, `{0x0112: 8}` for WebP |
| C2PA kept in privacy and in full (keep); dropped only with full + strip + reason, reason printed; "may invalidate" printed | `test_jpeg_c2pa_*`, `test_provenance_strip_*` |
| DigitalSourceType kept alone | `test_xmp_digital_source_type_is_kept_alone_in_privacy_mode`, `test_png_xmp_with_digital_source_type_keeps_only_that` |
| Corrupt/truncated untouched with an error (exit 2) | truncated JPEG at 50% and 97%, PNG with one flipped letter (only the CRC catches it), garbage `.png`, unparsable EXIF |
| HEIC/AVIF "not supported yet", untouched | `test_heic_is_reported_not_supported_and_untouched` |
| Dry run changes nothing (no `.scrub/` either) | `test_dry_run_changes_nothing_and_writes_no_backup`, `test_video_dry_run_changes_nothing` |
| Backup first, self-ignored `.scrub/` | `test_apply_backs_up_the_original_first_in_a_self_ignored_dir` |
| Re-scan after write; survivor -> original restored, exit 2 | `test_a_field_that_survives_the_write_restores_the_original` (a COM segment), `test_changed_image_data_fails_and_restores` (one scan byte), `test_exif_signature_hidden_in_a_kept_segment_fails_and_restores` (byte search) |
| Video: tags gone, streamhash equal (mp4, mkv, mp3); re-encoding caught | `test_video_metadata_removed_streams_bit_identical[mp4/mkv/mp3]`, `test_reencoded_streams_fail_verification_and_the_original_stays` |
| No ffmpeg -> "video: ffmpeg not available", unchanged | `test_no_ffmpeg_reports_it_and_changes_nothing` |
| MP4 C2PA box + provenance keep -> skipped, unchanged | `test_mp4_with_a_c2pa_box_is_skipped_while_provenance_is_kept` |
| Report never prints values (text, JSON, check, hook) | `test_report_names_fields_but_never_prints_their_values`, `test_json_never_prints_values_either`, the check and block-hook tests, the video tests |
| `scrub check` media findings, `--json` | `test_check_reports_media_findings_then_clean` (exit 1, then 0 after `scrub media --apply`) |
| pre-commit strip / block / warn; partly staged refused; foreign pre-commit left alone | `test_pre_commit_*`, `test_install_skips_a_foreign_pre_commit_instead_of_failing` (real `git commit`) |
| Config validation | `test_config_errors_exit_2` (strip without reason, bad mode, bad hook, unknown key), `test_init_writes_the_media_table` |

**The tests bite (hand mutation, 2026-12-11).** 14 single-line breaks of the code, one at a
time: 10 were caught at first. The 4 that survived exposed real gaps (the pixel-equality check,
the signature byte search, the video streamhash comparison, and the PNG CRC check, whose test
was failing for another reason); I added or fixed a test for each, and all 4 are caught now.
Two later tests (the zlib cap, the in-repo walk) were each checked the same way: caught.

### Dogfood 1: the kasa-v2 screenshots (copied to a temp dir, never in place)

41 PNG files (3,849,834 bytes) from `mockups/kasa-v2/_shots/` copied to `$T/shots`.
**Result: 41 scanned, 0 changed: they carry no metadata at all.** An independent chunk inventory
(the test-side reader in `tests/mediafix.py`) agrees: every file has only `IHDR`, `IDAT`, `IEND`.
`--mode full` gives the same result.

```text
$ scrub media shots
scrub 0.1.0 media | scrub-media-dogfood.qmeh | mode privacy | config: defaults (no scrub.toml)
DRY RUN: nothing was changed. Re-run with --apply to act.
shots/dark-admin-1280.png  [png, privacy] clean: 144140 -> 144140 bytes; verify: nothing to remove
shots/dark-admin-390.png  [png, privacy] clean: 71063 -> 71063 bytes; verify: nothing to remove
... (39 similar lines)

-- Would change --
  (nothing)
-- Protected / skipped --
  = 41 files               already clean
-- Undo --
  (nothing to undo)
[exit 0]
```

### Dogfood 2: the same 41 screenshots with metadata spliced in

So the run has something to do: each screenshot was copied to `$T/injected` with five chunks
spliced in after `IHDR`, **without re-encoding**: `tEXt` (Author), `iTXt` XMP, `eXIf` (Make,
Model, BodySerialNumber, GPS; no Orientation), `tIME`, `zTXt` (Comment). All values are fake.
If scrub removes exactly those chunks and nothing else, every cleaned file must be
byte-identical to the original screenshot.

```text
$ scrub media injected --apply
scrub 0.1.0 media | scrub-media-dogfood.qmeh | mode privacy | config: defaults (no scrub.toml)
injected/dark-admin-1280.png  [png, privacy] cleaned: 144932 -> 144140 bytes; verify: ok
    removed: tEXt (Author); XMP; eXIf (9 tags: Make, Model, ExifIFD, BodySerialNumber, GPSInfo, 4 other); tIME; zTXt (Comment)
injected/dark-admin-390.png  [png, privacy] cleaned: 71855 -> 71063 bytes; verify: ok
    removed: tEXt (Author); XMP; eXIf (9 tags: Make, Model, ExifIFD, BodySerialNumber, GPSInfo, 4 other); tIME; zTXt (Comment)
... (39 similar pairs of lines)

-- Changed --
  - tEXt                   41 files
  - XMP                    41 files
  - eXIf                   41 files
  - tIME                   41 files
  - zTXt                   41 files
-- Protected / skipped --
  (nothing)
-- Undo --
  Originals are in C:\Users\<user>\AppData\Local\Temp\scrub-media-dogfood.qmeh\.scrub\backup\20261211T003126Z (same relative paths). To undo, copy them back:
    python -c "import shutil; shutil.copytree(r'C:\Users\<user>\AppData\Local\Temp\scrub-media-dogfood.qmeh\.scrub\backup\20261211T003126Z', r'C:\Users\<user>\AppData\Local\Temp\scrub-media-dogfood.qmeh', dirs_exist_ok=True)"
[exit 0]

$ python compare.py      # sha256 of each cleaned file vs the original screenshot
byte-identical to the original screenshot after cleaning: 41/41
```
- 41 of 41 cleaned, 41 verified ok, 41 backups in `.scrub/backup/20261211T003126Z/injected/`,
  `.scrub/.gitignore` = `*`.
- A second run: `41 files already clean`.
- `grep` for the fake values (serial, make, name, comment) in both reports: 0 hits.

### Dogfood 3: one video through WSL ffmpeg

A 3 s H.264/AAC clip made with WSL ffmpeg with fake `title`, `artist`, `comment`, `location`
and a stream `handler_name`, then cleaned with the scrub CLI (`$T/video_dogfood.py`):

```text
ffmpeg: ffmpeg in WSL Ubuntu-24.04
made clip.mp4: 45827 bytes
tag names before: {'format': ['artist', 'comment', 'compatible_brands', 'encoder', 'location', 'location-eng', 'major_brand', 'minor_version', 'title'], 'stream 0': ['encoder', 'handler_name', 'language', 'vendor_id'], 'stream 1': ['handler_name', 'language', 'vendor_id']}
streamhash before:
  0,v,SHA256=1583d2274e67fcaac188fa277cb4ebc0b532cc8f038458723b856c34ed0b4127
  1,a,SHA256=5316a9e6dab9342cbb4edb18d08e808429a7482a66e135ea1f235ffca7ebd1a7
$ scrub media video/clip.mp4 --apply
scrub 0.1.0 media | scrub-media-dogfood.qmeh | mode privacy | config: defaults (no scrub.toml)
video: ffmpeg in WSL Ubuntu-24.04
video/clip.mp4  [mp4, privacy] cleaned: 45827 -> 45638 bytes; verify: ok
    removed: title (format); artist (format); encoder (format); comment (format); location-eng (format); location (format); handler_name (stream 0); encoder (stream 0)

-- Changed --
  - title                  1 file
  - artist                 1 file
  - encoder                1 file
  - comment                1 file
  - location-eng           1 file
  - location               1 file
  - handler_name           1 file
-- Protected / skipped --
  (nothing)
-- Undo --
  Originals are in C:\Users\<user>\AppData\Local\Temp\scrub-media-dogfood.qmeh\.scrub\backup\20261211T003156Z (same relative paths). To undo, copy them back:
    python -c "import shutil; shutil.copytree(r'C:\Users\<user>\AppData\Local\Temp\scrub-media-dogfood.qmeh\.scrub\backup\20261211T003156Z', r'C:\Users\<user>\AppData\Local\Temp\scrub-media-dogfood.qmeh', dirs_exist_ok=True)"
[exit 0]
tag names after: {'format': ['compatible_brands', 'major_brand', 'minor_version'], 'stream 0': ['handler_name', 'language', 'vendor_id'], 'stream 1': ['handler_name', 'language', 'vendor_id']}
streamhash after:
  0,v,SHA256=1583d2274e67fcaac188fa277cb4ebc0b532cc8f038458723b856c34ed0b4127
  1,a,SHA256=5316a9e6dab9342cbb4edb18d08e808429a7482a66e135ea1f235ffca7ebd1a7
streamhash EQUAL
secret values in the report: none
```
The tags left after cleaning are ffmpeg's own defaults (`handler_name` = VideoHandler /
SoundHandler, `language` = und, `vendor_id`), which scrub's verify allows by value.

### Media: not checked
- **Real camera files**: no phone/camera JPEG, HEIC or video was tested; all fixtures are
  synthetic (Pillow, ffmpeg lavfi). MPF/motion-photo/HDR-gain-map JPEGs are handled by rule
  (trailing data dropped), not by a test on a real file.
- **C2PA validation**: no c2patool here; "may invalidate" is the documented caveat, not a
  measurement. The C2PA fixtures are structural fakes, not signed manifests.
- **mov, m4a, webm** through `scrub media`: not run. The same ffmpeg command, run by hand in
  the prototype on mov, m4a, webm (and mkv, mp3), removed the tags with equal streamhashes;
  through scrub, only mp4, mkv and mp3 ran (the tests).
- **A uuid XMP box in an mp4**: detection is written; no fixture goes through ffmpeg with one.
- **Video in the pre-commit hook** and in `scrub check` ranges: written, not tested.
- **ffmpeg on PATH** (non-WSL): the code path exists; this PC has none, so only WSL ran.
- **Linux**: not run. **Large files**: the largest test file is the 45 KB clip.
- **Symlinked media files** are skipped by code; no test (Windows symlinks need privileges).

### Media: ASSUMED (decided during the build)
1. Orientation is never applied to pixels; when it is not 1, a one-field EXIF (big-endian TIFF,
   Orientation only) is written in place of the old EXIF, in both modes. Values outside 1..8
   are dropped. EXIF that can't be parsed means the orientation can't be carried over, so the
   file is left untouched (exit 2).
2. DigitalSourceType is kept as a one-property XMP (only when it is a plain URI; otherwise the
   file is left untouched). In a GIF this is "not supported yet" (skipped).
3. Dropped as privacy: JFIF thumbnails (the JFIF density header stays), MPF, FlashPix, every
   unknown APPn/ancillary chunk/RIFF chunk, PNG `iDOT` (its offsets break when chunks move),
   data after EOI/IEND/RIFF/trailer. Kept: Adobe APP14 (needed to decode), PNG colour and
   animation chunks, GIF loop count. An unknown critical PNG chunk or GIF block = untouched.
4. An application extension whose identifier starts with `C2PA` is a GIF C2PA manifest.
5. `[media] hook` also accepts `off`. `--mode` on the command line overrides `[media] mode`;
   provenance comes only from scrub.toml, so its reason is on file.
6. `provenance = "strip"` in privacy mode is accepted and ignored (the report says so).
7. Explicit file arguments are processed whatever `include` says; folders use `include`
   (case-insensitive), and in a repo only files git would see (`ls-files -co --exclude-standard`).
8. `scrub check` reads the working-tree copy of each media path in scope; unreadable media are
   listed as skipped, not as errors (exit 2 stays for configuration errors).
9. The pre-commit hook works on the staged blob; in strip mode it only touches a file whose
   working copy equals the staged one. "ffmpeg not available" and unsupported formats warn
   but do not block; other unreadable files block in strip/block mode (fail closed).
10. `scrub hook install` skips a foreign pre-commit hook (reported) instead of failing, because
    many repos already use the pre-commit framework; commit-msg/pre-push keep the old rule.
11. `scrub media` exits 0 when every file is cleaned, clean or skipped; 2 when any file errors
    or fails verification. A dry run that finds metadata exits 0 (it is not `check`).
12. Removed video tag values of 8+ bytes are byte-searched in the output as an extra check;
    shorter values rely on ffprobe alone.
13. ffmpeg's own default tags after `-map_metadata -1` are allowed by exact value
    (`handler_name` VideoHandler/SoundHandler/..., `language` und, `vendor_id`, mkv `DURATION`,
    format `encoder` = `Lavf`, ftyp brands).
14. WSL is started with `wsl.exe -d Ubuntu-24.04 -e`, not `--` as specified: `--` runs a Linux
    shell, which expanded `$HOME` and `;` in a test file name (measured).

## Not built (out of the approved MVP)

- The proposal's `docs`/`text` command (another lane), `--report FILE`, and `[tool.scrub]` in
  `pyproject.toml`. (`media` is built: see Media above.)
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
