"""Boilerplate patterns for docs (`[docs] patterns`) and the protected-line rule.

Rulebook:
  - A pattern is either a whole-line glob (only `*` and `?` are wildcards, `[` is literal:
    the same rule as msgfilter's remove_lines) or `re:<Python regex>`, which is searched in
    the line (re.search). A line is compared without its line ending.
  - Protected lines (no flag turns it off): a line holding Copyright, SPDX, Licensed under,
    the copyright sign, or Signed-off-by (case-insensitive) is never deleted by a pattern.
    If a pattern would delete one, the whole file's boilerplate edit is skipped and reported.
    (The chars engine still cleans hidden characters on those lines: removing an invisible
    character never changes what a licence says; owner's rule, 2026-12-11.)
"""

from __future__ import annotations

import re

from scrub import msgfilter

PROTECTED_LINE = re.compile("copyright|spdx|licensed under|\u00a9|signed-off-by", re.IGNORECASE)


def compile_pattern(pattern: str):
    """pattern -> predicate(line) -> bool. ValueError for a pattern that is unsafe or broken."""
    if pattern.startswith("re:"):
        body = pattern[3:]
        try:
            rx = re.compile(body)
        except re.error as e:
            raise ValueError(f"docs pattern {pattern!r} is not a valid regular expression: {e}") from None
        if rx.search("") is not None:
            raise ValueError(f"docs pattern {pattern!r} matches an empty line, so it would "
                             "match every line; refusing")
        return lambda line: rx.search(line) is not None
    try:
        rx = msgfilter.compile_line(pattern)
    except ValueError:
        raise ValueError(f"docs pattern {pattern!r} would match every line; refusing") from None
    return lambda line: rx.match(line) is not None



def protected_count(text: str) -> int:
    return sum(1 for line in text.split("\n") if PROTECTED_LINE.search(line))


class Boilerplate:
    """Deletes whole lines matching a pattern, then mends only the blank lines the deletion
    broke (msgfilter.drop_lines). Line numbers in the results are 1-based."""

    def __init__(self, patterns):
        self.rules = [(p, compile_pattern(p)) for p in patterns]

    def apply(self, text: str):
        """-> (text, removed [(pattern, line_no, line)], refused [(pattern, line_no, line)]).
        Any refusal (a protected line would go) leaves the WHOLE text unchanged."""
        if not self.rules or not text:
            return text, [], []
        ends_nl = text.endswith("\n")
        lines = (text[:-1] if ends_nl else text).split("\n")
        doomed, removed, refused = set(), [], []
        for i, raw in enumerate(lines):
            line = raw[:-1] if raw.endswith("\r") else raw
            for pattern, hit in self.rules:
                if hit(line):
                    if PROTECTED_LINE.search(line):
                        refused.append((pattern, i + 1, line))
                    else:
                        doomed.add(i)
                        removed.append((pattern, i + 1, line))
                    break
        if refused:
            return text, [], refused
        if not doomed:
            return text, [], []
        kept = msgfilter.drop_lines(lines, doomed)
        out = "\n".join(kept) + ("\n" if ends_nl and kept else "")
        if protected_count(out) != protected_count(text):  # belt and braces; cannot happen
            raise RuntimeError("boilerplate edit changed the protected-line count; refusing")
        return out, removed, []
