"""Which tracked paths a rule removes, keeps or must refuse.

Rulebook: gitignore(5) pattern semantics, because the same pattern text is appended to
.gitignore by `scrub git`, and a path we untrack must be one git then ignores.
tests/test_paths.py checks this matcher against `git check-ignore --no-index`.
Supported: `*`, `?`, `[...]`, leading/middle/trailing `**`, a trailing `/` (directories only),
a slash anywhere but the end anchors the pattern to the repo root. Not supported, refused:
`!negation` (keep_paths is the way to keep something).

Paths are repo-relative with `/` separators, as git prints them. Only files are passed in,
so a directory pattern matches a file when one of the file's parent directories matches.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Protected in code, no flag turns it off (CLAUDE.md rule 2). The name, case-insensitive, at
# any depth, alone or followed by a separator: LICENSE, LICENSE.md, LICENSE-MIT, COPYING.LESSER.
_PROTECTED_NAMES = ("LICENSE", "LICENCE", "COPYING", "NOTICE", "AUTHORS", "CREDITS")
_PROTECTED = re.compile(r"^(?:%s)(?:[.\-_].*)?$" % "|".join(_PROTECTED_NAMES), re.IGNORECASE)


def is_protected(path: str) -> bool:
    return bool(_PROTECTED.match(path.rsplit("/", 1)[-1]))


def _translate(glob: str) -> str:
    """gitignore glob (no trailing slash) -> regex body for a full match."""
    out: list[str] = []
    i, n = 0, len(glob)
    while i < n:
        if glob.startswith("**/", i) and (i == 0 or glob[i - 1] == "/"):
            out.append("(?:.*/)?")  # zero or more leading directories
            i += 3
        elif glob.startswith("/**", i) and i + 3 == n:
            out.append("/.*")  # everything inside
            i += 3
        elif glob[i] == "*":
            while i < n and glob[i] == "*":
                i += 1  # other runs of * are a plain *
            out.append("[^/]*")
        elif glob[i] == "?":
            out.append("[^/]")
            i += 1
        elif glob[i] == "[":
            j = glob.find("]", i + 2)
            if j == -1:
                out.append(re.escape("["))
                i += 1
            else:
                body = glob[i + 1:j]
                if body[:1] == "!":
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = j + 1
        elif glob[i] == "\\" and i + 1 < n:
            out.append(re.escape(glob[i + 1]))
            i += 2
        else:
            out.append(re.escape(glob[i]))
            i += 1
    return "".join(out)


@dataclass(frozen=True)
class Rule:
    pattern: str
    regex: re.Pattern
    anchored: bool
    dir_only: bool

    @classmethod
    def parse(cls, pattern: str) -> "Rule":
        if pattern.startswith("!"):
            raise ValueError(f"path pattern {pattern!r}: negation is not supported; use keep_paths")
        body = pattern.strip()
        if not body or body == "/":
            raise ValueError(f"path pattern {pattern!r} is empty")
        dir_only = body.endswith("/")
        body = body.rstrip("/")
        anchored = "/" in body
        body = body.lstrip("/")
        if body.replace("*", "") == "":
            raise ValueError(f"path pattern {pattern!r} would match every file; refusing")
        return cls(pattern, re.compile(_translate(body) + r"\Z", re.DOTALL), anchored, dir_only)

    def matches(self, path: str) -> bool:
        parts = path.split("/")
        # Every parent directory, then (unless directory-only) the file itself.
        last = len(parts) - 1 if self.dir_only else len(parts)
        for k in range(1, last + 1):
            candidate = "/".join(parts[:k]) if self.anchored else parts[k - 1]
            if self.regex.match(candidate):
                return True
        return False


def match(pattern: str, path: str) -> bool:
    return Rule.parse(pattern).matches(path)


@dataclass
class Plan:
    """removed/kept/protected: {pattern: [paths]}. A path lands in exactly one bucket, under
    the first pattern that claims it: protected beats keep_paths beats remove_paths."""

    removed: dict[str, list[str]] = field(default_factory=dict)
    kept: dict[str, list[str]] = field(default_factory=dict)
    protected: dict[str, list[str]] = field(default_factory=dict)

    @property
    def paths(self) -> list[str]:
        return sorted({p for ps in self.removed.values() for p in ps})


def plan(paths, remove_patterns, keep_patterns) -> Plan:
    remove = [Rule.parse(p) for p in remove_patterns]
    keep = [Rule.parse(p) for p in keep_patterns]
    out = Plan()
    for path in sorted(set(paths)):
        hit = next((r for r in remove if r.matches(path)), None)
        if hit is None:
            continue
        if is_protected(path):
            out.protected.setdefault(hit.pattern, []).append(path)
            continue
        keeper = next((k for k in keep if k.matches(path)), None)
        if keeper is not None:
            out.kept.setdefault(keeper.pattern, []).append(path)
        else:
            out.removed.setdefault(hit.pattern, []).append(path)
    return out
