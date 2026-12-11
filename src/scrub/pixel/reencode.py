"""`[media] pixel = "reencode"`: decode, optional resize and noise, save again (Pillow).

Contract: the output has the same format as the input; the size changes only by `max_side`
(the aspect ratio is kept); the ICC profile is carried over unless the policy drops it, and
the orientation is carried over as a one-field EXIF. No other metadata is passed to the
encoder: scrub's own strip runs on the result anyway. GIF (palette, animation) and animated
PNG/WebP are not re-encoded (the caller reports that and still strips their metadata).
Pillow comes with scrub[wmr]; without it this is a clear error, never a silent skip.
"""

from __future__ import annotations

import io

from scrub.media.model import ICC, Policy
from scrub.pixel.settings import ReencodeConfig

SUPPORTED = ("jpeg", "png", "webp")


class PixelError(Exception):
    """The pixel step could not run or its result failed a check. The file is left untouched."""


def _pillow():
    try:
        import PIL
        from PIL import Image
    except ImportError:
        raise PixelError("re-encode needs Pillow: install scrub[wmr] (or pillow) into "
                         "scrub's environment") from None
    return Image, PIL.__version__


def describe(fmt: str, cfg: ReencodeConfig) -> str:
    _Image, ver = _pillow()
    q = "PNG (lossless)" if fmt == "png" else f"{fmt.upper()} quality {cfg.quality}"
    size = f"longest side {cfg.max_side} px at most" if cfg.max_side else "size kept"
    noise = f"noise sigma {cfg.noise:g}" if cfg.noise else "no noise"
    return f"re-encode by Pillow {ver}: {q}, {size}, {noise}"


def reencode(data: bytes, fmt: str, cfg: ReencodeConfig, policy: Policy) -> tuple[bytes, str]:
    Image, _ver = _pillow()
    with Image.open(io.BytesIO(data)) as im:
        if getattr(im, "n_frames", 1) > 1:
            raise PixelError(f"animated {fmt.upper()}: not re-encoded")
        icc = im.info.get("icc_profile")
        orientation = im.getexif().get(0x0112)
        im.load()
        out = im.copy()
    if cfg.max_side and max(out.size) > cfg.max_side:
        w, h = out.size
        k = cfg.max_side / max(w, h)
        out = out.resize((max(1, round(w * k)), max(1, round(h * k))), Image.LANCZOS)
    if cfg.noise:
        out = _add_noise(out, cfg.noise)
    kw: dict = {}
    if icc and not policy.drops(ICC):
        kw["icc_profile"] = icc
    if orientation and orientation != 1:
        e = Image.Exif()
        e[0x0112] = orientation
        kw["exif"] = e.tobytes()
    if fmt == "jpeg":
        if out.mode not in ("RGB", "L", "CMYK"):
            out = out.convert("RGB")
        kw.update(quality=cfg.quality, optimize=True)
    elif fmt == "webp":
        kw.update(quality=cfg.quality)
    else:
        kw.update(optimize=True)
    b = io.BytesIO()
    out.save(b, {"jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}[fmt], **kw)
    return b.getvalue(), describe(fmt, cfg)


def _add_noise(im, sigma: float):
    """Gaussian noise (Pillow's effect_noise, centred on 128) added to every colour band."""
    from PIL import Image, ImageChops
    mode = im.mode
    if mode not in ("RGB", "RGBA", "L", "LA"):
        im = im.convert("RGBA" if "A" in mode or "transparency" in im.info else "RGB")
        mode = im.mode
    bands = list(im.split())
    colour = bands[:-1] if mode in ("RGBA", "LA") else bands
    noisy = [ImageChops.add(b, Image.effect_noise(im.size, sigma), 1.0, -128) for b in colour]
    return Image.merge(mode, noisy + bands[len(colour):])


def decoded_size(data: bytes) -> tuple[int, int]:
    Image, _ver = _pillow()
    with Image.open(io.BytesIO(data)) as im:
        im.load()  # a full decode: a broken file fails here, not later
        return im.size
