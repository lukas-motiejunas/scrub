"""The ONE rule that edits a commit or tag message.

Contract (CLAUDE.md rule 3): every caller uses this module, so what the preview shows is
what the rewrite does:
  - `scrub check` and the history preview (scrub's own Python, 3.12+);
  - the commit-msg hook;
  - git-filter-repo's --message-callback, which loads THIS FILE by path and may run it under
    an older Python (3.8 on the owner's PC).
So: stdlib only, no imports from the scrub package, Python 3.8 syntax and APIs
(tests/test_msgfilter.py parses it with feature_version=(3, 8)).

Rulebook: git's trailer convention (git-interpret-trailers(1)), simplified and stated here:
  - A message is lines split on "\n" (a trailing "\r" is kept but ignored when matching).
  - The trailer block is the LAST paragraph, only if it is not the first paragraph (the
    subject) and every line in it is `Token: value` or a continuation line starting with
    whitespace. git also accepts mixed paragraphs that are >=25% trailers when one is
    git-generated; we do not, so a prose paragraph is never treated as trailers.
  - Trailer patterns are matched only against trailer-block lines; the token is compared
    case-insensitively (as git does), the whole pattern is a glob where only `*` and `?`
    are wildcards. `[` is literal, so "[Claude Code]" means those characters.
  - Line patterns are matched against any line except the subject (line 1).

Protected, no flag turns it off:
  - `Signed-off-by:` lines are never removed, and a pattern naming that token is refused.
  - A `Co-authored-by:` line is removed only by a trailer pattern; a trailer pattern whose
    value part is only wildcards (it would hit human co-authors too) is refused.
"""

from __future__ import annotations

import re

_TRAILER_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9-]*):(\s|$)")
_PROTECTED_TOKENS = ("signed-off-by", "co-authored-by")


def _glob(pattern):
    """Whole-line glob: only `*` and `?` are special. Case-sensitive unless told otherwise."""
    out = []
    for ch in pattern:
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        else:
            out.append(re.escape(ch))
    return "".join(out)


def _is_only_wildcards(text):
    return text.replace("*", "").replace("?", "").strip() == ""


def _compile_trailer(pattern):
    m = re.match(r"^\s*([A-Za-z0-9][A-Za-z0-9-]*)\s*:(.*)$", pattern)
    if not m:
        raise ValueError(
            "trailer pattern %r must look like 'Token: value-glob', e.g. 'Co-Authored-By: Claude*'"
            % pattern
        )
    token, value = m.group(1), m.group(2)
    if token.lower() == "signed-off-by":
        raise ValueError(
            "trailer pattern %r names Signed-off-by: a DCO sign-off is protected and is never removed"
            % pattern
        )
    if _is_only_wildcards(value):
        raise ValueError(
            "trailer pattern %r matches every %s line, so it would remove human co-authors; "
            "name the AI identity, e.g. '%s: Claude*'" % (pattern, token, token)
        )
    # Token case-insensitive (git's rule), value as written.
    return re.compile(
        "^(?i:" + re.escape(token) + r"):\s*" + _glob(value.lstrip()) + r"\Z", re.DOTALL
    )


def _compile_line(pattern):
    if _is_only_wildcards(pattern):
        raise ValueError("line pattern %r would match every line; refusing" % pattern)
    return re.compile("^" + _glob(pattern) + r"\Z", re.DOTALL)


class Result:
    """message: cleaned bytes. removed: [(kind, pattern, line)]. kept: [(reason, line)]."""

    def __init__(self, message, removed, kept):
        self.message = message
        self.removed = removed
        self.kept = kept

    @property
    def changed(self):
        return bool(self.removed)


def _token(line):
    m = _TRAILER_LINE.match(line)
    return m.group(1).lower() if m else None


def _paragraph_bounds(lines):
    """(start, end) of the last non-blank paragraph, end exclusive; None if no text."""
    end = len(lines)
    while end > 0 and lines[end - 1].strip() == "":
        end -= 1
    if end == 0:
        return None
    start = end
    while start > 0 and lines[start - 1].strip() != "":
        start -= 1
    return start, end


def _trailer_block(lines):
    bounds = _paragraph_bounds(lines)
    if bounds is None or bounds[0] == 0:
        return None  # no text, or the last paragraph is the subject paragraph
    start, end = bounds
    if _TRAILER_LINE.match(lines[start]) is None:
        return None
    for line in lines[start + 1:end]:
        if _TRAILER_LINE.match(line) is None and not line[:1] in (" ", "\t"):
            return None
    return start, end


def _drop(lines, doomed):
    """Remove the line indexes in `doomed`, then mend only the blank lines the removal broke:
    a blank left next to another blank, and blanks left at the end. Blank lines the author
    wrote elsewhere are untouched."""
    out = []
    gap = False  # True while we are right after a removed line
    for i, line in enumerate(lines):
        if i in doomed:
            gap = True
            continue
        blank = line.strip() == ""
        if blank and gap and (not out or out[-1].strip() == ""):
            continue
        if not blank:
            gap = False
        out.append(line)
    if gap:
        while out and out[-1].strip() == "":
            out.pop()
    return out


class Cleaner:
    def __init__(self, trailer_patterns, line_patterns):
        self.trailers = [(p, _compile_trailer(p)) for p in trailer_patterns]
        self.lines = [(p, _compile_line(p)) for p in line_patterns]

    def clean(self, message):
        text = message.decode("utf-8", "surrogateescape")
        ends_nl = text.endswith("\n")
        lines = (text[:-1] if ends_nl else text).split("\n")
        bare = lambda s: s[:-1] if s.endswith("\r") else s  # noqa: E731
        removed, kept = [], []

        # Pass 1: line rules, anywhere but the subject; never a protected trailer line.
        doomed = set()
        for i, line in enumerate(lines):
            if i == 0 or _token(bare(line)) in _PROTECTED_TOKENS:
                continue
            for pattern, rx in self.lines:
                if rx.match(bare(line)):
                    doomed.add(i)
                    removed.append(("line", pattern, bare(line)))
                    break
        if doomed:
            lines = _drop(lines, doomed)

        # Pass 2: trailer rules, trailer block only.
        doomed = set()
        block = _trailer_block([bare(x) for x in lines])
        if block is not None:
            start, end = block
            i = start
            while i < end:
                line = bare(lines[i])
                j = i + 1
                while j < end and bare(lines[j])[:1] in (" ", "\t"):
                    j += 1  # continuation lines belong to trailer i
                full = " ".join([line] + [bare(x).strip() for x in lines[i + 1:j]])
                tok = _token(line)
                hit = None
                if tok != "signed-off-by":
                    for pattern, rx in self.trailers:
                        if rx.match(full) or rx.match(line):
                            hit = pattern
                            break
                if hit is not None:
                    doomed.update(range(i, j))
                    removed.append(("trailer", hit, full))
                elif tok == "signed-off-by":
                    kept.append(("Signed-off-by (DCO sign-off)", line))
                elif tok == "co-authored-by":
                    kept.append(("human co-author", line))
                i = j
        if doomed:
            lines = _drop(lines, doomed)

        if not removed:
            return Result(message, removed, kept)
        out = "\n".join(lines)
        if ends_nl and lines:
            out += "\n"
        return Result(out.encode("utf-8", "surrogateescape"), removed, kept)


def make_cleaner(trailer_patterns, line_patterns):
    """bytes -> bytes; the exact callable git-filter-repo's --message-callback returns through."""
    cleaner = Cleaner(trailer_patterns, line_patterns)

    def callback(message):
        return cleaner.clean(message).message

    return callback


def compile_line(pattern):
    """Public: the whole-line glob rule, shared with scrub's docs patterns."""
    return _compile_line(pattern)


def drop_lines(lines, doomed):
    """Public: remove line indexes and mend the blank lines the removal broke (see _drop)."""
    return _drop(lines, doomed)
