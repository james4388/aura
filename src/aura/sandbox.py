"""Where commands run.

``confined`` means the operating system itself keeps the command to its folder,
hides the rest of the home folder and cuts the internet unless allowed:

* macOS: Seatbelt (``sandbox-exec``), built in
* Linux: bubblewrap
* Windows, or anywhere else: Docker, when it is running

Without any of these a command runs unconfined, and the gate asks about each one.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path


@dataclass
class Ran:
    code: int
    output: str
    seconds: float
    timed_out: bool = False


#: Variables a command gets. Keys and tokens never go in.
_KEEP_ENV = ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TERM", "TZ", "SYSTEMROOT", "COMSPEC", "PATHEXT", "WINDIR", "TEMP", "TMP",
             "PROGRAMFILES", "PROGRAMDATA", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "SYSTEMDRIVE")


def clean_env(home: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k.upper() in _KEEP_ENV}
    env.update(HOME=home, USERPROFILE=home, PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1", NO_COLOR="1")
    return env


def _tool_folders() -> list[str]:
    """Folders in the home folder that hold programs, which a walled-in command may read: this Python's own and the usual version managers."""
    home, out = Path.home(), []
    for f in (sys.prefix, sys.base_prefix, home / ".local/share/uv", home / ".pyenv", home / ".nvm"):
        for p in (Path(f), Path(f).resolve()):
            if p.is_dir() and any(h in p.parents for h in (home, home.resolve())) and str(p) not in out:
                out.append(str(p))
    return out


def _works(cmd: list[str], timeout: float = 15) -> bool:
    try:
        return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


@lru_cache(maxsize=1)
def _docker() -> bool:
    """Docker is there, running, and runs Linux images (on Windows it can be set to Windows ones). Asked once, because its answer can take seconds."""
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(["docker", "info", "--format", "{{.OSType}}"], capture_output=True, text=True, timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0 and r.stdout.strip() == "linux"


class Sandbox:
    def __init__(self, workspace: Path, kind: str = "auto", image: str = "python:3.14-slim", *, seatbelt_bin: str = "sandbox-exec") -> None:
        self.workspace = workspace.resolve()
        self.image = image
        self._seatbelt = seatbelt_bin
        self._want = kind
        self._kind: str | None = None
        self._lock = threading.Lock()

    @property
    def kind(self) -> str:
        """seatbelt, bwrap, docker or none. Found out once, by trying it."""
        with self._lock:
            if self._kind is None:
                self._kind = self._detect()
            return self._kind

    @property
    def confined(self) -> bool:
        return self.kind != "none"

    def _detect(self) -> str:
        if self._want in ("none", "docker"):
            return self._want if self._want == "none" or _docker() else "none"
        if sys.platform == "darwin" and shutil.which(self._seatbelt) and _works([self._seatbelt, "-p", self.seatbelt_profile(False, "/tmp"), "/usr/bin/true"]):
            return "seatbelt"
        if sys.platform.startswith("linux") and shutil.which("bwrap") and _works(
                ["bwrap", "--ro-bind", "/", "/", "--unshare-net", "--dev", "/dev", "--proc", "/proc", "true"]):
            return "bwrap"
        if _docker():
            return "docker"
        return "none"

    # -- building the command line ------------------------------------------------

    def seatbelt_profile(self, network: bool, scratch: str) -> str:
        home = str(Path.home().resolve())
        allow_read = [str(self.workspace), scratch, *_tool_folders()]
        allow_write = [str(self.workspace), scratch, "/dev"]
        q = lambda p: '"' + p.replace("\\", "\\\\").replace('"', '\\"') + '"'       # noqa: E731
        lines = ["(version 1)", "(allow default)",
                 "(deny file-write*)", *(f"(allow file-write* (subpath {q(p)}))" for p in allow_write),
                 f"(deny file-read* (subpath {q(home)}))",
                 f"(allow file-read-metadata (subpath {q(home)}))",
                 *(f"(allow file-read* (subpath {q(p)}))" for p in allow_read),
                 # no driving or opening other apps (they would run outside the wall), no keychain
                 "(deny appleevent-send)", "(deny lsopen)", "(deny mach-lookup (global-name \"com.apple.coreservices.launchservicesd\"))", "(deny mach-lookup (global-name \"com.apple.SecurityServer\"))"]
        if not network:
            lines.append("(deny network*)")
        return "\n".join(lines)

    def wrap(self, argv: list[str], cwd: Path, network: bool, scratch: str) -> list[str]:
        k, ws = self.kind, str(self.workspace)
        if k == "seatbelt":
            return [self._seatbelt, "-p", self.seatbelt_profile(network, scratch), *argv]
        if k == "bwrap":
            home = str(Path.home())
            cmd = ["bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/run"]
            if home != "/":
                cmd += ["--tmpfs", home]
            for tools in _tool_folders():
                cmd += ["--ro-bind", tools, tools]
            cmd += ["--bind", ws, ws, "--bind", scratch, scratch, "--unshare-pid", "--unshare-ipc", "--die-with-parent",
                    "--new-session", "--chdir", str(cwd)]
            if not network:
                cmd.append("--unshare-net")
            elif os.path.exists("/run/systemd/resolve"):
                cmd += ["--ro-bind", "/run/systemd/resolve", "/run/systemd/resolve"]
            return cmd + ["--", *argv]
        if k == "docker":
            rel = cwd.relative_to(self.workspace).as_posix()
            cmd = ["docker", "run", "--rm", "-i", "-v", f"{ws}:/work", "-w", f"/work/{rel}".rstrip("/."),
                   "--memory", "2g", "--pids-limit", "256", "--security-opt", "no-new-privileges", "--cap-drop", "ALL"]
            if not network:
                cmd += ["--network", "none"]
            if hasattr(os, "getuid"):
                cmd += ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
            return cmd + [self.image, *argv]
        return argv

    def shell(self) -> list[str]:
        """The shell a command string goes to."""
        if self.kind == "docker" or sys.platform != "win32":
            return ["sh", "-c"] if self.kind == "docker" else ["bash", "-c"]
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command"]

    # -- running --------------------------------------------------------------------

    def run(self, command: str | list[str], cwd: Path | None = None, *, timeout: float = 120, network: bool = False,
            stop: threading.Event | None = None, limit: int = 200_000) -> Ran:
        cwd = (cwd or self.workspace).resolve()
        argv = [*self.shell(), command] if isinstance(command, str) else command
        scratch = tempfile.mkdtemp(prefix="aura-")
        started = time.monotonic()
        try:
            env = clean_env(scratch)
            env["TMPDIR"] = scratch
            kw: dict = {"start_new_session": True} if os.name == "posix" else {
                "creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)}
            try:
                p = subprocess.Popen(self.wrap(argv, cwd, network, os.path.realpath(scratch)), cwd=str(cwd), env=env,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
            except OSError as e:
                return Ran(127, f"couldn't start: {e}", 0.0)
            chunks: list[bytes] = []
            size = [0]

            def pump() -> None:
                while data := p.stdout.read1(65536):
                    if size[0] < limit * 4:
                        chunks.append(data)
                    size[0] += len(data)

            reader = threading.Thread(target=pump, daemon=True)
            reader.start()
            timed_out = False
            while p.poll() is None:
                if time.monotonic() - started > timeout or (stop is not None and stop.is_set()):
                    timed_out = True
                    _kill(p)
                    break
                time.sleep(0.02)
            p.wait(timeout=10)
            reader.join(timeout=2)
            text = b"".join(chunks).decode("utf-8", errors="replace").replace("\r\n", "\n")
            return Ran(p.returncode, text, time.monotonic() - started, timed_out)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)


def _kill(p: subprocess.Popen) -> None:
    try:
        if os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)
        else:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        p.kill()
