"""gwr: froggeric/gemini-watermark-and-synthid-remover v1.17.1, the prebuilt release binary.

Contracts:
- Downloaded only by `scrub cache fetch --apply`, or by `scrub media --apply` when `[wmr]` uses
  it. Never in a dry run.
- Pinned in this file: the release asset's size and SHA256, and the SHA256 of every file in it
  (plus the one symlink of the Linux asset). The pins were computed by scrub's author from the
  assets downloaded on 2026-12-11; the asset digests equal the ones GitHub publishes for the
  release. They are not signed by upstream.
- Verified before every run: every pinned file is hashed again before the binary starts (once
  per process while the file's size and mtime are unchanged).
- Never a partial install: download to a temp dir inside the cache, check size and SHA256,
  extract there (no path may leave the folder), check every file, then one rename into place.
- The binary runs with HOME, USERPROFILE, XDG_CACHE_HOME, LOCALAPPDATA and APPDATA pointed at
  <cache>/gwr/home, so its own caches (and the SynthID models, if they are ever allowed) stay in
  scrub's cache. WMR_NO_UPDATE_CHECK=1 and --no-update-check: no update check on the network.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

VERSION = "1.17.1"
REPO_URL = "https://github.com/froggeric/gemini-watermark-and-synthid-remover"
_DL = f"{REPO_URL}/releases/download/v{VERSION}/"


class GwrError(Exception):
    """gwr is unavailable, unpinned, tampered with, or failed. The image is left untouched."""


class NotFetched(GwrError):
    """gwr is not in the cache and this run may not download it (a dry run)."""


@dataclass(frozen=True)
class Asset:
    platform: str
    name: str
    url: str
    size: int
    sha256: str
    top: str  # the folder inside the archive that holds the files
    exe: str
    files: dict = field(default_factory=dict)  # path inside `top` -> SHA256
    links: dict = field(default_factory=dict)  # symlink inside `top` -> its target


ASSETS = (
    Asset("windows-x86_64", "wmr-windows-x86_64.zip", _DL + "wmr-windows-x86_64.zip",
          68_994_770, "38c1bc3842565ba2e02ff844d7b86bf7d630ddd2d0ee161d11f4d4d244cff2cf",
          "wmr-windows-x86_64", "wmr.exe", {
              "wmr.exe": "02c26273a983728c3fa2e1cb94216de4ed9868655d365b9afede364215d2e554",
              "onnxruntime.dll":
                  "79df49bcbefb604c019785925daef859c0348280616364e28103d73d4152f6d7",
              "onnxruntime_providers_shared.dll":
                  "b8ecc1b05e21d1226dda18dd3cb70c7fff16713fcdcef050cacea83b8cbf315c",
              "migan_pipeline_v2.onnx":
                  "6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b",
          }),
    Asset("linux-x86_64", "wmr-linux-x86_64.tar.gz", _DL + "wmr-linux-x86_64.tar.gz",
          115_303_857, "fba8b93e7165169d7b4ba5f798f394455e7e6ed2a7d53e002e3f2e0dd67a97b7",
          "wmr-linux-x86_64", "wmr", {
              "wmr": "40f752f4fc3e8f4012f7741d8bd3f626506d3e62ff57c73b71a868062b91c9fa",
              "libonnxruntime.so.1.27.1":
                  "50e214fa23276cf2f3fb96d90d8e7ca9fc5ba29f42e298eccf3b23f7d8a81ae2",
              "migan_pipeline_v2.onnx":
                  "6f1f3530a1a2324b19752018ce756088b07973cda8d7d890034ace5c8a48c40b",
          }, {"libonnxruntime.so.1": "libonnxruntime.so.1.27.1"}),
)


def platform_key() -> str:
    machine = platform.machine().lower()
    arch = "x86_64" if machine in ("amd64", "x86_64") else machine
    osname = "windows" if sys.platform == "win32" else sys.platform
    return f"{osname}-{arch}"


def current_asset() -> Asset:
    key = platform_key()
    for a in ASSETS:
        if a.platform == key:
            return a
    raise GwrError(f"gwr {VERSION} is pinned for {', '.join(a.platform for a in ASSETS)}; "
                   f"this machine is {key}")


def _open_url(url: str):
    """The only network call in scrub. HTTPS only (GitHub redirects to its HTTPS CDN)."""
    if not url.startswith("https://"):
        raise GwrError(f"refusing a non-HTTPS download: {url}")
    resp = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "scrub"}),
                                  timeout=60)
    if not resp.geturl().startswith("https://"):
        raise GwrError(f"the download was redirected off HTTPS: {resp.geturl()}")
    return resp


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


_VERIFIED: dict[tuple[str, int, int], str] = {}  # (path, size, mtime_ns) -> sha256, per process


def _hash_cached(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _VERIFIED:
        _VERIFIED[key] = sha256_file(path)
    return _VERIFIED[key]


# ---- extraction (zip on Windows, tar.gz on Linux) ----

def _inside(dest: Path, name: str) -> Path:
    pure = PurePosixPath(name.replace("\\", "/"))
    if pure.is_absolute() or ".." in pure.parts or ":" in name:
        raise GwrError(f"archive member {name!r} would land outside the cache folder")
    target = (dest / Path(*pure.parts)).resolve()
    if not target.is_relative_to(dest.resolve()):
        raise GwrError(f"archive member {name!r} would land outside the cache folder")
    return target


def extract(archive: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                target = _inside(dest, info.filename)
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise GwrError(f"archive member {info.filename!r} is a symlink; not allowed")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, open(target, "xb") as out:
                    shutil.copyfileobj(src, out)
        return
    try:  # tarfile's "data" filter (PEP 706) refuses absolute paths and links leaving dest
        with tarfile.open(archive, "r:gz") as t:
            t.extractall(dest, filter="data")
    except (tarfile.TarError, OSError) as e:
        raise GwrError(f"unsafe or broken archive {archive.name}: {e}") from None


class Gwr:
    """gwr in one cache root: <root>/gwr/<VERSION>/<platform>/ holds the pinned files."""

    def __init__(self, root: Path, asset: Asset | None = None):
        self.root = Path(root)
        self.asset = asset or current_asset()
        self.dir = self.root / "gwr" / VERSION / self.asset.platform
        self.home = self.root / "gwr" / "home"

    def installed(self) -> bool:
        return self.dir.is_dir()

    def verify_files(self) -> list[str]:
        """Problems (empty: every pinned file is there and matches its pin)."""
        problems = []
        for rel, digest in self.asset.files.items():
            p = self.dir / rel
            if p.is_symlink() or not p.is_file():
                problems.append(f"{rel}: missing")
            elif _hash_cached(p) != digest:
                problems.append(f"{rel}: SHA256 does not match its pin")
        for rel, target in self.asset.links.items():
            p = self.dir / rel
            if not p.is_symlink() or os.readlink(p) != target:
                problems.append(f"{rel}: not the pinned symlink to {target}")
        return problems

    def executable(self) -> Path:
        if not self.installed():
            raise NotFetched(f"gwr {VERSION} is not in {self.dir}")
        problems = self.verify_files()
        if problems:
            raise GwrError(f"gwr in {self.dir} does not match its pin ({'; '.join(problems)}). "
                           "Run `scrub cache clear --apply`, then fetch it again.")
        return self.dir / self.asset.exe

    def fetch(self) -> str:
        """Download, check, extract, check, move into place. Returns what happened."""
        if self.installed():
            self.executable()  # raises if it was tampered with
            return f"gwr {VERSION} already in {self.dir}, verified"
        parent = self.dir.parent
        parent.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=".fetch-", dir=parent))
        try:
            archive = work / self.asset.name
            h, n = hashlib.sha256(), 0
            with _open_url(self.asset.url) as src, open(archive, "xb") as out:
                for chunk in iter(lambda: src.read(1 << 20), b""):
                    n += len(chunk)
                    if n > self.asset.size:
                        raise GwrError(f"{self.asset.name}: larger than its pinned "
                                       f"{self.asset.size} bytes; refused")
                    h.update(chunk)
                    out.write(chunk)
            if n != self.asset.size or h.hexdigest() != self.asset.sha256:
                raise GwrError(f"{self.asset.name}: {n} bytes, SHA256 {h.hexdigest()}; the pin "
                               f"is {self.asset.size} bytes, SHA256 {self.asset.sha256}. Refused.")
            extract(archive, work / "x")
            staged = work / "x" / self.asset.top
            probe = Gwr(self.root, self.asset)
            probe.dir = staged
            problems = probe.verify_files()
            if problems:
                raise GwrError(f"{self.asset.name}: " + "; ".join(problems))
            os.replace(staged, self.dir)
        finally:
            shutil.rmtree(work, ignore_errors=True)
        return f"downloaded {self.asset.name} ({self.asset.size:,} bytes), SHA256 verified, " \
               f"into {self.dir}"

    def ensure(self, may_download: bool) -> Path:
        if not self.installed():
            if not may_download:
                raise NotFetched(f"gwr {VERSION} is not in scrub's cache yet; --apply downloads "
                                 f"it ({self.asset.name}, {self.asset.size:,} bytes, pinned)")
            self.fetch()
        return self.executable()

    def run(self, args: list[str], timeout: int = 3600) -> tuple[int, list[str]]:
        exe = self.executable()  # verify before every run
        self.home.mkdir(parents=True, exist_ok=True)
        p = subprocess.run([str(exe), *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout,
                           env=child_env(self.root), cwd=str(self.home), check=False)
        lines = [ln for ln in (p.stdout + p.stderr).splitlines() if ln.strip()]
        return p.returncode, lines


def child_env(root: Path) -> dict:
    home = Path(root) / "gwr" / "home"
    env = dict(os.environ)
    env.update({
        "HOME": str(home), "USERPROFILE": str(home),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "APPDATA": str(home / "AppData" / "Roaming"),
        "WMR_NO_UPDATE_CHECK": "1", "WMR_NO_GUI": "1",
    })
    for var in ("WMR_REGEN_MODEL", "WMR_REGEN_VAE", "WMR_MIGAN_MODEL"):
        env.pop(var, None)  # gwr uses its own bundled files and scrub's cache, nothing else
    return env


_QUIET = ["--no-update-check", "--no-progress"]


def remove_args(src: Path, dst: Path) -> list[str]:
    # --keep-provenance: this step edits pixels only; metadata is the metadata backend's job.
    return ["remove", str(src), "-o", str(dst), "--keep-provenance", *_QUIET]


def synthid_args(src: Path, dst: Path, allow_model_download: bool) -> list[str]:
    args = ["synthid", str(src), "-o", str(dst), "--keep-provenance", *_QUIET]
    if not allow_model_download:
        args.append("--regen-no-download")  # never fetch the ~7.3 GB models unasked
    return args


def detect_args(src: Path) -> list[str]:
    return ["detect", str(src), *_QUIET]
