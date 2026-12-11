"""The `[reencode]` and `[wmr]` tables of scrub.toml (read when `[media] pixel` selects them).

Contract (same rulebook as scrub/config.py): an unknown key or a wrong value is an error, never
a guess. `pixel = "wmr"` without a `[wmr] reason` is an error, because the reason is printed in
every report of a run that edits pixels or removes AI provenance (checked in config.load, which
sees both tables).
"""

from __future__ import annotations

from dataclasses import dataclass

BACKENDS = ("metadata", "visible", "invisible")
RUN_ORDER = ("visible", "invisible", "metadata")
VISIBLE_ENGINES = ("raiw", "gwr")

REENCODE_DEFAULTS: dict = {"quality": 90, "max_side": 0, "noise": 0}
WMR_DEFAULTS: dict = {
    "backends": ["metadata", "visible"],
    "visible_engine": "raiw",
    "allow_model_download": False,
    "reason": "",
}

_RENDER = """
# Read only when [media] pixel = "reencode": decode, optional resize and noise, save again.
# quality: 1..100 for JPEG and WebP (PNG is always lossless). max_side: 0 keeps the size,
# otherwise the longest side in pixels (16 or more). noise: Gaussian sigma 0..25 (0 = none).
[reencode]
quality = 90
max_side = 0
noise = 0

# Read only when [media] pixel = "wmr" (needs the extra for "visible" with raiw:
# `uv tool install "scrub[wmr]"`). backends, run in this order when listed:
#   visible   - a known visible AI mark, by remove-ai-watermarks (visible_engine = "raiw")
#               or by gwr (visible_engine = "gwr", a pinned binary scrub downloads on first use)
#   invisible - SynthID: lossy SDXL regeneration by gwr; needs about 7.3 GB of models, which
#               are fetched ONLY with allow_model_download = true (else it fails closed)
#   metadata  - AI/C2PA metadata, by the vendored watermarks-remover (stdlib, no download)
# reason is REQUIRED with pixel = "wmr" and printed in every report.
[wmr]
backends = ["metadata", "visible"]
visible_engine = "raiw"
allow_model_download = false
reason = ""
"""


@dataclass(frozen=True)
class ReencodeConfig:
    quality: int = 90
    max_side: int = 0
    noise: float = 0


@dataclass(frozen=True)
class WmrConfig:
    backends: tuple[str, ...] = ("metadata", "visible")
    visible_engine: str = "raiw"
    allow_model_download: bool = False
    reason: str = ""

    def run_order(self) -> tuple[str, ...]:
        """Pixels first, metadata last: the pixel tools write new files, and the metadata
        backend must see the bytes that will be kept."""
        return tuple(b for b in RUN_ORDER if b in self.backends)

    def uses_gwr(self) -> bool:
        return "invisible" in self.backends or (
            "visible" in self.backends and self.visible_engine == "gwr")


def _table(data, name: str, defaults: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError(f"[{name}] must be a table")
    unknown = sorted(set(data) - set(defaults))
    if unknown:
        raise ValueError(f"[{name}]: unknown key(s) {', '.join(unknown)}; known: "
                         f"{', '.join(defaults)}")
    return {**defaults, **data}


def _number(t: dict, key: str, lo, hi, kinds=(int,), where="reencode"):
    v = t[key]
    if isinstance(v, bool) or not isinstance(v, kinds) or not lo <= v <= hi:
        raise ValueError(f"[{where}] {key} must be a number from {lo} to {hi}, got {v!r}")
    return v


def parse_reencode(data) -> ReencodeConfig:
    t = _table(data, "reencode", REENCODE_DEFAULTS)
    quality = _number(t, "quality", 1, 100)
    max_side = _number(t, "max_side", 0, 1 << 16)
    if 0 < max_side < 16:
        raise ValueError(f"[reencode] max_side must be 0 (keep the size) or 16 and up, got "
                         f"{max_side}")
    noise = _number(t, "noise", 0, 25, (int, float))
    return ReencodeConfig(quality, max_side, noise)


def parse_wmr(data) -> WmrConfig:
    t = _table(data, "wmr", WMR_DEFAULTS)
    backends = t["backends"]
    if not isinstance(backends, list) or not backends:
        raise ValueError(f"[wmr] backends must be a non-empty list of {' | '.join(BACKENDS)}")
    for b in backends:
        if b not in BACKENDS:
            raise ValueError(f"[wmr] backends: {b!r} is not one of {' | '.join(BACKENDS)}")
        if backends.count(b) > 1:
            raise ValueError(f"[wmr] backends: {b!r} is listed twice")
    engine = t["visible_engine"]
    if engine not in VISIBLE_ENGINES:
        raise ValueError(f"[wmr] visible_engine must be one of {' | '.join(VISIBLE_ENGINES)}, "
                         f"got {engine!r}")
    allow = t["allow_model_download"]
    if not isinstance(allow, bool):
        raise ValueError(f"[wmr] allow_model_download must be true or false, got {allow!r}")
    reason = t["reason"]
    if not isinstance(reason, str):
        raise ValueError("[wmr] reason must be a string")
    return WmrConfig(tuple(backends), engine, allow, reason.strip())


def render() -> str:
    return _RENDER
