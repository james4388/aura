"""The person's Docker, for tests that need a small Linux machine of their own.

It belongs to the person: only what was made here is ever touched, and it is
taken away again.
"""

from __future__ import annotations

import atexit
import contextlib
import json
import os
import platform
import subprocess
import tempfile
import threading
from functools import lru_cache
from pathlib import Path
from typing import Any

from ...container import beside, find, start
from ...low import alive

LABEL = "aura.lab.of"
BUILDER = "aura-lab"
_lock = threading.Lock()


class Docker:
    """The docker command of this computer, for making and taking away what a task needs."""

    def __init__(self, exe: str, info: dict[str, Any]) -> None:
        self.exe, self.cpus, self.memory = exe, int(info.get("NCPU") or 1), int(info.get("MemTotal") or 0) // 2**20
        self.arm = str(info.get("Architecture", platform.machine())).lower() in ("aarch64", "arm64")
        self._built = False

    def __call__(self, *args: str, timeout: float = 120, stop: threading.Event | None = None) -> str:
        code, out, err, cut = start([self.exe, *args], timeout=timeout, stop=stop)
        if code or cut:
            said = (err or out).decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"docker {args[0]} " + (f"took over {timeout / 60:.0f} minutes" if cut else "didn't work") + (f": {said[-500:]}" if said else ""))
        return out.decode("utf-8", errors="replace").strip()

    def drop(self, image: str) -> None:
        with contextlib.suppress(RuntimeError):
            self("image", "rm", image)

    def has(self, kind: str, name: str) -> bool:
        with contextlib.suppress(RuntimeError):
            self(kind, "inspect", name, timeout=60)
            return True
        return False

    # Building leaves layers behind that nobody can tell from the person's own. A builder apart keeps them together, and they go with it.
    def builder(self) -> None:
        with _lock:
            if self._built:
                return
            had = self.has("image", "moby/buildkit:buildx-stable-1")
            with tempfile.TemporaryDirectory(prefix="aura-terminal-") as t:
                f = Path(t) / "buildkitd.toml"
                f.write_text('[worker.oci]\n  gc = true\n  maxUsedSpace = "12GB"\n', encoding="utf-8")
                with contextlib.suppress(RuntimeError):
                    self("buildx", "rm", "-f", BUILDER)
                self("buildx", "create", "--name", BUILDER, "--driver", "docker-container", *_net_opts(), "--buildkitd-config", str(f), "--bootstrap", timeout=600)
            self._built = True
            atexit.register(self.tidy, had)

    def build(self, name: str, folder: Path, timeout: float = 1800, stop: threading.Event | None = None, only: str = "") -> None:
        self.builder()
        self("buildx", "build", "--builder", BUILDER, "--load", "--provenance=false", *(["--target", only] if only else []), "-t", name, str(folder), timeout=timeout, stop=stop)

    def tidy(self, had: bool = True) -> None:
        """Take away what was made here and is still there."""
        with contextlib.suppress(RuntimeError, OSError):
            for line in self("ps", "-a", "--filter", f"label={LABEL}", "--format", '{{.ID}} {{.Label "' + LABEL + '"}}').splitlines():
                i, _, pid = line.partition(" ")
                if not pid.isdigit() or int(pid) == os.getpid() or not alive(int(pid)):
                    self("rm", "-f", "-v", i)
        if self._built:
            self._built = False
            with contextlib.suppress(RuntimeError, OSError):
                self("buildx", "rm", "-f", BUILDER)
            if not had:
                with contextlib.suppress(RuntimeError, OSError):
                    self("image", "rm", "moby/buildkit:buildx-stable-1")


def _net_opts() -> list[str]:
    """A builder that has to go out through the same proxy as this computer."""
    return [x for k in ("http_proxy", "https_proxy", "no_proxy") if (v := os.environ.get(k) or os.environ.get(k.upper())) for x in ("--driver-opt", f'"env.{k}={v}"')]


@lru_cache(maxsize=1)
def docker() -> Docker:
    """The person's Docker, or a plain word on what is missing."""
    exe = find("docker")
    how = "This test needs Docker: each task runs in a small Linux machine of its own. "
    if not exe:
        raise RuntimeError(how + ("Rancher Desktop is here, but set to containerd. Choose dockerd (moby) under Preferences, Container Engine, and give the same line again. Your containerd containers stay, they only show again once you switch back."
                                  if find("nerdctl") else "There is no docker command on this computer. Open Rancher Desktop or Docker Desktop, wait until it has started, and give the same line again."))
    try:
        r = subprocess.run([exe, "info", "--format", "{{json .}}"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40, env=beside(exe), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        info = json.loads(r.stdout or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        info = {}
    if not info.get("ServerVersion"):
        nerd = find("nerdctl")
        if nerd and subprocess.run([nerd, "info"], capture_output=True, timeout=40, env=beside(nerd), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0:
            raise RuntimeError(how + "Rancher Desktop is running, but set to containerd. Choose dockerd (moby) under Preferences, Container Engine, and give the same line again. Your containerd containers stay, they only show again once you switch back.")
        raise RuntimeError(how + "Docker is on this computer but doesn't answer. Open Rancher Desktop or Docker Desktop, wait until it has started, and give the same line again.")
    if info.get("OSType") != "linux":
        raise RuntimeError(how + "Docker here is set to Windows containers. Switch it to Linux containers and give the same line again.")
    return Docker(exe, info)
