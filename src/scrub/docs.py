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
