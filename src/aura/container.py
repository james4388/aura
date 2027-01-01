"""Work that is done on another computer than this one: in a container, for now.

Everything else stays as it is. Only the tools that touch a computer are handed
over to the other one, and the model is told where it is.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .sandbox import Ran
from .tools import files, shell
from .tools.base import Out, Tool, ToolError, i, s

if TYPE_CHECKING:
    from .loop import Run

MOST = 50_000_000                  # bytes of one file that are brought over to look at
#: Tools that touch no computer, and stay.
KEPT = {"add_tasks", "set_task"}
_HIDE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def find(name: str) -> str:
    """Where a program is, also when this was started without the person's own settings for where to look."""
    return shutil.which(name) or next((str(p) for p in (Path.home() / ".rd/bin" / name, Path("/usr/local/bin") / name, Path("/opt/homebrew/bin") / name,
                                                        Path("/Applications/Docker.app/Contents/Resources/bin") / name) if p.is_file()), "")


def beside(exe: str) -> dict[str, str]:
    """This program's settings, with the folder of ``exe`` among those where programs are looked for: docker calls others that lie next to it."""
    return {**os.environ, "PATH": os.pathsep.join(x for x in (os.environ.get("PATH", ""), os.path.dirname(exe)) if x)}


def start(argv: list[str], *, timeout: float, feed: bytes | None = None, stop: threading.Event | None = None, limit: int = MOST) -> tuple[int, bytes, bytes, bool]:
    """Run a program to its end: its code, what it wrote, what it complained about, and whether it was cut off."""
    p = subprocess.Popen(argv, stdin=subprocess.PIPE if feed is not None else subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_HIDE, env=beside(argv[0]))
    got: list[list[bytes]] = [[], []]

    def pump(k: int, pipe: Any) -> None:
        size = 0
        while data := pipe.read1(65536):
            if size < limit:
                got[k].append(data)
            size += len(data)

    def give() -> None:
        with contextlib.suppress(OSError):
            p.stdin.write(feed)
            p.stdin.close()

    threads = [threading.Thread(target=pump, args=(0, p.stdout), daemon=True), threading.Thread(target=pump, args=(1, p.stderr), daemon=True),
               *([threading.Thread(target=give, daemon=True)] if feed is not None else [])]
    for t in threads:
        t.start()
    end, cut = time.monotonic() + timeout, False
    while p.poll() is None:
        if time.monotonic() > end or stop is not None and stop.is_set():
            cut = True
            p.kill()
            break
        time.sleep(0.02)
    p.wait()
    for t in threads:
        t.join(timeout=3)
    return p.returncode, b"".join(got[0]), b"".join(got[1]), cut


class Container:
    """A running Linux container, worked in through ``docker exec``. Nothing of this computer is in it."""

    def __init__(self, docker: str, name: str, folder: str = "/", about: str = "") -> None:
        self.docker, self.name, self.folder, self.about = docker, name, folder or "/", about
        self._own: dict[str, str] = {}             # where a file is kept here -> where it is there

    # -- what a model is told ---------------------------------------------------------------------

    @property
    def note(self) -> str:
        return (f"Where you work\n- A Linux container{f' ({self.about})' if self.about else ''}, not the person's own computer. Your folder is {self.folder}, and paths you give are taken from there. You are root, and it has internet.\n"
                "- Every command starts a new shell in your folder: settings and cd don't carry over to the next one, files and programs left running do. Nobody can type into a command, so give it everything it would ask for. "
                "To leave a program running, start it with nohup, its output in a file, and & behind it.\n"
                "- Nobody is there to answer questions. Decide for yourself, and go on until the work is done and you have tried it.")

    def tools(self, run: "Run", had: dict[str, Tool]) -> dict[str, Tool]:
        """The same tools for files, and one for commands, all at work over there."""
        mine = {t.name: t for t in (files.TOOLS if "open-files" not in run.without else files.OLD_TOOLS)}
        out = [Tool("run_command", "Run a shell command (bash) in the container. What it prints comes back.",
                    {"command": s("The command, or several lines of them"), "seconds": i("Stop it after this long, default 120, at most 1800")},
                    self._command, ["command"], risk=lambda r, a: ("Run a command in the container", {"command"}, a.get("command") or "")),
               *(replace(mine[n], fn=self._with(mine[n].fn, writes), risk=None, reads=False) for n, writes in (("read_file", False), ("ask_table", False), ("write_file", True), ("edit_file", True)) if n in mine),
               *(t for n, t in had.items() if n in KEPT)]
        return {t.name: t for t in out}

    # -- doing it -----------------------------------------------------------------------------------

    def run(self, command: str, seconds: float = 120, *, stop: threading.Event | None = None, limit: int = 200_000, folder: str = "") -> Ran:
        """A command there. Its output goes through a file, so that a program it leaves running doesn't hold up the answer."""
        t0 = time.monotonic()
        code, out, err, cut = start([self.docker, "exec", "-w", folder or self.folder, self.name, "bash", "-c",
                                     'f=$(mktemp); timeout -k 5 "$1" bash -c "$2" >"$f" 2>&1 </dev/null; c=$?; head -c "$3" "$f"; rm -f "$f"; exit $c', "aura", str(int(seconds)), command, str(limit)],
                                    timeout=seconds + 30, stop=stop)
        took = time.monotonic() - t0
        text = out.decode("utf-8", errors="replace")
        if not out and code in (125, 126, 127, 1) and b"rror" in err:
            raise ToolError(f"the container didn't take the command: {err.decode('utf-8', errors='replace').strip()[:400]}")
        return Ran(code, text, took, cut or code in (124, 137) and took >= seconds)

    def sh(self, script: str, *args: str, feed: bytes | None = None, timeout: float = 120) -> bytes:
        """A small script of Aura's own there. ToolError with its complaint when it fails."""
        code, out, err, cut = start([self.docker, "exec", *(["-i"] if feed is not None else []), "-w", self.folder, self.name, "sh", "-c", script, "aura", *args], timeout=timeout, feed=feed)
        if code or cut:
            raise ToolError((err or out).decode("utf-8", errors="replace").strip()[-400:] or "the container didn't answer")
        return out

    def _command(self, run: "Run", command: str, seconds: int = 120) -> str:
        r = self.run(command, max(1, min(int(seconds), 1800)), stop=run.stop_event)
        return shell.finish(run, r, int(seconds), walled=False)

    def _here(self, run: "Run", path: str) -> tuple[Path, str]:
        """Where a file of the container is kept on this computer while it is looked at, and its full name there."""
        there = path if path.startswith("/") else f"{self.folder.rstrip('/')}/{path}"
        there = "/" + "/".join(self._flat(there))
        bad = '<>:"|?*\\' if sys.platform == "win32" else ""
        p = run.folder / "container" / Path(*("".join("_" if c in bad else c for c in x) for x in there.split("/") if x) or ".")
        self._own[str(p)] = there
        return p, there

    @staticmethod
    def _flat(path: str) -> list[str]:
        out: list[str] = []
        for x in path.split("/"):
            if x == "..":
                out[-1:] = []
            elif x not in ("", "."):
                out.append(x)
        return out

    def _bring(self, p: Path, there: str) -> str:
        """Make the copy here the same as the file there: "file", "folder", or "" when there is none. An unchanged one is left alone, so that it still counts as read."""
        kind = self.sh('if [ -d "$1" ]; then echo folder; elif [ -e "$1" ]; then echo "file $(stat -L -c %s "$1")"; fi', there).decode().split()
        if kind[:1] == ["file"]:
            if int(kind[1]) > MOST:
                raise ToolError(f"{there} has {int(kind[1]):,} bytes, too many to open. Look at parts of it with a command")
            data = self.sh('cat "$1"', there)
            if not p.is_file() or p.read_bytes() != data:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
        elif p.is_file():
            p.unlink()
        return kind[0] if kind else ""

    def _with(self, fn: Callable[..., Any], writes: bool) -> Callable[..., Any]:
        def over_there(run: "Run", path: str, **a: Any) -> Any:
            p, there = self._here(run, path)
            kind = self._bring(p, there)
            if kind == "folder":
                if writes:
                    raise ToolError(f"{there} is a folder")
                return self.sh('ls -la "$1"', there).decode("utf-8", errors="replace")
            if not kind and not writes:
                raise ToolError(f"there is no file {there}")
            own = lambda t: t.replace(str(p), there).replace(p.relative_to(run.folder).as_posix(), there).replace(str(p.relative_to(run.folder)), there)      # noqa: E731
            try:
                r = fn(run, str(p), **a)
            except ToolError as e:
                raise ToolError(own(str(e))) from None
            if writes:
                self.sh('mkdir -p "$(dirname "$1")" && cat > "$1"', there, feed=p.read_bytes())
            return replace(r, text=own(r.text)) if isinstance(r, Out) else own(r)
        return over_there

    def refresh(self, run: "Run") -> None:
        """Bring over what files hold now, for a second look: commands may have changed them since."""
        for p in dict.fromkeys(run.touched[-20:]):
            if (there := self._own.get(str(p))):
                with contextlib.suppress(ToolError, OSError):
                    self._bring(p, there)

    def put(self, folder: Path, to: str) -> None:
        """Copy a folder of this computer into the container."""
        code, _, err, cut = start([self.docker, "cp", f"{folder}/.", f"{self.name}:{to}"], timeout=300)
        if code or cut:
            raise RuntimeError(f"couldn't copy into the container: {err.decode('utf-8', errors='replace').strip()[:300]}")
