"""Video and audio: ffmpeg stream copy into a temp file, verified before it replaces anything.

Contracts:
- Packets are never re-encoded: `-map 0 -c copy`, and verify() demands the same stream count,
  the same codecs, and the same per-stream packet hashes (`-f streamhash`) before and after.
- What is removed is container metadata: global and per-stream tags and chapters
  (`-map_metadata -1 -map_chapters -1`), plus whatever non-standard boxes the muxer does not
  rewrite (ISO-BMFF `uuid` XMP boxes, for instance). Codec-level strings inside the packets
  (e.g. the x264 settings SEI) stay: removing them would change the packets.
- ffmpeg is looked up on PATH (never the current directory, gitx.which), then in WSL. WSL is
  started with `-e`, which runs the program directly: `wsl.exe --` goes through a Linux shell,
  where a file name like `$(x).mp4` would be expanded (measured 2026-12-11).
- ffmpeg/ffprobe stdout and stderr can contain metadata values. They are parsed, never printed,
  except the last lines of stderr on a failure.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from scrub import gitx
from scrub.media.model import PRIVACY, PROVENANCE, Item, MediaError, Policy, Unsupported

WSL_DISTRO = "Ubuntu-24.04"  # ASSUMED: the distro this PC has; the spec names it
EXTENSIONS = {".mp4", ".mov", ".m4a", ".m4v", ".mkv", ".webm", ".mp3"}
C2PA_UUID = bytes.fromhex("d8fec3d61b0e483c92975828877ec481")
XMP_UUID = bytes.fromhex("be7acfcb97a942e89c71999491e3afac")
_ISO_BMFF = {".mp4", ".mov", ".m4a", ".m4v"}

# Tags ffmpeg itself writes back after `-map_metadata -1` with +bitexact (measured on 6.1.1:
# mp4/mov/m4a/mkv/webm/mp3). They come from the file type or muxer defaults, not a person.
_FORMAT_OK = {"major_brand", "minor_version", "compatible_brands"}
_STREAM_OK = {
    "language": {"und"},
    "handler_name": {"VideoHandler", "SoundHandler", "SubtitleHandler", "DataHandler",
                     "TimeCodeHandler", "MetadataHandler"},
    "vendor_id": {"[0][0][0][0]", "FFMP"},
}
_SEARCH_MIN = 8  # removed values at least this long are byte-searched in the output


class Tool:
    """How to start ffmpeg/ffprobe, and how to name a Windows path for them."""

    def __init__(self, prefix: list[str], ffmpeg: str, ffprobe: str, label: str, wsl: bool):
        self.prefix, self.ffmpeg, self.ffprobe = prefix, ffmpeg, ffprobe
        self.label, self.wsl = label, wsl
        self._dirs: dict[str, str] = {}

    def run(self, tool: str, args: list[str], timeout: int = 3600) -> str:
        exe = self.ffmpeg if tool == "ffmpeg" else self.ffprobe
        try:
            p = subprocess.run(self.prefix + [exe, *args], capture_output=True, timeout=timeout,
                               stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise MediaError(f"{tool} could not run: {e}") from None
        if p.returncode != 0:
            tail = p.stderr.decode("utf-8", "replace").strip().splitlines()[-2:]
            raise MediaError(f"{tool} failed (exit {p.returncode}): {' | '.join(tail)[:300]}")
        return p.stdout.decode("utf-8", "replace")

    def path(self, p: Path) -> str:
        p = Path(os.path.abspath(p))
        if not self.wsl:
            return str(p)
        parent = str(p.parent)
        if parent not in self._dirs:
            try:
                out = subprocess.run(self.prefix + ["wslpath", "-a", parent], capture_output=True,
                                     timeout=60, stdin=subprocess.DEVNULL)
            except (OSError, subprocess.TimeoutExpired) as e:
                raise MediaError(f"wslpath could not run: {e}") from None
            if out.returncode != 0 or not out.stdout.strip():
                raise MediaError(f"WSL cannot see the folder {parent}")
            self._dirs[parent] = out.stdout.decode("utf-8").strip().rstrip("/")
        return f"{self._dirs[parent]}/{p.name}"


_FOUND: dict[str, Tool | None] = {}


def find_ffmpeg() -> Tool | None:
    key = os.environ.get("PATH", "")
    if key in _FOUND:
        return _FOUND[key]
    tool = None
    ff, fp = gitx.which("ffmpeg"), gitx.which("ffprobe")
    wsl = gitx.which("wsl") if os.name == "nt" else None
    if ff and fp:
        tool = Tool([], ff, fp, "ffmpeg on PATH", wsl=False)
    elif wsl:
        prefix = [wsl, "-d", WSL_DISTRO, "-e"]
        try:
            ok = all(subprocess.run(prefix + [t, "-version"], capture_output=True, timeout=120,
                                    stdin=subprocess.DEVNULL).returncode == 0
                     for t in ("ffmpeg", "ffprobe"))
        except (OSError, subprocess.TimeoutExpired):
            ok = False
        if ok:
            tool = Tool(prefix, "ffmpeg", "ffprobe", f"ffmpeg in WSL {WSL_DISTRO}", wsl=True)
    _FOUND[key] = tool
    return tool


# ---- container boxes (pure Python; ffprobe does not show uuid boxes) ----

def top_level_boxes(path: Path) -> list[tuple[bytes, int, int, bytes]]:
    """(type, offset, size, first 16 payload bytes) of the top-level ISO-BMFF boxes."""
    out, size_total = [], path.stat().st_size
    with open(path, "rb") as f:
        at = 0
        while at + 8 <= size_total:
            f.seek(at)
            head = f.read(16)
            size, btype = struct.unpack(">I4s", head[:8])
            hdr = 8
            if size == 1:
                if len(head) < 16:
                    break
                size, hdr = struct.unpack(">Q", head[8:16])[0], 16
            elif size == 0:
                size = size_total - at
            if size < hdr or at + size > size_total:
                raise MediaError(f"damaged container: box {btype!r} at byte {at} runs past the end")
            f.seek(at + hdr)
            out.append((btype, at, size, f.read(16)))
            at += size
    return out


def container_items(path: Path) -> list[tuple[Item, bytes]]:
    """Metadata ffmpeg's stream copy drops that ffprobe can't see: uuid C2PA / XMP boxes."""
    if path.suffix.lower() not in _ISO_BMFF:
        return []
    found = []
    for btype, at, size, first in top_level_boxes(path):
        if btype != b"uuid":
            continue
        if first == C2PA_UUID:
            found.append((Item("C2PA/JUMBF", PROVENANCE, "uuid box"), b""))
        elif first == XMP_UUID:
            with open(path, "rb") as f:
                f.seek(at)
                body = f.read(min(size, 16 << 20))
            found.append((Item("XMP", PRIVACY, "uuid box"), body))
    return found


# ---- ffprobe ----

def probe(tool: Tool, path: Path) -> dict:
    out = tool.run("ffprobe", ["-v", "error", "-show_format", "-show_streams", "-show_chapters",
                               "-of", "json", tool.path(path)])
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        raise MediaError("ffprobe output is not JSON") from None


def _tags(info: dict) -> list[tuple[str, str, str]]:
    """(scope, key, value) of every format and stream tag."""
    out = [("format", k, str(v)) for k, v in (info.get("format", {}).get("tags") or {}).items()]
    for s in info.get("streams", []):
        out += [(f"stream {s.get('index')}", k, str(v)) for k, v in (s.get("tags") or {}).items()]
    return out


def _allowed(scope: str, key: str, value: str) -> bool:
    k = key.lower()
    if scope == "format":
        return k in _FORMAT_OK or (k == "encoder" and value == "Lavf")
    if k.startswith("duration"):  # Matroska writes the computed stream duration
        return True
    return value in _STREAM_OK.get(k, ())


def _streams(info: dict) -> list[tuple]:
    return [(s.get("index"), s.get("codec_type"), s.get("codec_name"))
            for s in info.get("streams", [])]


def streamhash(tool: Tool, path: Path) -> list[str]:
    return tool.run("ffmpeg", ["-v", "error", "-nostdin", "-i", tool.path(path), "-map", "0",
                               "-c", "copy", "-f", "streamhash", "-hash", "sha256", "-"]).split()


@dataclass
class Plan:
    removed: list[Item] = field(default_factory=list)
    values: list[bytes] = field(default_factory=list)  # removed tag values: searched, never shown
    streams: list[tuple] = field(default_factory=list)


def plan(tool: Tool, path: Path, extra: list[Item]) -> Plan:
    info = probe(tool, path)
    p = Plan(removed=list(extra), streams=_streams(info))
    if not p.streams:
        raise MediaError("ffprobe found no streams")
    for scope, key, value in _tags(info):
        if not _allowed(scope, key, value):
            p.removed.append(Item(key, PRIVACY, scope))
            raw = value.encode("utf-8")
            if len(raw) >= _SEARCH_MIN:
                p.values.append(raw)
    chapters = len(info.get("chapters") or [])
    if chapters:
        p.removed.append(Item("chapters", PRIVACY, f"{chapters}"))
    return p


def write_clean(tool: Tool, src: Path, dst: Path) -> None:
    tool.run("ffmpeg", ["-v", "error", "-nostdin", "-y", "-i", tool.path(src),
                        "-map", "0", "-map_metadata", "-1", "-map_chapters", "-1", "-c", "copy",
                        "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact",
                        tool.path(dst)])


def _contains_any(path: Path, needles: list[bytes]) -> bool:
    if not needles:
        return False
    overlap = max(len(n) for n in needles) - 1
    tail = b""
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            buf = tail + chunk
            if any(n in buf for n in needles):
                return True
            tail = buf[-overlap:] if overlap else b""
    return False


def check_written(tool: Tool, path: Path, p: Plan) -> list[str]:
    """Re-scan a written file: no tag outside the muxer defaults, no chapters, no removed
    value anywhere in its bytes, no uuid XMP/C2PA box when those were removed."""
    try:
        info = probe(tool, path)
    except MediaError as e:
        return [f"re-read failed: {e}"]
    problems = [f"tag {key} ({scope}) present after cleaning"
                for scope, key, value in _tags(info) if not _allowed(scope, key, value)]
    if info.get("chapters"):
        problems.append("chapters present after cleaning")
    if _streams(info) != p.streams:
        problems.append("stream count or codecs changed")
    if _contains_any(path, p.values):
        problems.append("a removed tag value is still in the file's bytes")
    try:
        left = {i.kind for i, _ in container_items(path)}
    except MediaError as e:
        return problems + [f"re-read failed: {e}"]
    problems += [f"{k} box survived" for k in sorted(left & {r.kind for r in p.removed})]
    return problems


def verify(tool: Tool, original: Path, written: Path, p: Plan) -> list[str]:
    problems = check_written(tool, written, p)
    try:
        if streamhash(tool, original) != streamhash(tool, written):
            problems.append("stream packets changed (streamhash differs)")
    except MediaError as e:
        problems.append(f"streamhash failed: {e}")
    return problems


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def provenance_gate(items: list[tuple[Item, bytes]], policy: Policy) -> list[Item]:
    """Container items to remove. Raises Unsupported when removing one would drop provenance
    the policy keeps (stream copy cannot carry a C2PA box or a lone DigitalSourceType over)."""
    out = []
    for item, body in items:
        if item.category == PROVENANCE and not policy.drops(PROVENANCE):
            raise Unsupported("C2PA manifest in the container: ffmpeg's stream copy would drop "
                              "it, and provenance = keep; left untouched")
        if item.kind == "XMP" and not policy.drops(PROVENANCE) and b"DigitalSourceType" in body:
            raise Unsupported("XMP DigitalSourceType in the container: stream copy would drop "
                              "it, and provenance = keep; left untouched")
        out.append(item)
    return out
