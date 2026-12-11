"""`scrub cache list | fetch | clear`: scrub's own download cache.

Contract: everything scrub downloads lives under one root, `~/.scrub/cache` (or
$SCRUB_CACHE_DIR, used by the tests). `fetch` and `clear` are dry runs until --apply
(CLAUDE.md rule 1). `clear` deletes only inside the root and never follows a symlink.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from scrub import __version__
from scrub.pixel import gwr
from scrub.report import Report


def root() -> Path:
    env = os.environ.get("SCRUB_CACHE_DIR")
    return Path(env) if env else Path.home() / ".scrub" / "cache"


def _size(p: Path) -> int:
    if p.is_symlink() or p.is_file():
        return p.lstat().st_size
    return sum(f.lstat().st_size for f in p.rglob("*") if f.is_symlink() or f.is_file())


def _mb(n: int) -> str:
    return f"{n:,} bytes ({n / 1e6:.1f} MB)"


def _entries(base: Path) -> list[tuple[str, Path, str]]:
    """(label, path, status) for everything in the cache."""
    out = []
    pinned = {a.platform: a for a in gwr.ASSETS}
    try:  # the asset fetch uses for this machine (the same seam)
        a = gwr.current_asset()
        pinned[a.platform] = a
    except gwr.GwrError:
        pass
    gdir = base / "gwr"
    for vdir in sorted(gdir.iterdir()) if gdir.is_dir() else []:
        if vdir.name == "home":
            out.append(("gwr/home", vdir, "gwr's own cache folder (its models, only if "
                        "allow_model_download = true ever ran)"))
            continue
        for pdir in sorted(vdir.iterdir()) if vdir.is_dir() else []:
            label = f"gwr/{vdir.name}/{pdir.name}"
            if pdir.name.startswith(".fetch-"):
                out.append((label, pdir, "an interrupted download (safe to clear)"))
            elif vdir.name != gwr.VERSION or pdir.name not in pinned:
                out.append((label, pdir, "not pinned by this scrub (never run)"))
            else:
                g = gwr.Gwr(base, pinned[pdir.name])
                problems = g.verify_files()
                out.append((label, pdir, "verified (every file matches its SHA256 pin)"
                            if not problems else "MISMATCH: " + "; ".join(problems)))
    for p in sorted(base.iterdir()) if base.is_dir() else []:
        if p.name != "gwr":
            out.append((p.name, p, "unknown to this scrub"))
    return out


def run_cache(action: str, apply: bool) -> tuple[int, Report]:
    base = root()
    r = Report(f"scrub {__version__} cache {action} | {base}",
               dry_run=not apply and action in ("fetch", "clear"))
    if base.is_symlink():
        r.lines.append(f"{base} is a symlink; scrub uses only a real folder for its cache")
        return 2, r
    if action == "list":
        entries = _entries(base)
        for label, p, status in entries:
            r.lines.append(f"{label}  {_mb(_size(p))}  {status}")
        if not entries:
            r.lines.append("The cache is empty.")
        r.protected.append(("cache", "list only reads; nothing changes"))
        bad = any(s.startswith("MISMATCH") for _, _, s in entries)
        return (1 if bad else 0), r
    if action == "fetch":
        try:
            g = gwr.Gwr(base)
            a = g.asset
            if not apply:
                state = "already there" if g.installed() else "would download"
                r.lines.append(f"gwr {gwr.VERSION} for {a.platform}: {state}: {a.url} "
                               f"({a.size:,} bytes, SHA256 {a.sha256})")
                if not g.installed():
                    r.changed.append((f"gwr {gwr.VERSION} {a.platform}", "1 download"))
                return 0, r
            done = g.fetch()
        except gwr.GwrError as e:
            r.lines.append(f"gwr: {e}")
            r.protected.append(("gwr", "nothing installed; the cache holds no partial file"))
            return 2, r
        r.lines.append(done)
        r.changed.append((f"gwr {gwr.VERSION} {a.platform}",
                          "downloaded" if done.startswith("downloaded") else "0 (already there)"))
        r.protected.append(("models", "the SynthID models are never fetched here; only a "
                            "`scrub media` run with [wmr] allow_model_download = true fetches them"))
        r.undo.append("scrub cache clear --apply")
        return 0, r
    # clear
    entries = [p for p in sorted(base.iterdir())] if base.is_dir() else []
    for p in entries:
        r.changed.append((p.name, _mb(_size(p))))
        if apply:
            if p.is_symlink() or p.is_file():
                p.unlink()
            else:
                shutil.rmtree(p)
    if not entries:
        r.lines.append("The cache is empty.")
    r.protected.append(("outside the cache", f"only {base} is cleared"))
    if apply and entries:
        r.undo.append("Nothing restores a cleared cache: `scrub cache fetch --apply` downloads "
                      "gwr again (pinned and verified). Models come back only through a run "
                      "with allow_model_download = true.")
    return 0, r
