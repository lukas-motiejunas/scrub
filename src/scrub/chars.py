"""The hidden-character engine: find, and in `safe` mode remove or normalise, invisible and
confusable characters in text, without breaking emoji or real writing systems.

Rulebook: the emoji-safe hidden-character rules of the business project (proposal section 1.1):
keep ZWJ / U+FE0F inside emoji, never transliterate, NFC is never applied here (we only delete
or replace single code points, so no other character changes). Stated per class:

  class             code points                                   safe mode
  bidi              U+061C, U+200E/F, U+202A-202E, U+2066-2069     removed; BLOCKING (Trojan Source)
  tag               U+E0000-E007F outside a flag tag sequence      removed; BLOCKING
  zero-width        U+200B, U+2060; U+200C/U+200D unless needed    removed
  bom               U+FEFF anywhere but offset 0                   removed
  bom-at-start      U+FEFF at offset 0                             policy.bom_at_start
  soft-hyphen       U+00AD                                         removed
  invisible         U+2061-2064, U+180E, U+206A-206F, U+FFF9-FFFB  removed
  variation-selector VS1-256, Mongolian FVS, when detached          removed
  control           C0 except \\t \\n \\r, DEL, C1                 removed
  nbsp              U+00A0                                         policy.nbsp
  space             U+1680, U+2000-200A, U+202F, U+205F            policy.spaces -> one U+0020
  line-separator    U+2028, U+2029                                 reported only (meaning varies)
  blank-letter      U+115F, U+1160, U+17B4, U+17B5, U+3164, U+FFA0 reported only: letters that
                    render as nothing; removing one can rename an identifier
  format            any other Cf (Arabic number signs, Egyptian and musical format
                    controls, ...)                                 reported only
Private use (icon fonts) and unassigned code points (newer Unicode than Python's tables, e.g.
new emoji) are never reported: removing them would delete real characters.

"Needed" joiners (ASSUMED, a deliberate over-approximation that keeps too much rather than
break text): a ZWJ is emoji glue when the character before it is an emoji (or U+FE0F) and the
one after it is an emoji; a ZWNJ or ZWJ is script glue when the characters on both sides are
in a script that uses joiners (Arabic family, Syriac, Thaana, NKo, Indic, Tibetan, Myanmar,
Khmer, Mongolian). A variation selector is attached when the character before it is a base
that its range is defined for (emoji for VS15/16, CJK ideographs for VS17-256, ...). One
selector per base: a second one in a row is detached (the "emoji smuggling" payload).
A tag sequence is kept only when it is one of the three RGI subdivision flags (England,
Scotland, Wales: U+1F3F4, the tags for gbeng/gbsct/gbwls, U+E007F). Any other tag run is the
blocking `tag` class, so nothing can be smuggled inside a flag (security review, 2026-12-11).

Emoji ranges are hand-written, broader than Extended_Pictographic (Python's unicodedata has
no emoji properties), so the error is always on the keeping side.

Actions: see Finding.action. Only `removed`, `normalised` and `reported` are findings (exit
codes, hooks); `noted` is shown for information and `kept` is listed as protected.
mode: off -> only bidi and tag are reported (a security class; "off" cannot hide it),
      report -> everything found, nothing changed, safe -> the table above.
Code files (by extension) get a quote-aware literal scan: NBSP and odd spaces inside a string
literal are reported, never rewritten (they may be data). Everything else is the same.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

MODES = ("off", "report", "safe")
NBSP_MODES = ("report", "normalise", "keep")
SPACE_MODES = ("report", "normalise", "keep")
BOM_MODES = ("remove", "report", "keep")
BLOCKING = frozenset({"bidi", "tag"})

_BIDI = frozenset([0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)])
_ZERO_WIDTH = frozenset([0x200B, 0x2060])
_INVISIBLE = frozenset([0x180E, *range(0x2061, 0x2065), *range(0x206A, 0x2070),
                        *range(0xFFF9, 0xFFFC)])
_SPACES = frozenset([0x1680, *range(0x2000, 0x200B), 0x202F, 0x205F])
_LINE_SEP = frozenset([0x2028, 0x2029])
_BLANK_LETTERS = frozenset([0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0])
_RGI_FLAG_TAGS = frozenset(["gbeng", "gbsct", "gbwls"])
ZWNJ, ZWJ, VS15, VS16, BOM = 0x200C, 0x200D, 0xFE0E, 0xFE0F, 0xFEFF
BLACK_FLAG, CANCEL_TAG = 0x1F3F4, 0xE007F

_EMOJI = ((0x00A9, 0x00A9), (0x00AE, 0x00AE), (0x203C, 0x203C), (0x2049, 0x2049),
          (0x2122, 0x2122), (0x2139, 0x2139), (0x2194, 0x21AA), (0x231A, 0x23FF),
          (0x24C2, 0x24C2), (0x25AA, 0x25FE), (0x2600, 0x27BF), (0x2934, 0x2935),
          (0x2B05, 0x2B55), (0x3030, 0x3030), (0x303D, 0x303D), (0x3297, 0x3297),
          (0x3299, 0x3299), (0x1F000, 0x1FAFF))
_KEYCAP_BASES = frozenset(map(ord, "#*0123456789"))
_JOINING = ((0x0600, 0x08FF), (0x0900, 0x0DFF), (0x0F00, 0x0FFF), (0x1000, 0x109F),
            (0x1780, 0x18AF), (0xA840, 0xA87F), (0xAA60, 0xAA7F), (0xFB50, 0xFDFF),
            (0xFE70, 0xFEFC), (0x10AC0, 0x10AFF))
_CJK = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF), (0x20000, 0x3FFFF))
# Bases with standardized variation sequences for VS1-14 (StandardizedVariants.txt, broadly):
# slashed zero, quotes, arrows and math, CJK punctuation and ideographs, Myanmar, Phags-pa,
# Manichaean, Egyptian hieroglyphs, fullwidth forms.
_SVS_BASES = ((0x0030, 0x0030), (0x2018, 0x201D), (0x2190, 0x23FF), (0x2900, 0x2AFF),
              (0x3000, 0x303F), (0x1000, 0x109F), (0xA840, 0xA87F), (0xAA60, 0xAA7F),
              (0xFF00, 0xFFEF), (0x10AC0, 0x10AFF), (0x13000, 0x1345F)) + _CJK
_MONGOLIAN = ((0x1800, 0x18AF),)

_C0 = ("NUL SOH STX ETX EOT ENQ ACK BEL BS HT LF VT FF CR SO SI DLE DC1 DC2 DC3 DC4 NAK SYN "
       "ETB CAN EM SUB ESC FS GS RS US").split()


def _in(cp: int, ranges) -> bool:
    return any(lo <= cp <= hi for lo, hi in ranges)


def is_emoji(cp: int) -> bool:
    return _in(cp, _EMOJI)


def _vs_ranges(cp: int):
    """The bases a variation selector is defined for, or None if cp is not a selector."""
    if cp in (VS15, VS16):
        return "emoji"
    if 0xFE00 <= cp <= 0xFE0D:
        return _SVS_BASES
    if 0xE0100 <= cp <= 0xE01EF:
        return _CJK
    if 0x180B <= cp <= 0x180D or cp == 0x180F:
        return _MONGOLIAN
    return None


def _vs_attached(vs: int, prev: int | None) -> bool:
    if prev is None:
        return False
    bases = _vs_ranges(vs)
    if bases == "emoji":
        return is_emoji(prev) or prev in _KEYCAP_BASES
    return _in(prev, bases)


def name_of(cp: int) -> str:
    n = unicodedata.name(chr(cp), "")
    if n:
        return n
    if cp < 0x20:
        return f"<control> {_C0[cp]}"
    if cp == 0x7F:
        return "<control> DEL"
    if 0x80 <= cp <= 0x9F:
        return "<control> NEL" if cp == 0x85 else "<control> C1"
    return "<unassigned>"


def _hidden(ch: str) -> bool:
    cp = ord(ch)
    cat = unicodedata.category(ch)
    return (cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") or (cat == "Zs" and ch != " ")
            or _vs_ranges(cp) is not None or cp in _BLANK_LETTERS)


def escape(text: str) -> str:
    """Text safe to print: every hidden or control character as \\uXXXX (\\n, \\r, \\t named).
    Visible letters in any script stay as they are."""
    out = []
    for ch in text:
        if ch in "\n\r\t":
            out.append({"\n": "\\n", "\r": "\\r", "\t": "\\t"}[ch])
        elif ch == "\\":
            out.append("\\\\")
        elif _hidden(ch):
            cp = ord(ch)
            out.append(f"\\u{cp:04x}" if cp <= 0xFFFF else f"\\U{cp:08x}")
        else:
            out.append(ch)
    return "".join(out)


@dataclass(frozen=True)
class Policy:
    mode: str = "safe"          # off | report | safe
    nbsp: str = "report"        # report | normalise | keep
    spaces: str = "normalise"   # report | normalise | keep  (narrow/figure/thin/... spaces)
    bom_at_start: str = "remove"  # remove | report | keep


_WOULD = {"removed": "would remove", "normalised": "would normalise"}


@dataclass(frozen=True)
class Finding:
    line: int
    col: int  # 1-based, in code points
    cp: int
    cls: str
    # removed | normalised: changed in safe mode. reported: a finding left as it is (report
    # mode, or a class a human must judge). noted: information only, not a finding (NBSP or
    # an odd space by the `report` setting, or inside a string literal). kept: protected.
    action: str
    in_literal: bool = False
    context: str = ""  # escaped, never raw
    why: str = ""  # for action "kept"

    @property
    def name(self) -> str:
        return name_of(self.cp)

    @property
    def codepoint(self) -> str:
        return f"U+{self.cp:04X}"

    @property
    def blocking(self) -> bool:
        return self.cls in BLOCKING

    @property
    def counts(self) -> bool:
        """A finding for exit codes, hooks and the Findings section."""
        return self.action not in ("kept", "noted")

    def render(self, path: str = "", would: bool = False) -> str:
        """would=True where nothing has been changed yet (dry run, check, a refusing hook)."""
        where = f"{escape(path)}:" if path else ""
        tag = " BLOCKING" if self.blocking else ""
        lit = " (in a string literal)" if self.in_literal else ""
        action = self.action
        if would and action in _WOULD:
            action = _WOULD[action]
        return (f"{where}{self.line}:{self.col} {self.codepoint} {self.name} "
                f"[{self.cls}{tag}] {action}{lit}  near: {self.context}")

    def as_dict(self, path: str = "") -> dict:
        return {"path": path, "line": self.line, "col": self.col, "codepoint": self.codepoint,
                "name": self.name, "class": self.cls, "action": self.action,
                "blocking": self.blocking, "in_literal": self.in_literal,
                "context": self.context, **({"why": self.why} if self.why else {})}


@dataclass
class Result:
    text: str
    findings: list[Finding] = field(default_factory=list)

    @property
    def changed(self) -> bool:
        return any(f.action in ("removed", "normalised") for f in self.findings)


# ---- languages: which files are code, and how to find their string literals ----

@dataclass(frozen=True)
class Lang:
    line_comments: tuple[str, ...] = ()
    block_comment: tuple[str, str] | None = None
    quotes: str = "\"'"
    triple: bool = False       # """ and ''' span lines
    multiline: str = ""        # quote chars whose literals span lines (`)


_HASH = Lang(("#",))
_C = Lang(("//",), ("/*", "*/"))
_LANGS: dict[str, Lang] = {}
for _exts, _lang in [
    ("py pyi pyw", Lang(("#",), triple=True)),
    ("toml", Lang(("#",), triple=True)),
    ("sh bash zsh fish rb pl pm r yaml yml cfg conf ini mk cmake tf nix ps1 psm1 psd1 "
     "properties dockerfile", _HASH),
    ("c h cpp cc cxx hpp hh hxx cs java go rs php proto zig sol json jsonc json5 scss less m mm",
     _C),
    ("js mjs cjs jsx ts tsx mts cts vue svelte", Lang(("//",), ("/*", "*/"), multiline="`")),
    ("kt kts swift scala groovy gradle dart", Lang(("//",), ("/*", "*/"), triple=True)),
    ("css", Lang((), ("/*", "*/"))),
    ("sql lua hs elm", Lang(("--",), ("/*", "*/"))),
    ("bat cmd", Lang((), None, quotes='"')),
]:
    for _e in _exts.split():
        _LANGS[_e] = _lang
_LANGS["go"] = Lang(("//",), ("/*", "*/"), multiline="`")
_BOM_NEEDED = frozenset({"ps1", "psm1", "psd1"})  # Windows PowerShell 5.1 reads BOM-less as ANSI


def _ext(path: str | None) -> str:
    if not path:
        return ""
    name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if name in ("dockerfile", "makefile"):
        return "dockerfile" if name == "dockerfile" else "mk"
    return name.rsplit(".", 1)[-1] if "." in name.lstrip(".") else ""


def language_for(path: str | None) -> Lang | None:
    """None means prose (Markdown, txt, HTML, unknown): NBSP follows the nbsp setting."""
    return _LANGS.get(_ext(path))


def literal_mask(text: str, lang: Lang) -> bytearray:
    """1 at every index inside a string literal (quotes included). A simple quote-aware scan,
    ASSUMED good enough: it knows line and block comments, backslash escapes, triple quotes and
    backtick literals; it does not know raw-string prefixes, heredocs, regex literals or
    Rust lifetimes ('a opens a literal that ends at the line end). A single- or double-quoted
    literal ends at the end of its line."""
    mask = bytearray(len(text))
    i, n = 0, len(text)
    while i < n:
        if lang.block_comment and text.startswith(lang.block_comment[0], i):
            j = text.find(lang.block_comment[1], i + len(lang.block_comment[0]))
            i = n if j < 0 else j + len(lang.block_comment[1])
            continue
        if any(text.startswith(lc, i) for lc in lang.line_comments):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        c = text[i]
        if c not in lang.quotes and c not in lang.multiline:
            i += 1
            continue
        start = i
        if lang.triple and text.startswith(c * 3, i):
            close, multiline, i = c * 3, True, i + 3
        else:
            close, multiline, i = c, c in lang.multiline, i + 1
        while i < n:
            if text[i] == "\\":
                i += 2
                continue
            if text.startswith(close, i):
                i += len(close)
                break
            if text[i] == "\n" and not multiline:
                break
            i += 1
        end = min(i, n)
        mask[start:end] = b"\x01" * (end - start)
    return mask


# ---- the scan ----

def _context(text: str, i: int) -> str:
    return escape(text[max(0, i - 15):i + 16])


def _tag_sequence_end(text: str, i: int) -> int | None:
    """If text[i] (U+1F3F4) starts one of the RGI subdivision flags, the index after its
    cancel tag; else None, and every tag character after it is a finding."""
    j = i + 1
    while j < len(text) and 0xE0020 <= ord(text[j]) <= 0xE007E and j - i <= 8:
        j += 1
    if j < len(text) and ord(text[j]) == CANCEL_TAG:
        spec = "".join(chr(ord(c) - 0xE0000) for c in text[i + 1:j])
        if spec in _RGI_FLAG_TAGS:
            return j + 1
    return None


def classify(text: str, i: int) -> str | None:
    """The class of text[i], or None for an ordinary character (or a needed joiner, an
    attached selector). Context-free classes first, then the context rules."""
    cp = ord(text[i])
    prev = ord(text[i - 1]) if i > 0 else None
    nxt = ord(text[i + 1]) if i + 1 < len(text) else None
    if cp in _BIDI:
        return "bidi"
    if 0xE0000 <= cp <= 0xE007F:
        return "tag"  # tag sequences are consumed whole by scan() before we get here
    if cp in _ZERO_WIDTH:
        return "zero-width"
    if cp in (ZWNJ, ZWJ):
        if prev is not None and nxt is not None and _in(prev, _JOINING) and _in(nxt, _JOINING):
            return None
        if (cp == ZWJ and prev is not None and nxt is not None
                and (is_emoji(prev) or prev == VS16) and is_emoji(nxt)):
            return None
        return "zero-width"
    if cp == BOM:
        return "bom-at-start" if i == 0 else "bom"
    if cp == 0x00AD:
        return "soft-hyphen"
    if cp in _INVISIBLE:
        return "invisible"
    if _vs_ranges(cp) is not None:
        return None if _vs_attached(cp, prev) else "variation-selector"
    if (cp < 0x20 and cp not in (0x09, 0x0A, 0x0D)) or 0x7F <= cp <= 0x9F:
        return "control"
    if cp == 0x00A0:
        return "nbsp"
    if cp in _SPACES:
        return "space"
    if cp in _LINE_SEP:
        return "line-separator"
    if cp in _BLANK_LETTERS:
        return "blank-letter"
    if unicodedata.category(text[i]) == "Cf":
        return "format"
    return None


def _action(cls: str, policy: Policy, lang: Lang | None, in_lit: bool,
            path: str | None) -> tuple[str | None, str]:
    """(action, why). action None = not a finding under this policy."""
    if policy.mode == "off" and cls not in BLOCKING:
        return None, ""
    fix = policy.mode == "safe"
    if cls in ("nbsp", "space"):
        setting = policy.nbsp if cls == "nbsp" else policy.spaces
        if setting == "keep":
            return None, ""
        if lang is not None:  # code: outside a literal it is a syntax hazard, inside it is data
            if in_lit:
                return "noted", ""
            return ("normalised" if fix else "reported"), ""
        if setting == "report":
            return "noted", ""
        return ("normalised" if fix else "reported"), ""
    if cls in ("line-separator", "blank-letter", "format"):
        return "reported", ""
    if cls == "bom-at-start":
        if policy.bom_at_start == "keep":
            return None, ""
        if _ext(path) in _BOM_NEEDED:
            return "kept", "Windows PowerShell 5.1 needs the BOM to read non-ASCII text"
        return ("removed" if fix and policy.bom_at_start == "remove" else "reported"), ""
    return ("removed" if fix else "reported"), ""


def scan(text: str, policy: Policy, path: str | None = None) -> Result:
    lang = language_for(path)
    mask = literal_mask(text, lang) if lang is not None else None
    out: list[str] = []
    findings: list[Finding] = []
    line, line_start = 1, 0
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "\n":
            out.append(ch)
            line, line_start, i = line + 1, i + 1, i + 1
            continue
        if ord(ch) == BLACK_FLAG:
            end = _tag_sequence_end(text, i)
            if end is not None:
                out.append(text[i:end])
                i = end
                continue
        cls = classify(text, i)
        if cls is None:
            out.append(ch)
            i += 1
            continue
        in_lit = bool(mask[i]) if mask is not None else False
        action, why = _action(cls, policy, lang, in_lit, path)
        if action is not None:
            findings.append(Finding(line, i - line_start + 1, ord(ch), cls, action, in_lit,
                                    _context(text, i), why))
        if action == "normalised":
            out.append(" ")
        elif action != "removed":
            out.append(ch)
        i += 1
    return Result("".join(out), findings)
