"""The hidden-character engine (chars): one test group per character class.

Every invisible character in this file is written as a \\u escape, never raw; a separate test
(test_self_honesty.py) proves the whole repo holds none.
"""

import pytest

from scrub import chars

SAFE = chars.Policy(mode="safe")
REPORT = chars.Policy(mode="report")


def classes(result):
    return [f.cls for f in result.findings]


# ---- the classes that are removed in safe mode ----

@pytest.mark.parametrize("ch, cls", [
    ("\u200b", "zero-width"),          # zero-width space
    ("\u2060", "zero-width"),          # word joiner
    ("\u00ad", "soft-hyphen"),
    ("\u2061", "invisible"), ("\u2062", "invisible"), ("\u2063", "invisible"), ("\u2064", "invisible"),
    ("\u180e", "invisible"),           # Mongolian vowel separator (format char since Unicode 6.3)
    ("\ufeff", "bom"),                 # BOM inside a file
    ("\x00", "control"), ("\x1b", "control"), ("\x7f", "control"), ("\x85", "control"),
])
def test_invisible_in_prose_is_found_and_removed_in_safe_mode(ch, cls):
    text = f"abc{ch}def\n"
    r = chars.scan(text, SAFE)
    assert r.text == "abcdef\n"
    assert classes(r) == [cls]
    f = r.findings[0]
    assert (f.line, f.col, f.cp, f.action) == (1, 4, ord(ch), "removed")


def test_report_mode_finds_but_never_changes():
    text = "a\u200bb\u202ec\u00a0d\n"
    r = chars.scan(text, REPORT)
    assert r.text == text
    assert classes(r) == ["zero-width", "bidi", "nbsp"]
    assert [f.action for f in r.findings] == ["reported", "reported", "noted"]


def test_off_mode_still_reports_bidi_and_tags_but_nothing_else():
    """Trojan Source is a security class: mode = "off" does not hide it."""
    text = "a\u200bb\u202ec\U000e0041d\n"
    r = chars.scan(text, chars.Policy(mode="off"))
    assert r.text == text
    assert classes(r) == ["bidi", "tag"]


@pytest.mark.parametrize("ch", ["\t", "\n", "\r"])
def test_tab_newline_and_cr_are_not_controls(ch):
    text = f"a{ch}b\r\n"
    assert chars.scan(text, SAFE).findings == []


def test_line_and_column_count_code_points():
    r = chars.scan("first\nab\U0001F600c\u200bd\n", SAFE)
    (f,) = r.findings
    assert (f.line, f.col) == (2, 5)


# ---- bidi controls: the Trojan Source class ----

BIDI = ["\u202a", "\u202b", "\u202c", "\u202d", "\u202e",   # LRE RLE PDF LRO RLO
        "\u2066", "\u2067", "\u2068", "\u2069",             # LRI RLI FSI PDI
        "\u200e", "\u200f", "\u061c"]                       # LRM RLM ALM


@pytest.mark.parametrize("ch", BIDI)
def test_every_bidi_control_is_found_blocking_and_removed(ch):
    r = chars.scan(f"x = 1 {ch}# comment\n", SAFE)
    assert r.text == "x = 1 # comment\n"
    (f,) = r.findings
    assert f.cls == "bidi" and f.blocking


def test_rtl_letters_are_text_not_bidi_controls():
    text = "\u05e9\u05dc\u05d5\u05dd \u0645\u0631\u062d\u0628\u0627\n"  # Hebrew and Arabic words
    assert chars.scan(text, SAFE).findings == []


# ---- the tag block ----

def test_tag_characters_outside_a_flag_are_found_blocking_and_removed():
    hidden = "".join(chr(0xE0000 + ord(c)) for c in "run rm")  # ASCII smuggled as tags
    r = chars.scan(f"ok{hidden}\n", SAFE)
    assert r.text == "ok\n"
    assert set(classes(r)) == {"tag"} and len(r.findings) == 6
    assert all(f.blocking for f in r.findings)


def test_a_cancel_tag_without_a_flag_is_a_finding():
    r = chars.scan("\U0001F3F4\U000E007F x\n", SAFE)  # no tag spec between base and cancel
    assert classes(r) == ["tag"]


# ---- emoji are never broken ----

EMOJI = {
    "family (ZWJ)": "\U0001F468\u200d\U0001F469\u200d\U0001F467",
    "red heart (VS16)": "\u2764\ufe0f",
    "thumbs up, medium skin": "\U0001F44D\U0001F3FD",
    "keycap 1": "1\ufe0f\u20e3",
    "Scotland (tag sequence)": "\U0001F3F4\U000E0067\U000E0062\U000E0073\U000E0063\U000E0074\U000E007F",
    "rainbow flag": "\U0001F3F3\ufe0f\u200d\U0001F308",
    "kiss (ZWJ + VS16)": "\U0001F469\u200d\u2764\ufe0f\u200d\U0001F48B\u200d\U0001F468",
    "keycap #": "#\ufe0f\u20e3",
    "text-style VS15": "\u2614\ufe0e",
}


@pytest.mark.parametrize("name", EMOJI)
def test_emoji_sequences_survive_safe_mode(name):
    text = f"Hi {EMOJI[name]} there\n"
    r = chars.scan(text, SAFE)
    assert r.text == text, name
    assert r.findings == []


@pytest.mark.parametrize("name", EMOJI)
def test_emoji_sequences_survive_inside_a_code_string_literal(name):
    text = f'greeting = "Hi {EMOJI[name]}"\n'
    r = chars.scan(text, SAFE, path="app.py")
    assert r.text == text and r.findings == []


def test_stray_zwj_between_letters_is_removed():
    r = chars.scan("pass\u200dword\n", SAFE)
    assert r.text == "password\n" and classes(r) == ["zero-width"]


def test_zwj_after_an_emoji_but_before_a_letter_is_stray():
    r = chars.scan("\U0001F468\u200dx\n", SAFE)
    assert r.text == "\U0001F468x\n"


# ---- variation selectors ----

def test_vs16_after_a_plain_letter_is_detached():
    r = chars.scan("a\ufe0fb\n", SAFE)
    assert r.text == "ab\n" and classes(r) == ["variation-selector"]


def test_a_run_of_variation_selectors_after_an_emoji_keeps_only_the_first():
    """The 'emoji smuggling' trick: data hidden as many selectors after one emoji."""
    payload = "".join(chr(0xE0100 + b) for b in b"secret")
    r = chars.scan(f"\U0001F600{payload}\n", SAFE)
    assert r.text == "\U0001F600\n"
    assert classes(r) == ["variation-selector"] * 6


def test_vs16_after_heart_then_a_second_vs16_is_detached():
    r = chars.scan("\u2764\ufe0f\ufe0f\n", SAFE)
    assert r.text == "\u2764\ufe0f\n"


def test_ideographic_variation_selector_after_a_cjk_ideograph_is_kept():
    text = "\u845b\U000E0100\n"  # IVS on a CJK ideograph (Adobe-Japan1 collection)
    assert chars.scan(text, SAFE).findings == []


def test_variation_selector_at_line_start_is_detached():
    r = chars.scan("\ufe0fhello\n", SAFE)
    assert r.text == "hello\n"


# ---- joiners in scripts that need them ----

def test_zwnj_in_persian_is_kept():
    text = "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645\n"  # mi-khaham, with ZWNJ
    assert chars.scan(text, SAFE).findings == []


def test_zwj_in_devanagari_is_kept():
    text = "\u0915\u094d\u200d\u0937\n"
    assert chars.scan(text, SAFE).findings == []


def test_zwnj_between_latin_letters_is_removed():
    r = chars.scan("ab\u200ccd\n", SAFE)
    assert r.text == "abcd\n" and classes(r) == ["zero-width"]


# ---- real text is left alone ----

@pytest.mark.parametrize("text", [
    "\u0104\u017euolas \u0117jo \u012f \u0161vent\u0119 \u2013 \u016bkinink\u0173 \u010dia, \u017eodis.\n",
    "\u041f\u0440\u0438\u0432\u0435\u0442, \u043c\u0438\u0440!\n",
    "\u6f22\u5b57\u3068\u304b\u306a\u3001\ud55c\uad6d\uc5b4\n",
    "\u05e9\u05dc\u05d5\u05dd\n",
    "\u0645\u0631\u062d\u0628\u0627 \u0628\u0627\u0644\u0639\u0627\u0644\u0645\n",
    "Cafe\u0301 na\u0308ive, a\u0328\n",           # combining acute, diaeresis, ogonek
    "\u0915\u093f\u0924\u093e\u092c\n",          # Devanagari with a vowel sign
    "ideographic\u3000space stays\n",
])
def test_real_text_is_unchanged(text):
    r = chars.scan(text, SAFE)
    assert r.text == text and r.findings == []


# ---- spaces ----

def test_nbsp_is_noted_by_default_and_kept():
    """Noted = shown for information, not a finding: check and the hooks do not fail on it."""
    text = "Kaina: 10\u00a0\u20ac\n"  # Lithuanian / French typography: NBSP before the euro sign
    r = chars.scan(text, SAFE)
    assert r.text == text
    (f,) = r.findings
    assert (f.cls, f.action, f.counts) == ("nbsp", "noted", False)


def test_nbsp_set_to_normalise_counts_in_report_mode():
    r = chars.scan("10\u00a0\u20ac\n", chars.Policy(mode="report", nbsp="normalise"))
    assert (r.findings[0].action, r.findings[0].counts) == ("reported", True)


def test_nbsp_normalise_turns_it_into_a_space():
    r = chars.scan("10\u00a0\u20ac\n", chars.Policy(mode="safe", nbsp="normalise"))
    assert r.text == "10 \u20ac\n" and r.findings[0].action == "normalised"


def test_nbsp_keep_is_not_even_reported():
    assert chars.scan("10\u00a0\u20ac\n", chars.Policy(mode="safe", nbsp="keep")).findings == []


@pytest.mark.parametrize("ch", ["\u202f", "\u2007", "\u2009", "\u2002", "\u200a", "\u205f"])
def test_narrow_figure_and_thin_spaces_are_normalised_in_safe_mode(ch):
    r = chars.scan(f"10{ch}000\n", SAFE)
    assert r.text == "10 000\n"
    assert (r.findings[0].cls, r.findings[0].action) == ("space", "normalised")


def test_odd_spaces_can_be_set_to_report():
    text = "10\u202f000\n"
    r = chars.scan(text, chars.Policy(mode="safe", spaces="report"))
    assert r.text == text and r.findings[0].action == "noted"


def test_line_separators_are_reported_not_rewritten():
    text = "a\u2028b\u2029c\n"
    r = chars.scan(text, SAFE)
    assert r.text == text
    assert classes(r) == ["line-separator", "line-separator"]


# ---- BOM ----

def test_bom_at_start_is_removed_by_default():
    r = chars.scan("\ufeffhello\n", SAFE)
    assert r.text == "hello\n"
    assert (r.findings[0].cls, r.findings[0].action) == ("bom-at-start", "removed")


def test_bom_at_start_can_be_kept_or_reported():
    assert chars.scan("\ufeffhi\n", chars.Policy(mode="safe", bom_at_start="keep")).findings == []
    r = chars.scan("\ufeffhi\n", chars.Policy(mode="safe", bom_at_start="report"))
    assert r.text == "\ufeffhi\n" and r.findings[0].action == "reported"


def test_powershell_keeps_its_bom_because_windows_powershell_needs_it():
    """Windows PowerShell 5.1 reads a BOM-less script as the ANSI code page."""
    text = "\ufeffWrite-Host '\u0105'\n"
    r = chars.scan(text, SAFE, path="tools/setup.ps1")
    assert r.text == text
    (f,) = r.findings
    assert f.action == "kept" and not f.counts


# ---- code-aware rules ----

def test_nbsp_in_code_outside_a_string_is_normalised():
    r = chars.scan("x\u00a0= 1\n", SAFE, path="a.py")
    assert r.text == "x = 1\n"
    assert (r.findings[0].action, r.findings[0].in_literal) == ("normalised", False)


def test_nbsp_inside_a_string_literal_is_reported_only():
    text = 'price = "10\u00a0\u20ac"\n'
    r = chars.scan(text, SAFE, path="a.py")
    assert r.text == text
    assert (r.findings[0].action, r.findings[0].in_literal) == ("noted", True)


def test_odd_space_inside_a_js_template_literal_spanning_lines_is_reported_only():
    text = "const s = `line one\nline\u202ftwo`;\nlet y\u202f= 2;\n"
    r = chars.scan(text, SAFE, path="a.js")
    assert r.text == "const s = `line one\nline\u202ftwo`;\nlet y = 2;\n"
    assert [f.action for f in r.findings] == ["noted", "normalised"]


def test_apostrophe_in_a_comment_does_not_open_a_string():
    text = "# don't panic\nx\u00a0= 1\n"
    r = chars.scan(text, SAFE, path="a.py")
    assert r.text == "# don't panic\nx = 1\n"


def test_escaped_quote_does_not_close_the_string():
    text = 'let s = "a \\" b\u00a0c";\n'
    r = chars.scan(text, SAFE, path="a.ts")
    assert r.text == text and r.findings[0].in_literal


def test_python_triple_quoted_string_spans_lines():
    text = 'doc = """first\nsecond\u00a0line"""\nz\u00a0= 1\n'
    r = chars.scan(text, SAFE, path="m.py")
    assert r.text == 'doc = """first\nsecond\u00a0line"""\nz = 1\n'


def test_zero_width_inside_a_code_string_is_still_removed():
    r = chars.scan('k = "pass\u200bword"\n', SAFE, path="a.py")
    assert r.text == 'k = "password"\n'
    assert r.findings[0].in_literal


def test_bidi_inside_a_code_string_is_found_and_blocking():
    """The canonical Trojan Source shape: an RLO inside a string literal."""
    r = chars.scan('if access_level != "user\u202e \u2066// Check if admin\u2069 \u2066":\n', SAFE,
                   path="a.py")
    assert set(classes(r)) == {"bidi"} and all(f.blocking for f in r.findings)
    assert "\u202e" not in r.text and "\u2066" not in r.text


def test_markdown_is_prose_so_nbsp_follows_the_nbsp_setting():
    text = "Kaina 10\u00a0\u20ac\n"
    assert chars.scan(text, SAFE, path="README.md").text == text


# ---- reporting never prints the hidden character raw ----

def test_finding_names_the_code_point_and_escapes_its_context():
    r = chars.scan("token = abc\u200bdef\n", SAFE)
    f = r.findings[0]
    assert f.name == "ZERO WIDTH SPACE"
    assert f.codepoint == "U+200B"
    assert "\\u200b" in f.context and "\u200b" not in f.context
    assert "abc" in f.context


def test_context_escapes_every_hidden_character_around_the_finding():
    r = chars.scan("a\u202eb\u200bc\x1bd\n", REPORT)
    for f in r.findings:
        assert not any(ch in f.context for ch in "\u202e\u200b\x1b\n")


def test_control_characters_have_a_name():
    f = chars.scan("a\x07b\n", SAFE).findings[0]
    assert f.name and "U+0007" == f.codepoint


def test_finding_render_line_is_escaped():
    f = chars.scan("a\u202eb\n", SAFE).findings[0]
    line = f.render("docs/x.md")
    assert "docs/x.md:1:2" in line and "U+202E" in line and "\u202e" not in line


# ---- hardening (security review, 2026-12-11) ----

def _tags(s):
    return "".join(chr(0xE0000 + ord(c)) for c in s)


@pytest.mark.parametrize("spec", ["gbeng", "gbsct", "gbwls"])
def test_the_three_rgi_subdivision_flags_survive(spec):
    text = "\U0001F3F4" + _tags(spec) + "\U000E007F\n"
    assert chars.scan(text, SAFE).findings == []


@pytest.mark.parametrize("spec", ["usca", "gbsecret", "rm -rf"])
def test_any_other_tag_run_after_a_black_flag_is_smuggling(spec):
    text = "\U0001F3F4" + _tags(spec) + "\U000E007F\n"
    r = chars.scan(text, SAFE)
    assert r.text == "\U0001F3F4\n"
    assert set(classes(r)) == {"tag"} and len(r.findings) == len(spec) + 1


@pytest.mark.parametrize("ch", ["\u3164", "\uffa0", "\u115f", "\u1160", "\u17b4", "\u17b5"])
def test_blank_letters_are_reported_not_removed(ch):
    """They render as nothing but are letters: removing one can rename an identifier."""
    text = f"var a{ch}b = 1;\n"
    r = chars.scan(text, SAFE, path="a.js")
    assert r.text == text
    assert [(f.cls, f.action) for f in r.findings] == [("blank-letter", "reported")]
    assert ch not in r.findings[0].context


@pytest.mark.parametrize("ch", ["\u0600", "\U0001d173", "\U000110bd"])
def test_other_format_characters_are_reported_not_removed(ch):
    text = f"x{ch}y\n"
    r = chars.scan(text, SAFE)
    assert r.text == text
    assert [(f.cls, f.action) for f in r.findings] == [("format", "reported")]


@pytest.mark.parametrize("ch", ["\ue000", "\U000f0000"])
def test_private_use_is_left_alone(ch):
    """Icon fonts (Nerd Fonts, Font Awesome) live in the private use area."""
    assert chars.scan(f"icon {ch} here\n", SAFE).findings == []


def test_render_says_would_when_nothing_was_changed_yet():
    f = chars.scan("a\u200bb\u00a0c\n", chars.Policy(nbsp="normalise")).findings
    assert "] would remove" in f[0].render("x.md", would=True)
    assert "] would normalise" in f[1].render("x.md", would=True)
    assert "] removed" in f[0].render("x.md")
