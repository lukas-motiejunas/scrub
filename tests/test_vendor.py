"""The vendored watermarks-remover: licence kept, provenance recorded, only marked import edits,
and calling it leaves scrub's process as it was."""

from __future__ import annotations

import re
import sys
from pathlib import Path

from pixelfix import AI_SOFTWARE, make_marked_png

REPO = Path(__file__).resolve().parent.parent
VENDOR = REPO / "src" / "scrub" / "vendor" / "watermarks_remover"
COMMIT = "c88e396a49cc95633d8c88fc94552fbb31237653"
URL = "https://github.com/guillaumemeyer/watermarks-remover"


def test_licence_notice_and_third_party_record_the_source():
    lic = (VENDOR / "LICENSE").read_text("utf-8")
    assert lic.startswith("MIT License") and "Guillaume Meyer" in lic
    for doc in (REPO / "THIRD_PARTY.md", REPO / "NOTICE", VENDOR / "__init__.py"):
        text = doc.read_text("utf-8")
        assert URL in text and COMMIT in text and "MIT" in text, doc
    third = (REPO / "THIRD_PARTY.md").read_text("utf-8")
    assert "wiltodelta/remove-ai-watermarks" in third and "Apache-2.0" in third
    assert "froggeric/gemini-watermark-and-synthid-remover" in third and "v1.17.1" in third


def test_every_local_change_is_a_marked_import_line():
    marked = []
    for f in sorted(VENDOR.glob("*.py")):
        if f.name == "__init__.py":  # scrub's own file, says so
            continue
        for n, line in enumerate(f.read_text("utf-8").splitlines(), 1):
            if "scrub: local change" in line:
                marked.append((f.name, n, line))
                assert re.match(r"^(from|import) ", line), line
                assert f"(upstream service/scripts/{f.name})" in line, line
    assert [(name, n) for name, n, _ in marked] == [("image_meta.py", 24)]


def test_importing_the_vendored_code_leaves_the_std_streams_alone():
    for name in [m for m in sys.modules if m.startswith("scrub.vendor") or m == "scrub.pixel.wr"]:
        del sys.modules[name]
    before = [(s, s.encoding, s.errors) for s in (sys.stdout, sys.stderr)]
    from scrub.pixel import wr
    wr.load()
    assert [(s, s.encoding, s.errors) for s in (sys.stdout, sys.stderr)] == before


def test_strip_and_inspect_are_called_as_code(tmp_path):
    from scrub.pixel import wr
    data = make_marked_png(tmp_path / "m.png").read_bytes()
    findings = wr.inspect(data)
    assert findings and any("caBX" in f for f in findings)
    out, actions = wr.strip(data)
    assert "drop chunk caBX" in actions and "drop chunk tEXt" in actions
    assert AI_SOFTWARE.encode() not in out and wr.inspect(out) == []
