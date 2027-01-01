"""LibreOffice opens a finished file and saves it again, as in OSWorld's own test.

OSWorld's answers were saved by LibreOffice, which writes out what a file leaves
to its layout and works out the height of text boxes again. Next to them a file
that is just as right, but was never in LibreOffice, can look different. So a file
is right when it is right as it is, or once LibreOffice has saved it.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Callable

from ...container import start
from .docker import LABEL, Docker, docker
from .remote import HERE

PLACES = ("/Applications/LibreOffice.app/Contents/MacOS/soffice", r"C:\Program Files\LibreOffice\program\soffice.exe", "/usr/bin/soffice")


class Office:
    """A LibreOffice that only opens and saves: in a container, or the one on this computer."""

    def __init__(self, d: Docker | None, exe: str = "", image: str = "") -> None:
        self.docker, self.exe, self.id, self._lock = d, exe, "", threading.Lock()
        if d:
            self.id = d("run", "-d", "--init", "--label", f"{LABEL}={os.getpid()}", "--network", "none", "--memory", "2g", "--entrypoint", "sleep", image, "infinity", timeout=300).splitlines()[-1][:12]

    def save(self, f: Path) -> None:
        """Open this file and save it in the same place and the same format."""
        ext = f.suffix.lower()
        with self._lock, tempfile.TemporaryDirectory(prefix="aura-office-") as t:
            out = Path(t) / f"out{ext}"
            how = ["--headless", "--norestore", "--convert-to", ext[1:], "--outdir"]
            if self.docker:
                self.docker("exec", self.id, "rm", "-rf", "/tmp/in", "/tmp/out")
                self.docker("exec", self.id, "mkdir", "-p", "/tmp/in")
                self.docker("cp", str(f), f"{self.id}:/tmp/in/out{ext}")
                self.docker("exec", "-e", "HOME=/tmp", self.id, "soffice", *how, "/tmp/out", f"/tmp/in/out{ext}", timeout=180)
                self.docker("cp", f"{self.id}:/tmp/out/out{ext}", str(out))
            else:
                (Path(t) / "in").mkdir()
                shutil.copyfile(f, Path(t) / "in" / f"out{ext}")
                code, _, err, cut = start([self.exe, f"-env:UserInstallation={(Path(t) / 'profile').as_uri()}", *how, t, str(Path(t) / "in" / f"out{ext}")], timeout=180)
                if code or cut or not out.exists():
                    raise RuntimeError(f"LibreOffice couldn't save it: {err.decode('utf-8', errors='replace').strip()[-200:]}")
            f.write_bytes(out.read_bytes())

    def close(self) -> None:
        if self.docker and self.id:
            with contextlib.suppress(RuntimeError):
                self.docker("rm", "-f", "-v", self.id)
            self.id = ""


def ready(say: Callable[[str], None]) -> tuple[Office | None, Callable[[], None]]:
    """A LibreOffice, and what takes it away again. None where there is neither Docker nor LibreOffice."""
    try:
        d = docker()
    except RuntimeError:
        exe = next((p for p in (shutil.which("soffice"), *PLACES) if p and Path(p).exists()), "")
        if exe:
            say("Files are also scored after the LibreOffice on this computer has saved them, as in OSWorld's own test.")
            return Office(None, exe), lambda: None
        say("There is no Docker running here and no LibreOffice, so files are scored just as Aura saves them. OSWorld lets LibreOffice save them first, so some right ones will count as wrong, in PowerPoint above all.")
        return None, lambda: None
    from . import screen
    name = screen.image().replace("/desktop:", "/office:")
    new = not d.has("image", name)
    try:
        if new:
            say("Building a small machine with LibreOffice in it, about 1.5 GB, which saves each finished file once as in OSWorld's own test. This takes a few minutes the first time...")
            d.build(name, HERE, 3600, only="office")
        o = Office(d, image=name)
    except BaseException:
        if new:
            d.drop(name)
        raise

    def away() -> None:
        o.close()
        if new:
            d.drop(name)
    return o, away
