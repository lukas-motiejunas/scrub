# scrub

scrub cleans a git repo before you share it. It removes two things:
- AI-attribution lines from commit and tag messages: the `Co-Authored-By: Claude …` trailer and
  the `🤖 Generated with [Claude Code]` badge;
- personal tool state from the tracked files and from history: `.claude/settings.local.json`,
  `.superpowers/`, `.remember/`, and similar.

Every command is a **dry run** until you add `--apply`. A history rewrite writes a **verified
backup bundle first**. scrub **never pushes**.

Windows first, Linux too. Python 3.12+ (uv provides it), git, and
[git-filter-repo](https://github.com/newren/git-filter-repo) for `--history`.

## Install

From a local checkout of this repo:

```sh
uv tool install "F:/path/to/scrub"         # puts `scrub` on your PATH (per user)
uvx --from "F:/path/to/scrub" scrub check  # or run it once without installing
```

`scrub git --history --apply` also needs git-filter-repo. scrub looks for `git filter-repo`,
then `py -3.8 -m git_filter_repo`, and says clearly if neither works. To install it:
`uv tool install git-filter-repo`.

## Commands

| Command | What it does | Changes anything? |
| --- | --- | --- |
| `scrub init` | Writes a commented `scrub.toml` with the defaults. Never overwrites one. | Writes 1 file |
| `scrub check [RANGE] [--json]` | Read-only audit. Exit **0** clean, **1** findings, **2** error. | No |
| `scrub git [--apply]` | Untracks matching paths (`git rm --cached`) and adds the rules to `.gitignore`. The files stay on disk. Staged, not committed. | Index + `.gitignore` |
| `scrub git --history [--apply] [--yes]` | Rewrites every commit and tag with git-filter-repo: removes the configured trailers and lines from messages, and the configured paths from every commit. | All history |
| `scrub hook install` / `uninstall` | commit-msg, pre-push and (media) pre-commit hooks in **this clone's** `.git/hooks` only. | `.git/hooks` |
| `scrub media [PATHS] [--apply] [--mode privacy\|full] [--json]` | Strips photo, video and audio metadata. Pixels and streams are never re-encoded. See [Media](#media-scrub-media). | The media files (backup first) |

All commands take `--config PATH` (default: `scrub.toml` at the repo root; built-in defaults if
there is none).

### `scrub check`
- No range: checks the messages of every commit reachable from `HEAD`, and the tracked files.
- With a range (`scrub check origin/main..HEAD`): checks those commits' messages and the files
  they add or modify. Deleting a personal file is the fix, so it is not a finding.
- `--json` prints the same data for CI: `findings`, `protected`, `errors`, `exit_code`.

### `scrub git --history`
1. The dry run (default) runs the **same message function** over `git rev-list --all` and every
   annotated tag that the rewrite will use. It shows counts per rule, the paths, and an example.
2. `--apply` refuses unless:
   - git-filter-repo is found;
   - no merge, rebase, cherry-pick or revert is in progress;
   - the tracked tree is clean;
   - you type the repo name (or pass `--yes` in scripts).
3. It writes `git bundle create <backup_dir>/<repo>-<UTC>.bundle --all`, then runs
   `git bundle verify`. If the verify fails, it stops with history untouched.
4. It runs filter-repo. filter-repo ends with `git reset --hard`, which would delete the personal
   files from your disk; scrub copies them aside first and puts them back.
5. It re-scans the result. Then it prints:
   - the restore command;
   - the `git remote add` / `fetch` / `push --force-with-lease` commands, for **you** to run.

   filter-repo removes `origin` itself after a rewrite. Credentials in remote URLs are hidden
   (`***`); if a URL is shown as `scheme://***`, re-add it from your own records.

### Hooks
- **commit-msg** reads `hook` from `scrub.toml` at every commit:
  - `off`: does nothing;
  - `warn`: prints what it would remove;
  - `strip` (default): removes it;
  - `block`: refuses the commit.
- **pre-push** runs `scrub check` on the commits being pushed and refuses the push on findings.
- They are small Python launchers that re-run scrub with the Python that installed them
  (isolated mode `-I`). They need `python` (Windows) or `python3` (Linux) on PATH to start.
  scrub never overwrites or removes a hook it did not install.

## Configuration (`scrub.toml`)

```toml
version = 1
remove_trailers = ["Co-Authored-By: Claude*", "Co-authored-by: *noreply@anthropic.com*"]
remove_lines    = ["*Generated with [Claude Code]*", "*Generated with Claude Code*"]
remove_paths    = [".claude/settings.local.json", ".claude/**/*.local.*", "CLAUDE.local.md",
                   ".superpowers/", ".remember/"]
remove_whole_claude_dir = false   # true adds ".claude/" and "CLAUDE.md" to remove_paths
keep_paths      = [".claude/settings.json", ".claude/hooks/"]   # wins over remove_paths
hook            = "strip"         # off | warn | strip | block
backup_dir      = "~/.scrub/backups"
```

- **Message patterns** are globs where only `*` and `?` are wildcards; `[` is literal, so the
  badge pattern means what it says. They match a whole line, and the token before `:` is
  case-insensitive, as in git.
- **Path patterns** follow `.gitignore` rules (a test checks them against `git check-ignore`).
- An unknown key, a wrong type or an unsafe pattern is an error (exit 2). scrub never guesses.

## Media (`scrub media`)

scrub is meant for any file, photos and video included. `scrub media` (default: the current
folder) is a dry run until `--apply`. Folders are walked with `[media] include`
(case-insensitive; in a repo, only files git would see: tracked or untracked-not-ignored).
Explicit file paths are always processed.

| Format | How | `privacy` mode drops | Kept |
| --- | --- | --- | --- |
| JPEG | pure Python, marker segments | EXIF (APP1), XMP, IPTC/Photoshop (APP13), comments, MPF, FlashPix, vendor APPn, JFIF thumbnails, data after EOI | ICC profile (APP2), Adobe (APP14), C2PA/JUMBF (APP11), orientation |
| PNG | pure Python, chunks (CRC checked) | tEXt, zTXt, iTXt, eXIf, tIME, unknown ancillary chunks, data after IEND | iCCP, gAMA, cHRM, sRGB, pHYs, APNG chunks, caBX (C2PA), orientation |
| WebP | pure Python, RIFF chunks; VP8X flags and RIFF size fixed | EXIF, XMP, unknown chunks | ICCP, C2PA, orientation |
| GIF | pure Python, blocks | comment and application extensions | NETSCAPE2.0 / ANIMEXTS1.0 (loop count), C2PA |
| mp4 mov m4a mkv webm mp3 | ffmpeg `-map 0 -map_metadata -1 -map_chapters -1 -c copy` + bitexact flags | global and per-stream tags, chapters, uuid XMP boxes | the streams, bit for bit |
| HEIC / AVIF | | not supported yet: reported, never touched | |

- **`full` mode** also drops the ICC profile. Orientation is kept in both modes.
- **Orientation** is never applied to the pixels (a lossless JPEG rotation needs a DCT-domain
  transform scrub does not have). A one-field EXIF that holds only Orientation is written instead.
- **Provenance.** C2PA/JUMBF and IPTC `DigitalSourceType` are kept (DigitalSourceType as a
  one-property XMP). They are dropped only in `full` mode with `provenance = "strip"`, which
  needs a `provenance_reason`; every report prints it. Editing a file with a C2PA manifest may
  invalidate the manifest even though it is kept; the report says so. A video whose C2PA box
  would be lost to the stream copy is skipped instead.
- **Verified, then kept.** Before the write: a backup copy in `.scrub/backup/<UTC>/<path>`
  (checked by hash; the folder ignores itself). Then a temp file and an atomic replace. Then the
  file is read back: images are re-parsed (no dropped part may remain, the pixel-carrying parts
  must be byte-identical, and a byte search finds no EXIF/XMP/IPTC signature outside what is
  kept on purpose); videos are re-probed (same streams and codecs, same `-f streamhash`
  per-stream packet hashes, no tag outside ffmpeg's own defaults, no removed value in the
  bytes). Any problem puts the original back and fails the file (exit 2).
- **ffmpeg** is looked up on PATH, then in WSL (`wsl.exe -d Ubuntu-24.04 -e ffmpeg`). Without
  one, videos are reported as "video: ffmpeg not available" and left alone.
- **Reports name fields, never values**: "EXIF (9 tags: Make, Model, BodySerialNumber,
  GPSInfo, ...)", never the serial or the coordinates.
- `scrub check` reports media findings too (the working-tree copies of the media paths in
  scope). The **pre-commit** hook checks staged media in privacy mode; `[media] hook`:
  `off | warn | strip | block` (default `strip`: cleans the staged file and re-adds it; a file
  with unstaged changes refuses the commit instead). A foreign pre-commit hook is left alone.

```toml
[media]
include = ["**/*.{jpg,jpeg,png,webp,gif,mp4,mov,m4a,mkv,webm,mp3}"]
mode = "privacy"      # privacy | full
hook = "strip"        # off | warn | strip | block (pre-commit, privacy mode)
provenance = "keep"   # keep | strip (strip needs provenance_reason; full mode only)
# provenance_reason = "profile openly labelled as AI"
```

Limits: codec-level strings inside the packets (for example the x264 settings) stay, because
removing them changes the packets. Cover art inside audio files is kept and not inspected.
Data after a JPEG's EOI (MPF secondary images, motion-photo video, HDR gain maps) is dropped.

## Safety model

Protected **in code**. No flag turns these off, and each has a test:
- **Licence files.** LICENSE, LICENCE, COPYING, NOTICE, AUTHORS and CREDITS (any suffix, any
  depth) are never removed. A `remove_paths` rule that matches one is an **error** that stops
  the command before any change.
- **Sign-offs.** `Signed-off-by:` is never removed. A `Signed-off-by` entry in `remove_trailers`
  is a config error.
- **Human co-authors.** A `Co-authored-by:` line is removed only when it matches a configured
  pattern. A catch-all such as `Co-authored-by: *` is refused, because it would remove humans.
- **Only the trailer block.** Trailer rules touch only the last paragraph, and only when every
  line in it is `Token: value`. A sentence in the body that mentions Claude is never touched.
- **Never run the repo's code.** git and Python are found on PATH, never in the current
  directory (Windows would otherwise run a `git.exe` shipped inside the repo). Hooks run in
  isolated mode, so a `scrub/` package inside the repo cannot replace scrub.
- **Output is escaped.** Commit text is shown with control characters and bidi overrides
  escaped, so a crafted message cannot rewrite your terminal or fake a report line.

Every command ends with the same three-part report: what changed (counts per rule), what was
protected or skipped and why, and how to undo it.

## Undo

| After | Undo |
| --- | --- |
| `scrub init` | Delete `scrub.toml`. |
| `scrub git --apply` | Before committing: run the `git restore --staged …` command the report prints, then delete the `# scrub:` block from `.gitignore`. After committing: `git revert HEAD`. The files never left your disk. |
| `scrub git --history --apply` | `git clone <backup_dir>/<repo>-<UTC>.bundle <repo>-restored` gives you every ref as it was. The report prints the exact path. filter-repo's old→new commit map is in `.git/filter-repo/commit-map`. |
| `scrub hook install` | `scrub hook uninstall` |
| `scrub media --apply` | Copy the originals back from `.scrub/backup/<UTC>/`; the report prints the path and a one-line copy command. |

## What a history rewrite cannot do

- **Every commit ID changes** from the first edited commit on. Anyone with a clone must
  re-clone. Open PRs and links to hashes break.
- **It does not un-publish.** Forks, old clones, caches and GitHub's PR refs keep the old
  history.
- **Signed commits lose their signatures.**
- **A commit that only added a removed path disappears.** Once that path is gone the commit is
  empty, and filter-repo drops it, message included. The report gives the commit count before
  and after; the bundle still has the commit.

## Known limits

- **AI patterns match names.** A human co-author whose name starts with "Claude" matches the
  default `Co-Authored-By: Claude*` rule. Narrow the pattern if that applies to you.
- **Strict trailer block.** scrub treats a last paragraph as trailers only if every line is
  `Token: value` (or a continuation). git also accepts mixed paragraphs, so scrub can leave a
  trailer alone where git would see one. It never errs the other way.
- **Comment character.** The commit-msg hook assumes the comment character is `#`
  (`core.commentChar`).
- **`core.hooksPath`.** If it is set, git ignores `.git/hooks`. `scrub hook install` warns you.

## Fix it at the source

The hooks are a safety net. To stop Claude Code writing the trailer at all, use its
`attribution` setting in the project's committed `.claude/settings.json` (see the Claude Code
settings docs). That is a team decision, so scrub never writes it.

## Licence

MIT. See [LICENSE](LICENSE).
