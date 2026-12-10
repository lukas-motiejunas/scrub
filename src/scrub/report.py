"""The three-part footer every command ends with (CLAUDE.md rule 6):
what changed (counts per rule), what was protected or skipped and why, how to undo.
Plain ASCII framing so Windows consoles, CI logs and pipes all read it."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Commit messages and paths are written by whoever made the repo. Every rendered line is one
# field's worth of text, so ANY control character in it (newline included, tab excepted) is
# shown as \xNN, and bidi overrides / line separators as \uXXXX: displayed, never interpreted,
# and unable to fake an extra report line. Emoji joiners (U+200D) are not escaped.
_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f]")
_BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\u2028\u2029]")


def safe(text: str) -> str:
    text = _CONTROL.sub(lambda m: f"\\x{ord(m.group()):02x}", text)
    return _BIDI.sub(lambda m: f"\\u{ord(m.group()):04x}", text)


@dataclass
class Report:
    title: str
    dry_run: bool = False
    lines: list[str] = field(default_factory=list)  # free-form body, printed first
    changed: list[tuple[str, str]] = field(default_factory=list)  # (rule, count text)
    protected: list[tuple[str, str]] = field(default_factory=list)  # (what, why)
    undo: list[str] = field(default_factory=list)
    changed_heading: str | None = None  # e.g. "-- Findings --" for the read-only check

    def render(self) -> str:
        out = [self.title]
        if self.dry_run:
            out.append("DRY RUN: nothing was changed. Re-run with --apply to act.")
        out += self.lines
        width = max([len(r) for r, _ in self.changed + self.protected] + [20]) + 2
        out.append("")
        out.append(self.changed_heading
                   or ("-- Would change --" if self.dry_run else "-- Changed --"))
        out += [f"  - {rule:<{width}} {n}" for rule, n in self.changed] or ["  (nothing)"]
        out.append("-- Protected / skipped --")
        out += [f"  = {what:<{width}} {why}" for what, why in self.protected] or ["  (nothing)"]
        out.append("-- Undo --")
        out += [f"  {u}" for u in self.undo] or ["  (nothing to undo)"]
        return "\n".join(safe(line) for line in out)
