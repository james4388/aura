"""The screen of a container, for Aura's desktop tools: what Aura does to a desktop happens over there, not on this computer's."""

from __future__ import annotations

import base64
import builtins
import io
import json
import queue
import subprocess
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ...container import beside
from ...desktop.model import Action, Bounds, Node, Role, State, WindowInfo
from ...desktop.system import System

if TYPE_CHECKING:
    from PIL.Image import Image

HERE = Path(__file__).parent / "box"
LATE = 60.0                        # seconds an answer may take


class Remote(System):
    """Aura's Linux hands inside a container, led from here over one pipe."""

    name = "linux"

    def __init__(self, docker: str, box: str) -> None:
        self.argv = [docker, "exec", "-i", "-u", "user", "-w", "/home/user", box, "/usr/bin/python3", "-I", "/opt/aura/hand.py"]
        self._p: subprocess.Popen[bytes] | None = None
        self._said: queue.Queue[bytes] = queue.Queue()
        self._lock = threading.RLock()

    def _ask(self, what: str, *a: Any) -> Any:
        with self._lock:
            if self._p is None or self._p.poll() is not None:
                self._p = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=beside(self.argv[0]), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                self._said = queue.Queue()
                threading.Thread(target=self._listen, args=(self._p, self._said), daemon=True).start()
            try:
                self._p.stdin.write(json.dumps({"do": what, "with": a}).encode() + b"\n")
                self._p.stdin.flush()
                line = self._said.get(timeout=LATE)
            except (OSError, queue.Empty):
                line = b""
            if not line:                         # what comes later would be taken for the answer to the next question
                self.close()
                raise RuntimeError("the desktop didn't answer")
        got = json.loads(line)
        if "error" in got:
            kind = getattr(builtins, got["error"], RuntimeError) if got["error"] in ("KeyError", "ValueError", "RuntimeError", "TimeoutError") else RuntimeError
            raise kind(got["said"])
        return got["ok"]

    @staticmethod
    def _listen(p: subprocess.Popen[bytes], said: queue.Queue[bytes]) -> None:
        for line in p.stdout:
            said.put(line)
        said.put(b"")

    def close(self) -> None:
        with self._lock:
            if self._p is not None:
                self._p.kill()
                self._p.wait(timeout=10)
                self._p = None

    def windows(self) -> list[WindowInfo]:
        return [WindowInfo(**{**w, "bounds": Bounds(*w["bounds"]) if w["bounds"] else None}) for w in self._ask("windows")]

    def tree(self, window_id: str) -> Node:
        def node(n: list[Any]) -> Node:
            return Node(n[0], Role(n[1]), n[2], n[3], n[4], State(*n[5]), Bounds(*n[6]) if n[6] else None, frozenset(map(Action, n[7])), n[8], [node(c) for c in n[9]])
        return node(self._ask("tree", window_id))

    def perform(self, window_id: str, node_id: str, action: Action, value: str | None = None) -> None:
        self._ask("perform", window_id, node_id, action.value, value)

    def focus(self, window_id: str) -> None:
        self._ask("focus", window_id)

    def pointer(self) -> tuple[int, int]:
        x, y = self._ask("pointer")
        return x, y

    def click(self, x: float, y: float, button: str = "left", times: int = 1) -> None:
        self._ask("click", x, y, button, times)

    def drag(self, x: float, y: float, to_x: float, to_y: float) -> None:
        self._ask("drag", x, y, to_x, to_y)

    def scroll(self, x: float, y: float, notches: int) -> None:
        self._ask("scroll", x, y, notches)

    def type(self, text: str) -> None:
        self._ask("type", text)

    def press(self, mods: list[str], key: str) -> None:
        self._ask("press", mods, key)

    def picture(self) -> str:
        """The screen as a JPEG, in base64, for whoever watches."""
        return self._ask("grab", "jpg", "60")

    def grab(self, area: Bounds | None) -> tuple["Image", Bounds]:
        from PIL import Image
        im = Image.open(io.BytesIO(base64.b64decode(self._ask("grab", "png", "10")))).convert("RGB")
        if area is None:
            return im, Bounds(0, 0, *im.size)
        x, y, r, b = max(0, int(area.x)), max(0, int(area.y)), min(im.width, int(area.right)), min(im.height, int(area.bottom))
        return im.crop((x, y, r, b)), Bounds(x, y, r - x, b - y)

    def open_app(self, name: str) -> None:
        self._ask("open_app", name)

    def open_file(self, path: str) -> None:
        self._ask("open_file", path)

    def wait(self, seconds: float) -> None:
        """Until the desktop is up."""
        end = time.monotonic() + seconds
        while True:
            try:
                if any(w.app == "gnome-shell" for w in self.windows()):
                    return
            except RuntimeError:
                pass
            self.close()                        # a hand that came before the desktop did may never see it
            if time.monotonic() > end:
                raise RuntimeError("the desktop in the container didn't come up")
            time.sleep(0.5)
