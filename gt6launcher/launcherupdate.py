"""Update the launcher in place from a GitHub release (Issue #58).

Windows portable zip: the new zip is downloaded and unpacked into data\\launcher-update\\,
then a small PowerShell script waits for the launcher to exit, swaps in the new
GT6-Launcher.exe, _internal\\ and rpcs3\\ and starts the launcher again. The data\\ folder
(settings, game, updates, saves) is never touched.

Linux AppImage: the new AppImage is downloaded next to the running one and replaces it
(Linux allows replacing a running file), then the launcher restarts. The bundled RPCS3 is
refreshed on the next start, because find_rpcs3() re-copies it when it changed.

Every download is checked against the release's SHA256SUMS.txt before anything is replaced.
Source checkouts (python -m gt6launcher) are not updated: they keep the Download link.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile
from typing import Callable, Optional

from . import paths

WINDOWS_ASSET = "GT6-Launcher-win64.zip"
APPIMAGE_ASSET = "GT6-Launcher-x86_64.AppImage"
APPIMAGE_SDL2_ASSET = "GT6-Launcher-Ubuntu-SDL2-x86_64.AppImage"
SUMS_ASSET = "SHA256SUMS.txt"
# written by packaging/build_appimage.sh: the release asset name of this AppImage
ASSET_MARKER = os.path.join("usr", "share", "gt6-launcher", "package-asset")

ProgressFn = Callable[[str, int, int], None]


class UpdateError(RuntimeError):
    pass


def mode() -> Optional[str]:
    """'windows' (portable zip), 'appimage', or None when this install can't update itself."""
    if paths.IS_WINDOWS and getattr(sys, "frozen", False) and not os.environ.get("GT6L_HOME"):
        return "windows"
    if not paths.IS_WINDOWS and os.environ.get("APPIMAGE") and os.path.isfile(os.environ["APPIMAGE"]):
        return "appimage"
    return None


def asset_name() -> Optional[str]:
    """Release asset that matches this install."""
    m = mode()
    if m == "windows":
        return WINDOWS_ASSET
    if m == "appimage":
        appdir = os.environ.get("APPDIR")
        if appdir:
            try:
                with open(os.path.join(appdir, ASSET_MARKER), encoding="utf-8") as f:
                    name = f.read().strip()
                if name in (APPIMAGE_ASSET, APPIMAGE_SDL2_ASSET):
                    return name
            except OSError:
                pass
        # AppImages built before the marker existed: tell the two Linux builds apart by name
        base = os.path.basename(os.environ["APPIMAGE"]).lower()
        return APPIMAGE_SDL2_ASSET if "sdl2" in base or "ubuntu" in base else APPIMAGE_ASSET
    return None


def available(rel: Optional[dict]) -> bool:
    """True when this install can update itself to ``rel`` (asset and checksums published)."""
    name = asset_name()
    assets = (rel or {}).get("assets") or {}
    return bool(name and name in assets and SUMS_ASSET in assets)


def _get(url: str, timeout: float = 60) -> urllib.request.addinfourl:
    from . import __version__
    req = urllib.request.Request(url, headers={"User-Agent": f"GT6-Launcher/{__version__}"})
    return urllib.request.urlopen(req, timeout=timeout)


def _expected_sha256(sums_url: str, name: str) -> str:
    with _get(sums_url, 30) as r:
        text = r.read().decode("utf-8", "replace")
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == name and len(parts[0]) == 64:
            return parts[0].lower()
    raise UpdateError(f"{name} is not listed in {SUMS_ASSET}, so the download can't be verified.")


def _download(url: str, dest: str, size: int, progress: ProgressFn, cancel: threading.Event) -> None:
    part = dest + ".part"
    done = 0
    with _get(url) as r, open(part, "wb") as f:
        total = size or int(r.headers.get("Content-Length") or 0)
        while True:
            if cancel.is_set():
                raise UpdateError("Cancelled")
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            progress("Downloading launcher update", done, total)
    if size and done != size:
        raise UpdateError("The download was incomplete. Please try again.")
    os.replace(part, dest)


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(rel: dict, progress: ProgressFn, cancel: threading.Event) -> str:
    """Download and verify the update for this install. Returns the verified file."""
    name = asset_name()
    if not available(rel):
        raise UpdateError("This release has no update for this version of the launcher. "
                          "Use the Download link instead.")
    assets = rel["assets"]
    expected = _expected_sha256(assets[SUMS_ASSET]["url"], name)
    if mode() == "appimage":
        # same folder as the running AppImage, so the final rename stays on one file system
        work = os.path.dirname(os.path.abspath(os.environ["APPIMAGE"]))
        dest = os.path.join(work, f".{name}.update")
    else:
        work = os.path.join(paths.data_dir(), "launcher-update")
        os.makedirs(work, exist_ok=True)
        dest = os.path.join(work, name)
    if not os.access(work, os.W_OK):
        raise UpdateError(f"The launcher can't write to {work}. Move it to a folder you own, "
                          "or use the Download link.")
    _download(assets[name]["url"], dest, int(assets[name].get("size") or 0), progress, cancel)
    progress("Checking the download", 0, 0)
    if _sha256(dest) != expected:
        os.unlink(dest)
        raise UpdateError("The downloaded file doesn't match the release checksum. Please try again.")
    return dest


# ------------------------------------------------------------------ apply: Linux AppImage

def _apply_appimage(new_file: str) -> None:
    target = os.path.abspath(os.environ["APPIMAGE"])
    os.chmod(new_file, 0o755)
    os.replace(new_file, target)  # the running launcher keeps its already-mounted image


def restart() -> None:
    """Start the updated launcher. Call after saving settings, right before quitting.
    (On Windows the update script starts it once this process has exited.)"""
    if mode() != "appimage":
        return
    env = {k: v for k, v in os.environ.items()
           if k not in ("APPIMAGE", "APPDIR", "ARGV0", "OWD", "APPIMAGE_EXTRACT_AND_RUN")}
    subprocess.Popen([os.path.abspath(os.environ["APPIMAGE"])], env=env, start_new_session=True, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ------------------------------------------------------------------ apply: Windows portable zip

_PS1 = r"""
$ErrorActionPreference = 'Stop'
$app = '{app}'
$new = '{new}'
$stage = '{stage}'
$log = '{log}'
function Log($m) {{ Add-Content -LiteralPath $log -Value ("{{0:s}} {{1}}" -f (Get-Date), $m) }}
try {{
  Wait-Process -Id {pid} -Timeout 120 -ErrorAction SilentlyContinue
  Start-Sleep -Milliseconds 500
  Log "updating $app"
  $old = Join-Path $app '_internal.old'
  if (Test-Path -LiteralPath $old) {{ Remove-Item -LiteralPath $old -Recurse -Force }}
  Rename-Item -LiteralPath (Join-Path $app '_internal') '_internal.old'
  try {{
    Copy-Item -LiteralPath (Join-Path $new '_internal') -Destination $app -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $new 'GT6-Launcher.exe') -Destination $app -Force
  }} catch {{
    Log "copy failed, restoring: $_"
    if (Test-Path -LiteralPath (Join-Path $app '_internal')) {{ Remove-Item -LiteralPath (Join-Path $app '_internal') -Recurse -Force }}
    Rename-Item -LiteralPath $old '_internal'
    throw
  }}
  Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction SilentlyContinue
  if (Test-Path -LiteralPath (Join-Path $new 'rpcs3')) {{
    # overwrite the bundled emulator's files; anything else in rpcs3\ is kept
    & robocopy (Join-Path $new 'rpcs3') (Join-Path $app 'rpcs3') /E /R:3 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) {{ throw "robocopy rpcs3 failed ($LASTEXITCODE)" }}
  }}
  Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
  Log "done"
}} catch {{
  Log "failed: $_"
}}
if ({restart}) {{ Start-Process -FilePath (Join-Path $app 'GT6-Launcher.exe') -WorkingDirectory $app }}
"""


def _extract(zip_path: str, dest: str) -> None:
    """Unpack the release zip. Its names use backslashes (made on Windows); entries that would
    land outside ``dest`` are refused."""
    root = os.path.abspath(dest)
    with zipfile.ZipFile(zip_path) as z:
        for info in z.infolist():
            parts = [p for p in info.filename.replace("\\", "/").split("/") if p]
            if not parts or any(p == ".." for p in parts) or ":" in parts[0]:
                if parts:
                    raise UpdateError(f"Unsafe path in the update package: {info.filename}")
                continue
            out = os.path.join(root, *parts)
            if info.filename.endswith(("/", "\\")):
                os.makedirs(out, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with z.open(info) as src, open(out, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)


def _apply_windows(zip_path: str, progress: ProgressFn, restart: bool = True) -> str:
    app = os.path.dirname(os.path.abspath(sys.executable))
    work = os.path.dirname(zip_path)
    staging = os.path.join(work, "new")
    shutil.rmtree(staging, ignore_errors=True)
    progress("Unpacking launcher update", 0, 0)
    _extract(zip_path, staging)
    root = os.path.join(staging, "GT6-Launcher")
    if not os.path.isfile(os.path.join(root, "GT6-Launcher.exe")) or not os.path.isdir(os.path.join(root, "_internal")):
        raise UpdateError("The update package doesn't look like a GT6 Launcher release.")
    os.unlink(zip_path)
    script = os.path.join(work, "apply-update.ps1")
    q = lambda p: p.replace("'", "''")  # noqa: E731 - PowerShell single-quoted string
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(_PS1.format(app=q(app), new=q(root), stage=q(staging), log=q(os.path.join(work, "update.log")), pid=os.getpid(),
                         restart="$true" if restart else "$false"))
    from .rpcs3 import _popen  # keeps the launcher's DLL directory out of the child
    flags = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED_PROCESS | NEW_PROCESS_GROUP | NO_WINDOW
    _popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
            "-File", script], creationflags=flags, close_fds=True,
           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return script


def apply(new_file: str, progress: ProgressFn) -> None:
    """Install the verified update. The caller saves settings, calls restart() and quits."""
    if mode() == "appimage":
        _apply_appimage(new_file)
    elif mode() == "windows":
        _apply_windows(new_file, progress)
    else:
        raise UpdateError("This launcher can't update itself. Use the Download link.")
