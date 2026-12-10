"""Report rendering: text from the repo is displayed, never interpreted by the terminal."""

from scrub.report import Report, safe


def test_newline_inside_a_field_cannot_fake_a_report_line():
    r = Report("t")
    r.changed.append(("evil\n  = LICENSE   protected", "1"))
    assert "\n  = LICENSE" not in r.render()
    assert "\\x0a" in r.render()


def test_bidi_overrides_are_escaped_but_emoji_joiners_survive():
    assert safe("a\u202eb\u2066c\u2028") == "a\\u202eb\\u2066c\\u2028"
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    assert safe(family) == family
