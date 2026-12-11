"""`scrub media [paths]`: find media files, clean them, verify the written file, report.

Order for every file written (CLAUDE.md rules 1, 4 and 6, applied to files):
  dry run unless --apply -> backup to <root>/.scrub/backup/<UTC>/<relative path> and check
  the copy -> temp file next to the original -> atomic os.replace -> re-read and verify ->
  on any problem, put the backup back and mark the file failed (exit 2).
With `[media] pixel` on, the pixel lane (scrub/pixel/pipeline.py) runs first, on images only;
the strip and every check below then apply to its output, and its own re-scan runs on the
written bytes. `scrub check` and the hooks call process() without a lane: pixels never change
there.
<root> is the git top level, or the current folder outside a repo. `.scrub/` ignores itself
with its own `.gitignore` (`*`), so no repo file is edited.
The report names fields, never their values.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from scrub import __version__, gitx
from scrub.config import Config
from scrub.media import images, video
from scrub.media.model import (ICC, ORIENTATION, PROVENANCE, Item, MediaError, Policy,
                               Unsupported)
from scrub.report import Report

C2PA_WARNING = ("editing a file with a C2PA manifest may invalidate the manifest (its hash "
                "binding covers the bytes scrub removed), even though the manifest is kept")


@dataclass
class FileResult:
    path: str
    kind: str = "image"  # image | video
    format: str = ""
    status: str = ""  # cleaned | would clean | clean | skipped | error | failed
    removed: list[Item] = field(default_factory=list)
    kept: list[Item] = field(default_factory=list)
    bytes_before: int = 0
    bytes_after: int | None = None
    verify: str = "not run"
    reason: str = ""
    pixel: object = None  # scrub.pixel.pipeline.Outcome when the lane ran on this file
    pixel_mode: str = ""

    def to_json(self, mode: str) -> dict:
        return {
            "path": self.path, "format": self.format, "mode": mode, "status": self.status,
            "removed": unique(i.kind for i in self.removed),
            "removed_detail": [_label(i) for i in self.removed],
            "kept": unique(i.kind for i in self.kept),
            "bytes_before": self.bytes_before, "bytes_after": self.bytes_after,
            "verify": self.verify, "reason": self.reason,
            **({"pixel": self.pixel.to_json(self.pixel_mode)} if self.pixel is not None else {}),
        }


def unique(xs) -> list[str]:
    out: list[str] = []
    for x in xs:
        if x not in out:
            out.append(x)
    return out


def _label(i: Item) -> str:
    return f"{i.kind} ({i.detail})" if i.detail else i.kind


# ---- finding files ----

def _rel(root: Path, path: Path) -> str | None:
    try:
        rel = os.path.relpath(path, root)
    except ValueError:  # another drive on Windows
        return None
    return None if rel == ".." or rel.startswith(".." + os.sep) else Path(rel).as_posix()


def _walk(root: Path, top: Path, in_repo: bool) -> list[Path]:
    if in_repo:  # tracked + untracked-but-not-ignored: what could be committed
        out = gitx.out(["ls-files", "-co", "--exclude-standard", "-z", "--", str(top)], root)
        return [root / p for p in out.split("\0") if p]
    found = []
    for d, dirs, files in os.walk(top):
        dirs[:] = sorted(x for x in dirs if x not in (".git", ".scrub"))
        found += [Path(d) / f for f in sorted(files)]
    return found


def discover(root: Path, targets: list[Path], cfg: Config, in_repo: bool):
    """[(absolute path, relative posix path or None if outside root, explicit?)]"""
    out, seen = [], set()
    for t in targets:
        t = Path(os.path.abspath(t))
        if t.is_dir():
            for f in _walk(root, t, in_repo):
                rel = _rel(root, f)
                if rel and not rel.startswith(".scrub/") and cfg.media.matches(rel) and f not in seen:
                    seen.add(f)
                    out.append((f, rel, False))
        elif t not in seen:
            seen.add(t)
            out.append((t, _rel(root, t), True))
    return out


# ---- writing ----

class Backup:
    def __init__(self, root: Path):
        self.root, self.dir = root, None

    def _open(self) -> Path:
        base = self.root / ".scrub"
        for p in (base, base / "backup"):
            if p.is_symlink():
                raise MediaError(f"{p} is a symlink; scrub writes backups only into a real folder")
        base.mkdir(exist_ok=True)
        try:  # "x": never write through an existing file or symlink
            with open(base / ".gitignore", "x", encoding="utf-8", newline="\n") as f:
                f.write("*\n")  # this folder ignores itself: backups are never committed
        except FileExistsError:
            pass
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        d, n = base / "backup" / stamp, 1
        while d.exists():
            n += 1
            d = base / "backup" / f"{stamp}-{n}"
        d.mkdir(parents=True)
        self.dir = d
        return d

    def save(self, path: Path, rel: str) -> Path:
        dst = (self.dir or self._open()) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dst)
        if video.sha256(dst) != video.sha256(path):
            raise MediaError("the backup copy does not match the original; nothing written")
        return dst


def temp_next_to(path: Path, suffix: str = "") -> Path:
    """A new, empty temp file in the same folder (so os.replace is atomic). mkstemp creates it
    with O_EXCL and a random name: a file or symlink planted in the repo under a predictable
    name can never be written through."""
    fd, name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=f".scrub-tmp{suffix}",
                                dir=path.parent)
    os.close(fd)
    return Path(name)


def _atomic_write(path: Path, data: bytes) -> None:
    tmp = temp_next_to(path)
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _restore(path: Path, saved: Path) -> None:
    _atomic_write(path, saved.read_bytes())


# ---- one file ----

def process_image(path: Path, rel: str, policy: Policy, apply: bool, backup: Backup | None,
                  data: bytes | None = None, lane=None) -> FileResult:
    r = FileResult(rel)
    data = path.read_bytes() if data is None else data
    r.bytes_before = len(data)
    original = data
    if lane is not None:
        from scrub.pixel import gwr, pipeline
        r.pixel_mode = lane.mode
        try:
            r.pixel = lane.run(data, policy)
        except pipeline.PixelRefuse as e:
            r.status, r.reason, r.format = "skipped", str(e), images.sniff(data) or ""
            return r
        except (pipeline.PixelError, gwr.GwrError, OSError) as e:
            r.status, r.format = "error", images.sniff(data) or ""
            r.reason = f"pixel lane: {e}; untouched"
            return r
        data = r.pixel.data  # what the strip below works on; `original` is what is on disk
    try:
        c = images.clean(data, policy)
    except Unsupported as e:
        r.status, r.reason, r.format = "skipped", str(e), images.sniff(data) or ""
        return r
    except MediaError as e:
        r.status, r.reason, r.format = "error", f"{e}; untouched", images.sniff(data) or ""
        return r
    r.format, r.removed, r.kept = c.format, c.removed, c.kept
    r.bytes_after = len(c.data)
    if not c.removed and c.data == original:
        problems = _after(lane, r, c.data)
        r.status, r.verify = ("clean", "nothing to remove") if not problems else (
            "error", "failed: " + "; ".join(problems))
        r.reason = "" if not problems else "the pixel lane's re-scan failed; untouched"
        return r
    if not apply:
        problems = images.verify(data, c.data, policy) + _after(lane, r, c.data)
        r.status = "would clean" if not problems else "error"
        r.verify = "ok (in memory)" if not problems else "failed: " + "; ".join(problems)
        r.reason = "" if not problems else "would fail verification; untouched"
        return r
    try:
        saved = backup.save(path, rel)
        _atomic_write(path, c.data)
    except (OSError, MediaError) as e:
        r.status, r.reason = "error", f"write failed: {e}"
        return r
    written = path.read_bytes()
    problems = images.verify(data, written, policy) + _after(lane, r, written)
    if problems:
        _restore(path, saved)
        r.status, r.verify = "failed", "failed: " + "; ".join(problems)
        r.reason = "; ".join(problems) + "; original restored from backup"
        r.bytes_after = r.bytes_before
        return r
    r.status, r.verify = "cleaned", "ok"
    return r


def _after(lane, r: FileResult, final: bytes) -> list[str]:
    """The pixel lane's re-scan (and --verify detectors) on the bytes that are kept."""
    if lane is None or r.pixel is None or r.pixel.skipped:
        if lane is not None and lane.verify and r.pixel is not None:
            lane._detect(r.pixel, final, images.sniff(final), "after")
        return []
    return lane.after(r.pixel, final)


def process_video(path: Path, rel: str, policy: Policy, apply: bool,
                  backup: Backup | None) -> FileResult:
    r = FileResult(rel, kind="video", format=path.suffix.lower().lstrip("."))
    r.bytes_before = path.stat().st_size
    tmp = None
    try:
        extra = video.provenance_gate(video.container_items(path), policy)
        tool = video.find_ffmpeg()
        if tool is None:
            r.status, r.reason = "skipped", "video: ffmpeg not available"
            return r
        plan = video.plan(tool, path, extra)
        r.removed = plan.removed
        if not plan.removed:
            r.status, r.verify, r.bytes_after = "clean", "nothing to remove", r.bytes_before
            return r
        if not apply:
            r.status = "would clean"
            return r
        tmp = temp_next_to(path, path.suffix)  # ffmpeg picks the muxer from the extension
        video.write_clean(tool, path, tmp)
        problems = video.verify(tool, path, tmp, plan)
        if problems:
            r.status, r.verify = "failed", "failed: " + "; ".join(problems)
            r.reason = "; ".join(problems) + "; the original was not replaced"
            return r
        digest = video.sha256(tmp)
        saved = backup.save(path, rel)
        shutil.copymode(path, tmp)
        os.replace(tmp, path)
        post = video.check_written(tool, path, plan)
        if video.sha256(path) != digest:
            post.append("the file changed during the replace")
        if post:
            _restore(path, saved)
            r.status, r.verify = "failed", "failed: " + "; ".join(post)
            r.reason = "; ".join(post) + "; original restored from backup"
            return r
        r.status, r.verify = "cleaned", "ok"  # streamhash equal, tags gone, bytes re-read
        r.bytes_after = path.stat().st_size
        return r
    except Unsupported as e:
        r.status, r.reason = "skipped", str(e)
        return r
    except (MediaError, OSError) as e:
        r.status, r.reason = "error", f"{e}; untouched"
        return r
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def process(path: Path, rel: str, policy: Policy, apply: bool, backup: Backup | None,
            lane=None) -> FileResult:
    if path.suffix.lower() in video.EXTENSIONS:
        return process_video(path, rel, policy, apply, backup)
    return process_image(path, rel, policy, apply, backup, lane=lane)


# ---- the command ----

def run_media(root: Path, cfg: Config, targets: list[Path], apply: bool,
              mode: str | None = None, verify: bool = False) -> tuple[int, dict, Report]:
    mode = mode or cfg.media.mode
    policy = Policy(mode, cfg.media.provenance)
    lane = None
    if cfg.media.pixel != "off":
        from scrub.pixel.pipeline import Lane
        lane = Lane(cfg, apply, verify)
    in_repo = gitx.toplevel(root) is not None
    backup = Backup(root) if apply else None
    results: list[FileResult] = []
    for path, rel, _explicit in discover(root, targets or [Path.cwd()], cfg, in_repo):
        shown = rel or str(path)
        if not path.exists():
            results.append(FileResult(shown, status="error", reason="no such file"))
        elif path.is_symlink():
            results.append(FileResult(shown, status="skipped", reason="symlink: not followed"))
        elif rel is None:
            results.append(FileResult(shown, status="skipped",
                                      reason=f"outside {root}; run scrub from a folder that "
                                             "contains it"))
        else:
            results.append(process(path, rel, policy, apply, backup, lane))
    code = 2 if any(r.status in ("error", "failed") for r in results) else 0
    data = {
        "scrub": __version__, "root": str(root), "config": cfg.source, "mode": mode,
        "provenance": cfg.media.provenance, "dry_run": not apply,
        "backup": str(backup.dir) if backup and backup.dir else None,
        "pixel": lane.summary() if lane else {"mode": "off"},
        "files": [r.to_json(mode) for r in results], "exit_code": code,
    }
    return code, data, _report(root, cfg, mode, policy, apply, results, backup, lane)


def _report(root, cfg, mode, policy, apply, results, backup, lane=None) -> Report:
    r = Report(f"scrub {__version__} media | {root.name} | mode {mode} | config: {cfg.source}",
               dry_run=not apply)
    if any(x.kind == "video" for x in results):
        tool = video.find_ffmpeg()
        r.lines.append(f"video: {tool.label}" if tool else "video: ffmpeg not available")
    if lane is not None:
        r.lines.append(lane.header())
    if policy.drops(PROVENANCE):
        r.lines.append(f"provenance = strip, reason: {cfg.media.provenance_reason}")
    elif cfg.media.provenance == "strip":
        r.lines.append("provenance = strip is ignored in privacy mode: provenance is kept")
    for x in results:
        size = f"{x.bytes_before} -> {x.bytes_after} bytes" if x.bytes_after is not None \
            else f"{x.bytes_before} bytes"
        r.lines.append(f"{x.path}  [{x.format or '?'}, {mode}] {x.status}: {size}; "
                       f"verify: {x.verify}")
        if x.removed:
            r.lines.append("    removed: " + "; ".join(_label(i) for i in x.removed))
        if x.kept:
            r.lines.append("    kept: " + ", ".join(unique(i.kind for i in x.kept)))
        if x.pixel is not None:
            done = apply and x.status in ("cleaned", "clean")
            r.lines += [f"        {s.strip()}" if s.startswith("  ") else
                        f"    pixel{'' if done else ', would run'}: {s}" for s in x.pixel.steps]
            if x.pixel.skipped:
                r.lines.append(f"    pixel lane skipped: {x.pixel.skipped}")
            r.lines += [f"    {s}" for s in x.pixel.rescan + x.pixel.verify]
        if x.reason:
            r.lines.append(f"    {x.reason}")
    c2pa = [x.path for x in results if any(i.kind == "C2PA/JUMBF" for i in x.kept)]
    if c2pa:
        r.lines.append(f"C2PA: {len(c2pa)} file(s) keep a C2PA manifest. Note: {C2PA_WARNING}.")
    if not results:
        r.lines.append("No media files matched.")

    done = [x for x in results if x.status in ("cleaned", "would clean")]
    counts: dict[str, int] = {}
    for x in done:
        for kind in unique(i.kind for i in x.removed):
            counts[kind] = counts.get(kind, 0) + 1
    r.changed = [(kind, f"{n} file{'s' if n != 1 else ''}") for kind, n in counts.items()]
    lane_done = [x for x in done if x.pixel is not None and x.pixel.steps and not x.pixel.skipped]
    if lane_done:
        n = len(lane_done)
        r.changed.append((f"pixel lane ({lane.mode})", f"{n} file{'s' if n != 1 else ''}"))
    kept: dict[str, int] = {}
    for x in results:
        for kind in unique(i.kind for i in x.kept):
            kept[kind] = kept.get(kind, 0) + 1
    why = {"ICC profile": "colour profile; privacy mode keeps it",
           "orientation": "kept as a one-field EXIF (rotation is never applied to pixels)",
           "C2PA/JUMBF": "provenance = keep",
           "DigitalSourceType": "provenance: kept as a one-property XMP"}
    for kind, n in kept.items():
        r.protected.append((kind, f"kept in {n} file{'s' if n != 1 else ''} ({why.get(kind, 'kept')})"))
    for x in results:
        if x.status in ("skipped", "error", "failed"):
            r.protected.append((x.path, f"{x.status.upper()}: {x.reason}"))
    clean = sum(1 for x in results if x.status == "clean")
    if clean:
        r.protected.append((f"{clean} file{'s' if clean != 1 else ''}", "already clean"))
    if apply and backup and backup.dir:
        r.undo = [f"Originals are in {backup.dir} (same relative paths). To undo, copy them back:",
                  f"  python -c \"import shutil; shutil.copytree(r'{backup.dir}', r'{root}', "
                  "dirs_exist_ok=True)\""]
    return r
