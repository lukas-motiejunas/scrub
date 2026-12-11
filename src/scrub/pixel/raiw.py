"""The `visible` backend (visible_engine = "raiw") and the `--verify` detector: remove-ai-watermarks.

Contracts:
- Installed only by the optional extra scrub[wmr] (`remove-ai-watermarks[visible]`), and used
  only from scrub's own environment: a copy found outside sys.prefix is refused, so a
  separately installed one is never picked up.
- Called as a library (remove_ai_watermarks.api / .identify), never as a subprocess.
- The fill backend is pinned to "cv2" (classical inpainting, no model download). Its "auto"
  would pick MI-GAN or LaMa when their extras are present, and those download models.
- What it says is reported as it says it: the mark labels, its post-fill check status, its
  log warnings, the identify verdict. scrub adds no verdict of its own.
"""

from __future__ import annotations

import importlib.util
import logging
import sys
from dataclasses import dataclass, field
from pathlib import Path

NAME = "remove-ai-watermarks"
INSTALL = 'install scrub[wmr]: uv tool install --force "scrub[wmr]" (from scrub\'s checkout: ".[wmr]")'


def available() -> tuple[bool, str]:
    """(True, version) or (False, why not)."""
    spec = importlib.util.find_spec("remove_ai_watermarks")
    if spec is None or not spec.origin:
        return False, f"{NAME} is not installed in scrub's environment; {INSTALL}"
    origin, prefix = Path(spec.origin).resolve(), Path(sys.prefix).resolve()
    if not origin.is_relative_to(prefix):
        return False, (f"{NAME} found at {origin}, outside scrub's environment ({prefix}); "
                       f"scrub uses only its own copy: {INSTALL}")
    from importlib.metadata import version
    return True, version("remove-ai-watermarks")


class _Collect(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.lines: list[str] = []

    def emit(self, record):
        self.lines.append(record.getMessage())


@dataclass
class VisibleResult:
    changed: bool
    labels: list[str]
    status: str  # raiw's own: no_watermark | cleaned | partial | unvalidated
    said: list[str] = field(default_factory=list)  # its warnings, verbatim


def _quoted(fn, *args, **kw):
    """Run fn with raiw's log warnings collected (to quote in the report), not printed."""
    log = logging.getLogger("remove_ai_watermarks")
    h = _Collect()
    log.addHandler(h)
    old, log.propagate = log.propagate, False
    try:
        return fn(*args, **kw), h.lines
    finally:
        log.propagate = old
        log.removeHandler(h)


def visible(src: Path, dst: Path) -> VisibleResult:
    from remove_ai_watermarks import api
    r, said = _quoted(api.remove_visible_detailed, src, dst, backend="cv2",
                      strip_metadata=False, write_noop=False)
    return VisibleResult(dst.exists(), list(r.labels), str(r.status), said)


def identify(path: Path) -> tuple[dict, list[str]]:
    """raiw's provenance verdict for one image (its own JSON contract, schema 1) and the
    warnings it logged."""
    from remove_ai_watermarks.identify import identify as _identify
    report, said = _quoted(_identify, path)
    return report.to_dict(), said


def identify_line(d: dict) -> str:
    keep = ("is_ai_generated", "platform", "confidence", "watermarks")
    return ", ".join(f"{k}={d.get(k)!r}" for k in keep)
