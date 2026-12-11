"""The pixel lane for one image: `[media] pixel = "reencode" | "wmr"`, before scrub's own strip.

Order (scrub/media/run.py calls this, then strips, writes and re-checks):
  pixel steps (in memory or in a temp folder outside the repo) -> format and size checks ->
  scrub's metadata strip -> backup -> atomic replace -> re-read and verify -> re-scan.

Contracts:
- Only `scrub media` runs this; `scrub check` and the hooks never do (they never pass a lane).
- JPEG, PNG and WebP only, one frame. GIF and animated files skip the lane (and are still
  stripped). A failing step fails the file: it is left untouched (exit 2).
- A dry run downloads nothing and does not run the SynthID regeneration (lossy, minutes per
  image); it says what it would do.
- Wording: each step says what ran and quotes the tool. No line says a watermark was removed;
  only `--verify` runs a detector, and its answer is quoted as it was given.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from scrub.config import Config
from scrub.media import images
from scrub.media.model import PROVENANCE, MediaError, Policy
from scrub.pixel import cache, gwr, raiw, reencode, wr
from scrub.pixel.reencode import PixelError

LANE_FORMATS = ("jpeg", "png", "webp")
_EXT = {"jpeg": ".jpg", "png": ".png", "webp": ".webp"}
# gwr prints its temp input/output paths on these lines; they say nothing about the image.
_GWR_PATH_LINES = re.compile(r"\] (Loading|Saved|Image): ")


SAID = "  "  # a step line that starts with this quotes a tool; it is not a step of its own


class PixelSkip(Exception):
    """The lane does not apply to this file (it is still stripped). Not an error."""


class PixelRefuse(Exception):
    """The lane would break a rule scrub keeps (provenance = keep): the file is skipped."""


@dataclass
class Outcome:
    data: bytes
    steps: list[str] = field(default_factory=list)
    verify: list[str] = field(default_factory=list)
    verify_raw: dict = field(default_factory=dict)
    rescan: list[str] = field(default_factory=list)
    skipped: str = ""

    def to_json(self, mode: str) -> dict:
        return {"mode": mode, "steps": self.steps, "skipped": self.skipped,
                "rescan": self.rescan, "verify": self.verify, "detectors": self.verify_raw}


@dataclass
class Lane:
    cfg: Config
    apply: bool
    verify: bool = False

    @property
    def mode(self) -> str:
        return self.cfg.media.pixel

    def header(self) -> str:
        if self.mode == "reencode":
            r = self.cfg.reencode
            return (f"pixel = reencode: quality {r.quality}, max_side {r.max_side}, noise "
                    f"{r.noise:g} (JPEG, PNG and WebP; videos get the metadata strip only)")
        w = self.cfg.wmr
        return (f"pixel = wmr, reason: {w.reason}; backends: {', '.join(w.backends)}; "
                f"visible_engine: {w.visible_engine}; allow_model_download: "
                f"{str(w.allow_model_download).lower()} (JPEG, PNG and WebP; videos get the "
                "metadata strip only)")

    def summary(self) -> dict:
        if self.mode == "reencode":
            r = self.cfg.reencode
            return {"mode": "reencode", "quality": r.quality, "max_side": r.max_side,
                    "noise": r.noise}
        w = self.cfg.wmr
        return {"mode": "wmr", "reason": w.reason, "backends": list(w.backends),
                "visible_engine": w.visible_engine,
                "allow_model_download": w.allow_model_download}

    # ---- one file ----

    def run(self, data: bytes, policy: Policy) -> Outcome:
        """Raises PixelError/GwrError (file error), PixelRefuse (file skipped); a PixelSkip
        comes back as an Outcome with `skipped` set and the bytes unchanged."""
        fmt = images.sniff(data)
        try:
            if fmt not in LANE_FORMATS:
                raise PixelSkip(f"{(fmt or 'this format').upper()}: the pixel lane handles "
                                "JPEG, PNG and WebP")
            kept = images.clean(data, policy).kept
            if self.mode == "reencode" and any(i.category == PROVENANCE and i.kind ==
                                               "C2PA/JUMBF" for i in kept):
                raise PixelRefuse("C2PA manifest present and [media] provenance = keep; "
                                  "re-encoding would drop it (untouched)")
            size = _frames_and_size(data, fmt)
            out = (self._reencode(data, fmt, policy) if self.mode == "reencode"
                   else self._wmr(data, fmt))
        except PixelSkip as e:
            return Outcome(data, skipped=str(e))
        except MediaError as e:
            raise PixelError(str(e)) from None
        self._check(data, out.data, fmt, size)
        if self.verify:
            self._detect(out, data, fmt, "before")
        return out

    def after(self, out: Outcome, final: bytes) -> list[str]:
        """The re-scan and the detectors on the bytes that are kept (written, or in memory in
        a dry run). Returns problems; an empty list means the re-scan passed."""
        problems = []
        if self.mode == "wmr" and "metadata" in self.cfg.wmr.backends:
            found = wr.inspect(final)
            if found:
                problems.append("re-scan by watermarks-remover still finds: " + "; ".join(found))
            else:
                out.rescan.append("re-scan by watermarks-remover: no C2PA or AI metadata found")
        if self.verify:
            self._detect(out, final, images.sniff(final), "after")
        return problems

    # ---- the steps ----

    def _reencode(self, data: bytes, fmt: str, policy: Policy) -> Outcome:
        new, label = reencode.reencode(data, fmt, self.cfg.reencode, policy)
        return Outcome(new, steps=[label])

    def _wmr(self, data: bytes, fmt: str) -> Outcome:
        w = self.cfg.wmr
        out = Outcome(data)
        with tempfile.TemporaryDirectory(prefix="scrub-pixel-") as tmp:
            work = Path(tmp)
            for n, step in enumerate(w.run_order()):
                src = work / f"{n}-in{_EXT[fmt]}"
                dst = work / f"{n}-out{_EXT[fmt]}"
                src.write_bytes(out.data)
                if step == "visible" and w.visible_engine == "raiw":
                    ok, info = raiw.available()
                    if not ok:
                        raise PixelError(info)
                    r = raiw.visible(src, dst)
                    out.steps.append(
                        f"visible-mark removal by {raiw.NAME} {info} (cv2 fill): "
                        f"{', '.join(r.labels) or 'no known mark found'}; its post-fill "
                        f"check: {r.status}")
                    out.steps += [f"{SAID}{raiw.NAME} said: {s}" for s in r.said]
                elif step == "visible":
                    g = gwr.Gwr(cache.root())
                    try:
                        g.ensure(may_download=self.apply)
                    except gwr.NotFetched as e:
                        out.steps.append(f"visible-mark removal by gwr {gwr.VERSION}: not run "
                                         f"({e})")
                        continue
                    code, lines = g.run(gwr.remove_args(src, dst))
                    said = [ln for ln in lines if not _GWR_PATH_LINES.search(ln)]
                    if code != 0:
                        raise PixelError(f"gwr remove exited {code}: " + " | ".join(said))
                    out.steps.append(f"visible-mark removal by gwr {gwr.VERSION}: "
                                     + (" | ".join(said) or "(it printed nothing)"))
                elif step == "invisible":
                    args = gwr.synthid_args(src, dst, w.allow_model_download)
                    shown = " ".join({str(src): "<in>", str(dst): "<out>"}.get(a, a)
                                     for a in args)
                    if not self.apply:
                        out.steps.append(f"SynthID regeneration by gwr {gwr.VERSION} "
                                         f"(`{shown}`): not run in a dry run (lossy SDXL img2img, "
                                         "minutes per image)")
                        continue
                    g = gwr.Gwr(cache.root())
                    g.ensure(may_download=True)
                    code, lines = g.run(args)
                    said = [ln for ln in lines if not _GWR_PATH_LINES.search(ln)]
                    if code != 0 or not dst.exists():
                        raise PixelError(f"gwr `{shown}` exited {code}: " + " | ".join(said))
                    out.steps.append(f"regenerated with SDXL by gwr {gwr.VERSION} synthid "
                                     f"(`{shown}`; lossy; gwr has no SynthID detector, so "
                                     "nothing checked the result): " + " | ".join(said))
                else:  # metadata
                    new, actions = wr.strip(out.data)
                    _same_image_data(out.data, new)
                    out.steps.append(f"AI-metadata removal by {wr.UPSTREAM}: "
                                     + "; ".join(actions))
                    out.data = new
                    continue
                if dst.exists():
                    out.data = dst.read_bytes()
        return out

    # ---- checks ----

    def _check(self, before: bytes, after: bytes, fmt: str, size) -> None:
        if after == before:
            return
        if images.sniff(after) != fmt:
            raise PixelError(f"the pixel lane changed the format ({fmt} -> "
                             f"{images.sniff(after) or 'unknown'}); untouched")
        if size is None:
            return
        want = size
        if self.mode == "reencode" and self.cfg.reencode.max_side:
            m = self.cfg.reencode.max_side
            if max(size) > m:
                k = m / max(size)
                want = (max(1, round(size[0] * k)), max(1, round(size[1] * k)))
        got = reencode.decoded_size(after)
        if got != want:
            raise PixelError(f"size changed: {size[0]}x{size[1]} -> {got[0]}x{got[1]} "
                             f"(expected {want[0]}x{want[1]})")

    def _detect(self, out: Outcome, data: bytes, fmt: str | None, when: str) -> None:
        ran = False
        with tempfile.TemporaryDirectory(prefix="scrub-verify-") as tmp:
            p = Path(tmp) / f"image{_EXT.get(fmt or '', '.bin')}"
            p.write_bytes(data)
            ok, _info = raiw.available()
            if ok:
                d, said = raiw.identify(p)
                out.verify_raw[f"raiw identify {when}"] = d
                out.verify.append(f"verify, raiw identify {when}: {raiw.identify_line(d)}")
                out.verify += [f"    {raiw.NAME} said: {s}" for s in said]
                ran = True
            try:
                g = gwr.Gwr(cache.root())
                if g.installed():
                    code, lines = g.run(gwr.detect_args(p))
                    said = [ln for ln in lines if not _GWR_PATH_LINES.search(ln)]
                    out.verify_raw[f"gwr detect {when}"] = {"exit": code, "lines": said}
                    out.verify.append(f"verify, gwr detect {when}: " + " | ".join(said))
                    ran = True
            except gwr.GwrError as e:
                out.verify.append(f"verify, gwr detect {when}: not run ({e})")
        if not ran:
            out.verify.append(f"verify {when}: no local detector available (install scrub[wmr] "
                              "for raiw identify; `scrub cache fetch --apply` for gwr detect)")


def _frames_and_size(data: bytes, fmt: str):
    """(w, h) of a single-frame image; PixelSkip for an animation. None without Pillow (only
    the metadata backend can run then, and it never touches the pixels)."""
    try:
        from PIL import Image
    except ImportError:
        return None
    import io
    try:
        with Image.open(io.BytesIO(data)) as im:
            if getattr(im, "n_frames", 1) > 1:
                raise PixelSkip(f"animated {fmt.upper()}: the pixel lane handles one frame")
            return im.size
    except PixelSkip:
        raise
    except Exception as e:  # Pillow's decode errors are not one class
        raise PixelError(f"Pillow could not read it: {e}") from None


def _same_image_data(before: bytes, after: bytes) -> None:
    """The metadata backend must not touch the bytes that carry the pixels (scrub's own
    parsers decide what those are, not the backend's)."""
    fmt, mod = images._module(before)
    old, new = mod.parse(before), mod.parse(after)
    if images._essence(before, old) != images._essence(after, new):
        raise PixelError(f"{wr.UPSTREAM} changed the image data; untouched")
