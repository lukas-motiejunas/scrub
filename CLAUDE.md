# scrub: project rules

scrub removes AI-attribution trailers/lines from commit messages, personal tool state
(`.claude/settings.local.json`, `.superpowers/`, ...) from git repos, and hidden characters from
every tracked text file. It rewrites history and edits files, so the rules below are the safety
model, not style.

## Hard rules (each has a test; never weaken one without the owner)
1. **Dry run is the default.** Every command that changes anything needs `--apply`.
2. **Protected in code, no flag turns it off:**
   - LICENSE, LICENCE, COPYING, NOTICE, AUTHORS, CREDITS files (any suffix, any depth) are never
     deleted, untracked or removed from history. A `remove_paths` rule that matches one is an
     **error** (exit 2), never a silent skip. Their TEXT is cleaned of hidden characters like any
     text file (owner's rule, 2026-12-11: removing an invisible character never changes what a
     licence says). Do not add licence exemptions to the chars engine.
   - A `[docs] patterns` rule never deletes a line holding Copyright, SPDX, `Licensed under`, the
     copyright sign or Signed-off-by; the file's boilerplate edit is skipped and reported instead.
   - Bidi controls and stray tag characters (Trojan Source) are always reported: with
     `[chars] mode = "off"`, in skipped files (skip rules, attributes, non-UTF-8, size), and in
     every blob a checked range adds. The pre-commit hook always refuses them. Only a NUL byte
     (a real binary) ends the search.
   - `Signed-off-by:` trailers are never removed. A `Signed-off-by` entry in `remove_trailers` is a
     config error.
   - A `Co-authored-by:` line is removed only if it matches a configured trailer pattern. A pattern
     whose value part is only wildcards (it would hit humans too) is a config error.
   - Trailer rules touch only the trailer block (the last paragraph, all trailer-shaped lines).
     Prose in the body is never touched by a trailer rule.
3. **One message rule, two callers.** `src/scrub/msgfilter.py` is the only code that edits a
   message. The history preview, `scrub check`, the commit-msg hook and git-filter-repo's
   `--message-callback` all call it. It must stay stdlib-only and Python 3.8-compatible, because
   filter-repo may run under an older Python than scrub.
4. **Backup before rewrite:** `git bundle create` outside the repo, then `git bundle verify`;
   abort if the verify fails. An in-repo backup branch is NOT a backup (filter-repo rewrites it).
5. **Never push, never add a remote.** Print the commands for a human instead.
6. **Every command ends with the three-part report:** what changed (counts per rule), what was
   protected or skipped and why, how to undo.
7. Exit codes: 0 ok/clean, 1 findings (check, hooks), 2 error.
8. **One text pipeline.** `src/scrub/chars.py` is the only character rule and
   `textfiles.clean_file` the only code that cleans a text file; `scrub docs`, `scrub check`, the
   pre-commit and pre-push hooks all call it, so a dry run, a check and a hook agree. scrub never
   edits a skipped file (symlink, submodule, binary, vendored, generated, not UTF-8).

## Working here
- `uv run pytest -q` must pass before every commit. Tests build throwaway repos under pytest's
  tmp dir with an isolated git config (see `tests/conftest.py`); never point a test at a real repo.
- Test first, watch it fail on an assertion (not an import error), then implement.
- No shell scripts: Windows first, Linux too. Hooks are small Python launchers.
- No Co-Authored-By / "Generated with" lines in this repo's commits: `scrub check` runs on itself.
- Hidden characters in tests: write them as `\u` escapes, never raw. `tests/test_self_honesty.py`
  fails on a raw one anywhere in the repo. Careful: some editors and AI file-writing tools decode
  a typed `\u200b` into the raw character on save; the suite catches it.
- Comments state contracts and the rulebook they hold in (e.g. "gitignore semantics"), not what
  the next line does.
