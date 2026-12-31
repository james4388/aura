"""Aura as a program with an icon of its own: in Applications on a Mac, in the Start menu on Windows.

What is made there is small: it only starts the Aura in this folder, so an
update needs no new one, and taking it away is dragging it to the bin.
"""

from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from importlib import resources
from pathlib import Path

from . import __version__

NAME = "Aura"
ID = "app.aura.desktop-agent"


def _icon(to: Path, kind: str) -> None:
    from PIL import Image
    with resources.as_file(resources.files("aura") / "app" / "icon.png") as f, Image.open(f) as im:
        if kind == "ICO":
            im.save(to, "ICO", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
        else:
            im.resize((1024, 1024), Image.Resampling.LANCZOS).save(to, "ICNS")


def mac(where: Path | None = None) -> Path:
    """Aura.app. It is put together beside its place and then swapped in, so a half-made one is never there."""
    folder = where or Path.home() / "Applications"
    app = folder / f"{NAME}.app"
    if app.exists() and not _ours(app):
        raise ValueError(f"there is another program called {NAME} in {folder}. Move or rename that one first")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder, prefix=".aura-") as t:
        new = Path(t) / f"{NAME}.app"
        (new / "Contents" / "MacOS").mkdir(parents=True)
        (new / "Contents" / "Resources").mkdir()
        run, own, py = new / "Contents" / "MacOS" / NAME, new / "Contents" / "MacOS" / f"{NAME} program", shlex.quote(sys.executable)
        # A copy of Python inside the program, told to be the one of this folder: then macOS calls it Aura, in the menu bar and where it asks you to allow something.
        copied = _python(own)
        run.write_text("#!/bin/bash\n# Made by: aura install\nexport LANG=en_US.UTF-8\nmkdir -p \"$HOME/.aura\"\nexec >> \"$HOME/.aura/aura.log\" 2>&1\n"
                       + (f"own=\"$(cd \"$(dirname \"$0\")\" && pwd)/{NAME} program\"\nif __PYVENV_LAUNCHER__={py} \"$own\" -c 'import aura'; then\n"
                          f"  __PYVENV_LAUNCHER__={py} exec \"$own\" -m aura bubble\nfi\n" if copied else "")
                       + f"exec {py} -m aura bubble\n", encoding="utf-8")
        run.chmod(0o755)
        _icon(new / "Contents" / "Resources" / "aura.icns", "ICNS")
        (new / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleName": NAME, "CFBundleDisplayName": NAME, "CFBundleIdentifier": ID, "CFBundleExecutable": NAME, "CFBundleIconFile": "aura", "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": __version__, "CFBundleVersion": __version__, "LSMinimumSystemVersion": "12.0", "LSUIElement": True, "NSHighResolutionCapable": True,
            "NSLocalNetworkUsageDescription": "Aura talks to the model server you connected, when that is another computer in your home.",
            "NSAppleEventsUsageDescription": "Aura works in your apps when you give it a job there."}))
        for what in ([own] if copied else []) + [new]:
            subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(what)], capture_output=True, timeout=60, check=False)  # signed as itself, so macOS remembers what you allowed it
        old = Path(t) / "old.app"
        if app.exists():
            app.rename(old)
        new.rename(app)
    subprocess.run(["/usr/bin/touch", str(app)], timeout=10, check=False)
    return app


def _python(to: Path) -> bool:
    """Copy the Python that runs this to ``to``. True if the copy works; without one, the program starts the other way."""
    base = Path(sys.base_prefix)
    inner = base / "Resources" / "Python.app" / "Contents" / "MacOS" / "Python"      # python.org's and Homebrew's; uv's is a plain file
    real = inner if inner.exists() else Path(os.path.realpath(getattr(sys, "_base_executable", sys.executable)))
    lib = real.parent.parent / "lib" / f"libpython{sys.version_info[0]}.{sys.version_info[1]}.dylib"
    try:
        shutil.copyfile(real, to)
        to.chmod(0o755)
        needs = subprocess.run(["/usr/bin/otool", "-L", str(to)], capture_output=True, text=True, timeout=30).stdout
        for line in needs.splitlines()[1:]:
            name = line.split(" (")[0].strip()
            if name.startswith(("@executable_path", "@rpath", "@loader_path")) and lib.exists():
                subprocess.run(["/usr/bin/install_name_tool", "-change", name, str(lib), str(to)], capture_output=True, timeout=30, check=False)
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(to)], capture_output=True, timeout=60, check=False)
        r = subprocess.run([str(to), "-c", "import aura, sys; print(sys.prefix)"], env={**os.environ, "__PYVENV_LAUNCHER__": sys.executable}, capture_output=True, text=True, timeout=60)
        if r.returncode == 0 and r.stdout.strip() == sys.prefix:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    to.unlink(missing_ok=True)
    return False


def _ours(app: Path) -> bool:
    try:
        return plistlib.loads((app / "Contents" / "Info.plist").read_bytes()).get("CFBundleIdentifier") == ID
    except (OSError, plistlib.InvalidFileException, ValueError):
        return False


def windows(where: Path | None = None) -> Path:
    """A shortcut in the Start menu, with Aura's icon and no console window."""
    from .config import home
    folder = where or Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    link, icon = folder / f"{NAME}.lnk", home() / "aura.ico"
    icon.parent.mkdir(parents=True, exist_ok=True)
    folder.mkdir(parents=True, exist_ok=True)
    _icon(icon, "ICO")
    py = Path(sys.executable).with_name("pythonw.exe")
    q = lambda s: "'" + str(s).replace("'", "''") + "'"                                                      # noqa: E731
    script = (f"$s=(New-Object -ComObject WScript.Shell).CreateShortcut({q(link)});$s.TargetPath={q(py if py.exists() else sys.executable)};$s.Arguments='-m aura bubble';"
              f"$s.WorkingDirectory={q(Path.home())};$s.IconLocation={q(f'{icon},0')};$s.Description='Aura works on this computer for you';$s.Save()")
    r = subprocess.run([shutil.which("powershell") or "powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True, text=True, timeout=60)
    if r.returncode or not link.exists():
        raise ValueError(f"Windows didn't make the shortcut: {r.stderr.strip()[:300]}")
    return link


def install() -> Path:
    if sys.platform == "darwin":
        return mac()
    if sys.platform == "win32":
        return windows()
    raise ValueError("this is for Mac and Windows. Here, use: aura app")


def remove() -> bool:
    """Take the icon away. Aura, its settings and its records stay."""
    if sys.platform == "darwin":
        app = Path.home() / "Applications" / f"{NAME}.app"
        if not _ours(app):
            return False
        shutil.rmtree(app)
        return True
    if sys.platform == "win32":
        link = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / f"{NAME}.lnk"
        there = link.exists()
        link.unlink(missing_ok=True)
        return there
    return False


__all__ = ["install", "mac", "remove", "windows"]
