"""The one message rule (src/scrub/msgfilter.py). Every other caller trusts these tests."""

import ast
from pathlib import Path

import pytest

from scrub.config import DEFAULTS
from scrub.msgfilter import Cleaner, make_cleaner

TRAILERS = DEFAULTS["remove_trailers"]
LINES = DEFAULTS["remove_lines"]

CLAUDE_MSG = (
    "Add order sync\n"
    "\n"
    "Sync orders every five minutes.\n"
    "\n"
    "\U0001f916 Generated with [Claude Code](https://claude.com/claude-code)\n"
    "\n"
    "Co-authored-by: Lukas <lukas@example.com>\n"
    "Signed-off-by: Lukas <lukas@example.com>\n"
    "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
).encode("utf-8")


def clean(msg: bytes):
    return Cleaner(TRAILERS, LINES).clean(msg)


def test_trailer_and_badge_removed_human_and_signoff_survive():
    r = clean(CLAUDE_MSG)
    assert r.message == (
        b"Add order sync\n"
        b"\n"
        b"Sync orders every five minutes.\n"
        b"\n"
        b"Co-authored-by: Lukas <lukas@example.com>\n"
        b"Signed-off-by: Lukas <lukas@example.com>\n"
    )
    kinds = sorted((k, p) for k, p, _ in r.removed)
    assert kinds == [("line", "*Generated with [Claude Code]*"), ("trailer", "Co-Authored-By: Claude*")]
    reasons = sorted(reason for reason, _ in r.kept)
    assert reasons == ["Signed-off-by (DCO sign-off)", "human co-author"]


def test_prose_mention_in_body_survives():
    msg = (
        b"Fix duplicate trailer bug\n"
        b"\n"
        b"Co-Authored-By: Claude was written twice by the old hook.\n"
        b"We asked Claude to explain the parser.\n"
        b"\n"
        b"Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>\n"
    )
    r = clean(msg)
    assert r.message == (
        b"Fix duplicate trailer bug\n"
        b"\n"
        b"Co-Authored-By: Claude was written twice by the old hook.\n"
        b"We asked Claude to explain the parser.\n"
    )


def test_last_paragraph_that_is_prose_is_not_a_trailer_block():
    msg = b"Subject\n\nCo-Authored-By: Claude is what the old tool wrote, see #12.\nIt was wrong.\n"
    assert clean(msg).message == msg


def test_single_paragraph_message_is_never_a_trailer_block():
    msg = b"Co-Authored-By: Claude <noreply@anthropic.com>\n"
    assert clean(msg).message == msg


def test_unchanged_message_is_byte_identical():
    msg = b"Subject  \n\n\n\nBody with  odd   spacing\n\n\nSigned-off-by: A <a@b.c>\n\n"
    r = clean(msg)
    assert r.message == msg
    assert r.removed == []


def test_cleaning_is_idempotent():
    once = clean(CLAUDE_MSG).message
    assert clean(once).message == once


def test_badge_inside_trailer_paragraph_is_removed_then_trailer_too():
    msg = (
        b"Subject\n\nBody.\n\n"
        b"Generated with Claude Code\n"
        b"Co-Authored-By: Claude <noreply@anthropic.com>\n"
    )
    assert clean(msg).message == b"Subject\n\nBody.\n"


def test_token_match_is_case_insensitive_like_git():
    msg = b"Subject\n\nco-authored-by: Claude Sonnet <noreply@anthropic.com>\n"
    assert clean(msg).message == b"Subject\n"


def test_square_brackets_are_literal_not_character_classes():
    c = Cleaner([], ["*Generated with [Claude Code]*"])
    assert c.clean(b"S\n\nGenerated with C\n").message == b"S\n\nGenerated with C\n"
    assert c.clean(b"S\n\nx Generated with [Claude Code](u)\n\nmore\n").message == b"S\n\nmore\n"


def test_subject_line_is_never_removed_by_a_line_rule():
    msg = b"Generated with Claude Code\n\nBody\n"
    assert clean(msg).message == msg


def test_line_rule_never_removes_signoff_or_human_coauthor():
    c = Cleaner([], ["*Lukas*"])
    msg = b"S\n\nCo-authored-by: Lukas <l@x>\nSigned-off-by: Lukas <l@x>\n"
    assert c.clean(msg).message == msg


def test_trailer_continuation_lines_go_with_their_trailer():
    msg = b"S\n\nCo-Authored-By: Claude\n  <noreply@anthropic.com>\nSigned-off-by: A <a@b>\n"
    assert clean(msg).message == b"S\n\nSigned-off-by: A <a@b>\n"


def test_crlf_message_is_cleaned_and_keeps_crlf():
    msg = b"S\r\n\r\nBody\r\n\r\nCo-Authored-By: Claude <noreply@anthropic.com>\r\n"
    assert clean(msg).message == b"S\r\n\r\nBody\r\n"


@pytest.mark.parametrize("pattern", ["Signed-off-by: *", "signed-off-by: Lukas*"])
def test_signoff_patterns_are_refused(pattern):
    with pytest.raises(ValueError, match="Signed-off-by"):
        Cleaner([pattern], [])


@pytest.mark.parametrize("pattern", ["Co-authored-by: *", "Co-authored-by:*", "Co-authored-by: * *"])
def test_catch_all_coauthor_patterns_are_refused(pattern):
    with pytest.raises(ValueError, match="human"):
        Cleaner([pattern], [])


@pytest.mark.parametrize("pattern", ["*", " * ", "**"])
def test_catch_all_line_patterns_are_refused(pattern):
    with pytest.raises(ValueError):
        Cleaner([], [pattern])


def test_make_cleaner_is_the_bytes_callback_filter_repo_calls():
    cb = make_cleaner(TRAILERS, LINES)
    assert cb(CLAUDE_MSG) == clean(CLAUDE_MSG).message


def test_module_parses_as_python_3_8():
    """filter-repo may run under Python 3.8 (it does on the owner's PC), and it loads this file."""
    src = Path(__file__).parents[1].joinpath("src", "scrub", "msgfilter.py").read_text("utf-8")
    ast.parse(src, feature_version=(3, 8))
