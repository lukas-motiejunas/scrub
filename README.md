# scrub

scrub cleans a git repo before you share it. It removes three things:
- AI-attribution lines from commit and tag messages: the `Co-Authored-By: Claude …` trailer and
  the `🤖 Generated with [Claude Code]` badge;
- personal tool state from the tracked files and from history: `.claude/settings.local.json`,
  `.superpowers/`, `.remember/`, and similar;
- hidden characters from **every tracked text file** (code in any language, configs, Markdown,
  licence files too): zero-width spaces, bidi controls ("Trojan Source"), smuggled tag
  characters, soft hyphens, stray variation selectors, control characters, odd spaces. Emoji
  and real writing systems (Lithuanian, Cyrillic, CJK, Arabic, Hebrew, combining marks) are
  left alone. Plus boilerplate lines such as the badge in Markdown and `.txt` files.

Optionally (off by default), `scrub media` also works on the **pixels** of images: a plain
re-encode, or the bundled watermark tools (see [Pixels](#pixels-media-pixel)).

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

For the pixel lane (`[media] pixel`), install the extra from the checkout:
`uv tool install --force ".[wmr]"` (adds remove-ai-watermarks, OpenCV, Pillow: about 490 MB).
Nothing else is installed on the PC; the one binary scrub may need is downloaded into its own
cache on first use (see [Pixels](#pixels-media-pixel)).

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
| `scrub docs [PATHS] [--apply] [--staged]` | Hidden characters in every tracked text file, plus the `[docs]` boilerplate patterns in the `include` files. `--all-text` is accepted as an alias (chars always cover every text file). | Tracked text files (not staged) |
| `scrub text -` | The same rules as a filter: stdin to stdout, report on stderr. For PR bodies and messages. | No (writes stdout) |
| `scrub hook install` / `uninstall` | commit-msg, pre-commit (text and media) and pre-push hooks in **this clone's** `.git/hooks` only. | `.git/hooks` |
| `scrub media [PATHS] [--apply] [--mode privacy\|full] [--json] [--verify]` | Strips photo, video and audio metadata. Pixels and streams are never re-encoded, unless `[media] pixel` asks for it. See [Media](#media-scrub-media) and [Pixels](#pixels-media-pixel). | The media files (backup first) |
| `scrub cache list` / `fetch [--apply]` / `clear [--apply]` | scrub's download cache, `~/.scrub/cache`: what is there and whether it matches its pins; download gwr; delete everything. | The cache only |

All commands take `--config PATH` (default: `scrub.toml` at the repo root; built-in defaults if
there is none).

### `scrub check`
- No range: checks the messages of every commit reachable from `HEAD`, the tracked files, and
  the text of every tracked text file as it is on disk.
- With a range (`scrub check origin/main..HEAD`): checks those commits' messages and the files
  they add or modify (their text as it is in the newest commit of the range). Deleting a
  personal file is the fix, so it is not a finding. Bidi and tag characters are also searched
  in every blob the range adds, so one added and removed again inside a push is still found.
- `--json` prints the same data for CI: `findings`, `protected`, `errors`, `exit_code`, plus
  `chars` (one entry per character: path, line, column, code point, name, class, action,
  escaped context) and `docs` (boilerplate lines). Media findings are in `findings` with
  `"kind": "media"` (see [Media](#media-scrub-media)).

### `scrub docs` and the hidden-character engine
`scrub docs` runs two rules over the tracked files (or the `PATHS` you give):
1. **chars**, on every text file. What it finds and what `safe` mode does:

   | Class | Code points | `safe` mode |
   | --- | --- | --- |
   | bidi (BLOCKING) | U+202A–202E, U+2066–2069, LRM, RLM, ALM | removed; the hooks refuse it |
   | tag (BLOCKING) | U+E0000–E007F, except the 3 RGI subdivision flags | removed; the hooks refuse it |
   | zero-width | U+200B, word joiner; ZWJ/ZWNJ unless emoji or script glue | removed |
   | bom | U+FEFF inside a file | removed |
   | bom-at-start | U+FEFF at the start | `bom_at_start` (PowerShell files keep theirs) |
   | soft-hyphen, invisible | U+00AD; U+2061–2064, U+180E, U+206A–206F, U+FFF9–FFFB | removed |
   | variation-selector | a selector with no base that uses it, or a second one in a row | removed |
   | control | C0 except tab/LF/CR, DEL, C1 | removed |
   | nbsp | U+00A0 | `nbsp` setting (default: noted only) |
   | space | narrow no-break, figure, thin, en/em, hair, ... | `spaces` setting (default: one normal space) |
   | line-separator, blank-letter, format | U+2028/2029; Hangul/Khmer blank letters; other format chars | reported, never changed |

   **Emoji-safe**: a ZWJ inside an emoji sequence, VS16 after an emoji, skin tones, keycaps
   and the England/Scotland/Wales tag flags are kept (tested with 👨‍👩‍👧 ❤️ 👍🏽 1️⃣ 🏴󠁧󠁢󠁳󠁣󠁴󠁿 🏳️‍🌈).
   **Code-aware**: in source files (by extension), NBSP and odd spaces outside string literals
   are normalised in `safe` mode (they are a syntax hazard); inside a literal they are only
   *noted*, because they may be data. Every other class is treated the same in or out of a
   literal.
   **Noted** is information, not a finding: `check` and the hooks do not fail on it. That is
   how a Lithuanian or French `10 €` with a no-break space stays as written.
2. **boilerplate**, on the `[docs] include` files: a line matching a pattern is deleted.

Each finding is printed as `path:line:column U+XXXX NAME [class] action  near: <context>`, and
the context is **escaped** (`\u200b`), so the hidden character itself never reaches your
terminal.

Skipped and listed: symlinks and submodules (never read or written through); `[chars] skip`
rules; files with the `linguist-generated` / `linguist-vendored` attribute; binaries (git's
`binary`, `-text` or `-diff` attribute, or a NUL byte in the first 8000 bytes); files that are
not UTF-8; files over 20 MB. A skipped file is still searched for bidi and tag characters
(except a NUL-byte binary) and a hit is a finding, but scrub never edits a skipped file.

`--apply` writes the files (atomically, keeping CRLF and permission bits). It refuses if a file
it would change has staged or unstaged changes, so `git diff` shows exactly scrub's edit and
`git restore` undoes it. `--staged` works on the staged blobs instead and re-stages them.

### `scrub text -`
`gh pr view 12 --json body -q .body | scrub text - | gh pr edit 12 --body-file -`
Applies chars (as prose), the `[docs]` patterns, then the message rules (the trailer block
only). The cleaned text goes to stdout and the report to stderr; exit 0, or 2 for input that is
not UTF-8.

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
- **commit-msg** reads `hook` from `scrub.toml` at every commit. It applies the message rules
  and the chars engine (in `[chars] mode`) to the message:
  - `off`: does nothing;
  - `warn`: prints what it would remove;
  - `strip` (default): removes it;
  - `block`: refuses the commit.
- **pre-commit** is one hook with two halves, each with its own mode. Both are checked
  first; if **either** refuses, the commit is refused, both are reported, and **neither half
  changes anything**. Only then does the media half strip, then the text half.
- pre-commit, **text half**: every staged text file (not only Markdown) with the same pipeline as
  `scrub docs`. A bidi control or a stray tag character **always** refuses the commit: a human
  must look at it. For the rest it follows `[docs] hook`:
  - `warn`: prints the findings and commits as staged;
  - `strip` (default): cleans the staged blobs, re-stages them, prints what changed. The
    working-tree file is updated too when it matches the staged copy; otherwise it is left
    as it is and the hook says so;
  - `block`: refuses the commit on any finding.
- pre-commit, **media half**: staged media in privacy mode, by `[media] hook`
  (`off | warn | strip | block`); see [Media](#media-scrub-media).
- **pre-push** runs `scrub check` on the commits being pushed (messages, paths, and the text of
  the files they add or modify) and refuses the push on findings.
- They are small Python launchers that re-run scrub with the Python that installed them
  (isolated mode `-I`). They need `python` (Windows) or `python3` (Linux) on PATH to start.
  scrub never overwrites or removes a hook it did not install. A foreign commit-msg or
  pre-push hook stops the install (nothing is changed); a foreign pre-commit hook (for example
  the pre-commit framework's) is left alone and reported, and the other two are installed.
  Chain `scrub hook run pre-commit` from it by hand; pre-push still checks every pushed commit.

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

[docs]
include  = ["**/*.md", ".github/**/*.md", "**/*.txt"]   # boilerplate patterns apply here
patterns = ["*Generated with [Claude Code]*", "*Generated with Claude Code*"]  # globs or "re:..."
hook     = "strip"           # pre-commit: warn | strip | block (bidi/tag always block)

[chars]                      # runs on EVERY tracked text file
mode         = "safe"        # off | report | safe   (bidi/tag are reported even when off)
nbsp         = "report"      # report | normalise | keep   (report = noted, not a finding)
spaces       = "normalise"   # report | normalise | keep   (narrow/figure/thin/... spaces)
bom_at_start = "remove"      # remove | report | keep
skip = ["vendor/", "third_party/", "node_modules/", "*.min.*", "*.lock", "uv.lock",
        "package-lock.json"]
```

- **Message patterns** are globs where only `*` and `?` are wildcards; `[` is literal, so the
  badge pattern means what it says. They match a whole line, and the token before `:` is
  case-insensitive, as in git.
- **Path patterns** (`remove_paths`, `keep_paths`, `[docs] include`, `[chars] skip`) follow
  `.gitignore` rules (a test checks them against `git check-ignore`).
- **`[docs] patterns`**: a whole-line glob (as above), or `re:<Python regex>`, searched in the
  line. A regex that matches an empty line is refused.
- **`[media]`** is described under [Media](#media-scrub-media); `scrub init` writes it too.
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
  scope). The **pre-commit** hook (its media half) checks staged media in privacy mode; `[media] hook`:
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

## Pixels (`[media] pixel`)

Off by default: `pixel = "off"` never touches a pixel. Two other values, read only by
`scrub media` (never by `scrub check` or the hooks):

- **`reencode`**: Pillow decodes the image and saves it again in the same format: JPEG and
  WebP at `[reencode] quality`, PNG losslessly; optionally resized (`max_side`) and with
  Gaussian noise (`noise`). The ICC profile and the orientation are carried over. A file
  with a C2PA manifest is skipped while `[media] provenance = "keep"` (re-encoding drops it).
- **`wmr`**: the three bundled watermark tools, by `[wmr] backends`, run in this order:

  | Backend | Tool | What it does | Needs |
  | --- | --- | --- | --- |
  | `visible` | remove-ai-watermarks 0.90 (`visible_engine = "raiw"`), its `remove_visible_detailed`, fill pinned to `cv2` | finds known visible AI marks (Gemini sparkle, vendor labels, ...) and inpaints them; reports its own post-fill check | the extra `scrub[wmr]` |
  | `visible` | gwr 1.17.1 `remove` (`visible_engine = "gwr"`) | reverse-blends the Gemini/Veo visible mark | the gwr binary, downloaded on first `--apply` |
  | `invisible` | gwr 1.17.1 `synthid` | lossy SDXL img2img regeneration against SynthID; nothing local can check the result | the gwr binary **and** about 7.3 GB of models, fetched only with `allow_model_download = true` (else every call gets `--regen-no-download` and the file fails, untouched) |
  | `metadata` | watermarks-remover, **vendored** (stdlib, called as code) | drops C2PA and AI-generation metadata (then scrub's own strip runs as always) | nothing |

  `[wmr] reason` is **required** and printed in every report. The `metadata` backend removes
  AI provenance whatever `[media] provenance` says: that is what the reason is for.

```toml
[media]
pixel = "wmr"          # off | reencode | wmr

[reencode]
quality = 90           # 1..100, JPEG and WebP
max_side = 0           # 0 keeps the size
noise = 0              # Gaussian sigma 0..25

[wmr]
backends = ["metadata", "visible"]   # any of metadata | visible | invisible
visible_engine = "raiw"              # raiw | gwr
allow_model_download = false
reason = "my own renders, published labelled as AI"
```

**Same safety as the rest of `scrub media`:** dry run by default (a dry run runs the steps in a
temp folder outside the repo, downloads nothing and does not run the SynthID regeneration);
`--apply` writes a backup to `.scrub/backup/<UTC>/` first, then an atomic replace, then
re-reads the file. Checks: same format, same pixel size (unless `max_side`), scrub's own
strip-and-verify on the result, and with the `metadata` backend a **re-scan** by
watermarks-remover that must find no C2PA or AI metadata. Any failure leaves the original in
place (exit 2). JPEG, PNG and WebP only, one frame; GIF and animated files skip the lane and
are still stripped. Videos get the metadata strip only.

**Honest reports.** Each step says which tool ran and quotes what it said
(`visible-mark removal by remove-ai-watermarks 0.90.0 (cv2 fill): Google Gemini visible
watermark (sparkle); its post-fill check: cleaned`). scrub never prints "watermark removed".
`--verify` runs the local detectors on the image before and after (remove-ai-watermarks
`identify`, gwr `detect` when it is in the cache) and quotes their answers; `--json` has
them in full. No detector here can see SynthID.

**gwr, the one downloaded binary.** froggeric/gemini-watermark-and-synthid-remover v1.17.1,
the release asset for this platform: `wmr-windows-x86_64.zip` (68,994,770 bytes) or
`wmr-linux-x86_64.tar.gz` (115,303,857 bytes). Other platforms: not pinned, so gwr is
unavailable there. It goes to `~/.scrub/cache/gwr/1.17.1/<platform>/` only when the config
uses it and you pass `--apply` (or `scrub cache fetch --apply`). The archive's size and SHA256
and the SHA256 of every file in it are pinned in `src/scrub/pixel/gwr.py`; the files are
hashed again before every run. It runs with its home and cache folders pointed into
`~/.scrub/cache/gwr/home` and with its update check off, so it makes no network call and
leaves nothing elsewhere. On Linux it needs `libgomp1` (present on Ubuntu 24.04).

## Safety model

Protected **in code**. No flag turns these off, and each has a test:
- **Licence files.** LICENSE, LICENCE, COPYING, NOTICE, AUTHORS and CREDITS (any suffix, any
  depth) are never deleted, untracked or removed from history. A `remove_paths` rule that
  matches one is an **error** that stops the command before any change. Their text **is**
  cleaned of hidden characters like any other text file: removing an invisible character never
  changes what a licence says, and AI-written licence files can carry them too.
- **Protected lines.** A `[docs] patterns` rule never deletes a line holding `Copyright`,
  `SPDX`, `Licensed under`, `©` or `Signed-off-by`. If it would, that file's boilerplate edit is
  skipped and reported (the chars cleaning still happens).
- **Trojan Source.** Bidi controls and stray tag characters are always reported, even with
  `[chars] mode = "off"`, even in skipped files, and the pre-commit hook always refuses them.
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
| `scrub docs --apply` | `git restore -- <files>` (the report prints the exact command; `git diff` is the review). |
| pre-commit `strip` | Before the commit finishes there is nothing to undo; after it: `git revert HEAD` or amend. |
| `scrub hook install` | `scrub hook uninstall` |
| `scrub media --apply` | Copy the originals back from `.scrub/backup/<UTC>/`; the report prints the path and a one-line copy command. The same for the pixel lane. |
| `scrub cache fetch --apply` | `scrub cache clear --apply` |
| `scrub cache clear --apply` | Nothing restores it; `scrub cache fetch --apply` downloads gwr again. |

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
- **String literals are found by a simple quote-aware scan** (line and block comments,
  backslash escapes, triple quotes, backticks). It does not know raw-string prefixes, heredocs,
  regex literals or Rust lifetimes, and a `'` or `"` literal ends at the end of its line. A
  mistake only changes whether an odd space is normalised or noted.
- **Code comments are outside literals**, so an NBSP in a code comment is normalised in safe
  mode.
- **Emoji ranges are hand-written** (Python has no emoji property): broader than Unicode's
  list, so the error is always on the keeping side. Private-use and unassigned code points
  (icon fonts; emoji newer than Python's tables) are never reported.
- **A file with a NUL byte in its first 8000 bytes is treated as binary and never searched**,
  not even for bidi characters.
- **Commit messages already in history** are not searched for hidden characters (only new
  messages, by the commit-msg hook, and `scrub text -`).
- **Only tracked files** are edited by `scrub docs`; pipe anything else through `scrub text -`.
- **`core.hooksPath`.** If it is set, git ignores `.git/hooks`. `scrub hook install` warns you.

## Fix it at the source

The hooks are a safety net. To stop Claude Code writing the trailer at all, use its
`attribution` setting in the project's committed `.claude/settings.json` (see the Claude Code
settings docs). That is a team decision, so scrub never writes it.

## Licence

MIT. See [LICENSE](LICENSE). Third-party code and downloads: [THIRD_PARTY.md](THIRD_PARTY.md)
and [NOTICE](NOTICE).
