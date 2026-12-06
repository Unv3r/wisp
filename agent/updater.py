"""Self-update from GitHub Releases.

Wisp.exe is a complete single-file copy of the app, so updating is: ask GitHub
for the latest release, download its Wisp.exe, check it against the SHA-256
digest GitHub publishes for the asset, put it in place of the running exe and
restart. A running exe cannot be overwritten but can be renamed, so the old
copy steps aside as Wisp.old-<time>.exe and the next start deletes it.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from version import __version__

REPO = "Unv3r/wisp"
ASSET_NAME = "Wisp.exe"
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
CHECK_INTERVAL_HOURS = 20


@dataclass
class UpdateInfo:
    version: str
    page_url: str
    download_url: str
    size: int
    sha256: str


def parse_version(text: str) -> tuple[int, int, int] | None:
    parts = text.strip().lstrip("vV").split("-")[0].split(".")
    try:
        numbers = [int(p) for p in parts]
    except ValueError:
        return None
    if not 1 <= len(numbers) <= 3:
        return None
    return tuple(numbers + [0] * (3 - len(numbers)))  # type: ignore[return-value]


def current_version() -> tuple[int, int, int]:
    return parse_version(__version__) or (0, 0, 0)


def _request(url: str, accept: str | None = None) -> urllib.request.Request:
    headers = {"User-Agent": f"Wisp/{__version__}"}
    if accept:
        headers["Accept"] = accept
    return urllib.request.Request(url, headers=headers)


def check(timeout: float = 20) -> UpdateInfo | None:
    """Returns the latest release if it is newer than this copy, else None. Raises on network errors."""
    with urllib.request.urlopen(_request(API_LATEST, "application/vnd.github+json"), timeout=timeout) as resp:
        release = json.load(resp)

    latest = parse_version(str(release.get("tag_name", "")))
    if latest is None or latest <= current_version():
        return None

    for asset in release.get("assets", []):
        if asset.get("name") != ASSET_NAME:
            continue
        digest = str(asset.get("digest") or "")
        url = str(asset.get("browser_download_url") or "")
        # Only accept a file GitHub has a checksum for, served from this repository.
        if not digest.lower().startswith("sha256:") or not url.startswith(f"https://github.com/{REPO}/"):
            continue
        return UpdateInfo(
            version=".".join(map(str, latest)),
            page_url=str(release.get("html_url") or RELEASES_URL),
            download_url=url,
            size=int(asset.get("size") or 0),
            sha256=digest[7:].lower(),
        )
    return None


def due_for_check(last_check: float | None) -> bool:
    return last_check is None or time.time() - last_check >= CHECK_INTERVAL_HOURS * 3600


def cannot_self_update() -> str | None:
    """Why this copy cannot replace itself, or None if it can."""
    if not getattr(sys, "frozen", False):
        return "This copy runs from source code. Download the new version from GitHub instead."
    folder = Path(sys.executable).parent
    probe = folder / f".wisp-write-test-{os.getpid()}"
    try:
        probe.write_bytes(b"")
        probe.unlink()
    except OSError:
        return "Wisp's folder is not writable. Download the new version from GitHub instead."
    return None


def download(info: UpdateInfo, folder: Path, progress: Callable[[float], None] | None = None) -> Path:
    """Downloads the update and verifies its SHA-256. Returns the file. Raises on any failure."""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ASSET_NAME
    part = target.with_suffix(".part")
    digest = hashlib.sha256()
    with urllib.request.urlopen(_request(info.download_url), timeout=60) as resp, open(part, "wb") as out:
        total = int(resp.headers.get("Content-Length") or info.size or 0)
        done = 0
        while chunk := resp.read(1 << 16):
            out.write(chunk)
            digest.update(chunk)
            done += len(chunk)
            if progress and total:
                progress(done / total)

    if digest.hexdigest() != info.sha256:
        part.unlink(missing_ok=True)
        raise ValueError("The downloaded file failed verification (SHA-256 mismatch). Nothing was changed.")
    if target.exists():
        target.unlink()
    part.rename(target)
    return target


def apply_and_restart(downloaded: Path) -> None:
    """Puts the downloaded exe in place of this one and starts it. The caller must exit right after.

    Raises on failure, leaving the old exe where it was.
    """
    exe = Path(sys.executable)
    old = exe.with_name(f"Wisp.old-{time.strftime('%Y%m%d%H%M%S')}.exe")
    exe.rename(old)
    try:
        with open(downloaded, "rb") as src, open(exe, "wb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
    except OSError:
        exe.unlink(missing_ok=True)
        old.rename(exe)
        raise

    env = dict(os.environ)
    # Tell PyInstaller's bootloader that this is a fresh app, not a child of the one exiting.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    subprocess.Popen([str(exe), f"--wait={os.getpid()}", "--updated"], env=env, cwd=str(exe.parent),
                     close_fds=True, creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))


def wait_for_process(pid: int, timeout_ms: int = 15000) -> None:
    """Waits for the copy that started us (during an update) to exit."""
    if sys.platform != "win32":
        return
    import ctypes

    SYNCHRONIZE = 0x00100000
    handle = ctypes.windll.kernel32.OpenProcess(SYNCHRONIZE, False, pid)
    if handle:
        ctypes.windll.kernel32.WaitForSingleObject(handle, timeout_ms)
        ctypes.windll.kernel32.CloseHandle(handle)


def clean_up(update_folder: Path) -> None:
    """Deletes what a finished update left behind."""
    if getattr(sys, "frozen", False):
        for old in Path(sys.executable).parent.glob("Wisp.old-*.exe"):
            try:
                old.unlink()
            except OSError:
                pass  # still running somewhere; the next start will try again
    if update_folder.is_dir():
        for leftover in update_folder.iterdir():
            try:
                leftover.unlink()
            except OSError:
                pass
