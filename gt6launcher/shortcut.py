"""Desktop shortcut that starts GT6 directly with the saved settings (Issue #57).

The shortcut runs the launcher's existing ``play`` command, so the game starts with the
current game, settings, patches, controllers and wheel set-up, without opening the
launcher window. Windows: a .lnk on the desktop. Linux: a .desktop file on the desktop
and in the applications menu.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys

from . import paths

NAME = "Gran Turismo 6"


def play_command() -> list[str]:
    """Command that starts the current game with the saved settings."""
    if os.environ.get("APPIMAGE"):
        return [os.path.abspath(os.environ["APPIMAGE"]), "play"]
    if getattr(sys, "frozen", False):
        return [os.path.abspath(sys.executable), "play"]
    return [sys.executable, "-m", "gt6launcher", "play"]


def desktop_dir() -> str:
    if paths.IS_WINDOWS:
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        # CSIDL_DESKTOPDIRECTORY: follows OneDrive / redirected desktops
        if ctypes.windll.shell32.SHGetFolderPathW(None, 0x0010, None, 0, buf) == 0 and buf.value:
            return buf.value
        return os.path.join(os.path.expanduser("~"), "Desktop")
    try:
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5).stdout.strip()
        if out and out != os.path.expanduser("~") and os.path.isdir(out):
            return out
    except (OSError, subprocess.SubprocessError):
        pass
    return os.path.join(os.path.expanduser("~"), "Desktop")


def _create_windows() -> str:
    cmd = play_command()
    target, args = cmd[0], subprocess.list2cmdline(cmd[1:])
    lnk = os.path.join(desktop_dir(), NAME + ".lnk")
    icon = os.path.abspath(sys.executable) if getattr(sys, "frozen", False) else target
    q = lambda s: s.replace("'", "''")  # noqa: E731 - PowerShell single-quoted string
    ps = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{q(lnk)}');"
          f"$s.TargetPath='{q(target)}';$s.Arguments='{q(args)}';"
          f"$s.WorkingDirectory='{q(os.path.dirname(target))}';$s.IconLocation='{q(icon)},0';"
          f"$s.Description='Start Gran Turismo 6 with the GT6 Launcher settings';$s.Save()")
    from .rpcs3 import _popen
    p = _popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
               creationflags=0x08000000, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    _, err = p.communicate(timeout=30)
    if p.returncode != 0 or not os.path.isfile(lnk):
        raise RuntimeError(f"Could not create the shortcut: {err.strip() or p.returncode}")
    return lnk


def _icon_file() -> str:
    """Persistent copy of the launcher icon (the AppImage's own files disappear when it exits)."""
    dst = os.path.join(paths.data_dir(), "gt6-launcher.png")
    try:
        shutil.copy2(paths.resource(os.path.join("img", "icon.png")), dst)
    except OSError:
        pass
    return dst


def _exec_arg(arg: str) -> str:
    """Quote one Exec argument per the Desktop Entry spec (double quotes; \\ " ` $ escaped,
    then backslashes doubled again because Exec is also a string value)."""
    arg = arg.replace("%", "%%")
    if not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`='):
        return arg
    inner = "".join("\\" + c if c in '"`$\\' else c for c in arg)
    return '"' + inner.replace("\\", "\\\\") + '"'


def _desktop_entry() -> str:
    exe = " ".join(_exec_arg(c) for c in play_command())
    return ("[Desktop Entry]\nType=Application\n"
            f"Name={NAME}\nComment=Start Gran Turismo 6 with the GT6 Launcher settings\n"
            f"Exec={exe}\nIcon={_icon_file()}\nTerminal=false\nCategories=Game;\n")


def _create_linux() -> str:
    text = _desktop_entry()
    desk = desktop_dir()
    os.makedirs(desk, exist_ok=True)
    out = os.path.join(desk, "gran-turismo-6.desktop")
    menu_dir = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "applications")
    for f in (out, os.path.join(menu_dir, "gran-turismo-6.desktop")):
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(f, 0o755)
    if shutil.which("gio"):  # GNOME/Nautilus only start desktop files marked as trusted
        subprocess.run(["gio", "set", out, "metadata::trusted", "true"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False)
    return out


def create() -> str:
    """Create the shortcut; returns its path."""
    return _create_windows() if paths.IS_WINDOWS else _create_linux()
