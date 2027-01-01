"""What the bubble's window does on every system. Each system's own part is in mac.py and windows.py.

The bubble is one see-through page over the whole screen. The page says where it
is solid; everywhere else the mouse goes through to the program below. While Aura
itself works the mouse, all of it lets the mouse through, so Aura can't press its
own yes. It also stays out of the pictures Aura takes.
"""

from __future__ import annotations

import json
import os
import threading
import time
import webbrowser
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator

from ..app import setup
from ..desktop.model import Action, Bounds, WindowInfo

if TYPE_CHECKING:
    from ..app.server import App

Area = tuple[float, float, float, float]
#: How long Aura shows where it is going to press before it does.
SHOW = 0.45


class Stage:
    """The bubble, as the rest of Aura knows it."""

    keys = ""

    def __init__(self, app: "App", url: str) -> None:
        self.app, self.url = app, url
        self.solid: list[Area] = []
        self.ready = threading.Event()
        self.closed = threading.Event()
        self.typing = False              # the person has the card's box open
        self.typed = 0.0                 # when they last wrote in it
        self.drag = False
        self._own = 0.0                  # until when a pressed Escape is Aura's own
        self._clear = 0
        self._lock = threading.RLock()
        self._work: Callable[[], Bounds | None] | None = None
        self._shown: Area | None = None
        self._down, self._hover = False, False
        self._told, self._late = 0.0, 0.0            # when the system last told of an Escape, and one only seen held down so far
        self.hears = False                           # whether the system itself tells of every Escape
        self.called: Callable[[], bool] = lambda: False      # whether Aura was started again meanwhile

    # -- each system's own part ------------------------------------------------------------

    def js(self, code: str) -> None:
        """Run a line in the page, from any thread."""
        raise NotImplementedError

    def value(self, code: str, full: bool = False) -> Any:
        """What a line in the page, or in the full window's, comes to. Not for the main thread."""
        raise NotImplementedError

    def on_main(self, fn: Callable[[], Any], wait: bool = True) -> None:
        raise NotImplementedError

    def origin(self) -> tuple[float, float, float]:
        """The top left corner of the page on the screen, and how many of the system's pixels one of the page's is."""
        raise NotImplementedError

    def screen_for(self, b: Bounds) -> bool:
        """Go to the screen this window is on. False when that can't be."""
        return True

    def let_through(self, on: bool) -> None:
        """Whether the mouse goes through the whole bubble. On the main thread."""
        raise NotImplementedError

    def give_keys_back(self) -> None:
        """Hand the keyboard back to the program in front. On the main thread."""
        raise NotImplementedError

    def has_keys(self) -> bool:
        raise NotImplementedError

    def key_down(self) -> bool:
        """Whether Escape is held down now."""
        return False

    def mouse(self) -> tuple[float, float, bool]:
        """Where the mouse is, and whether a button is down."""
        raise NotImplementedError

    def owner_at(self, x: float, y: float) -> int:
        """The program whose window is on top there, Aura's own bubble aside."""
        raise NotImplementedError

    def bounds_of(self, sys_: Any, window_id: str) -> Bounds | None:
        raise NotImplementedError

    def boxes(self, pid: int) -> dict[int, Bounds]:
        """Every window of one program that can be seen, and where it is now."""
        return {}

    def close(self) -> None:
        raise NotImplementedError

    # -- the page ------------------------------------------------------------------------------

    def tell(self, kind: str, **d: Any) -> None:
        self.js(f"window.aura&&aura.tell({json.dumps({'kind': kind, **d})})")

    def heard(self, m: dict[str, Any]) -> None:
        what = m.get("do")
        if what == "shapes":
            self.solid = [(float(x), float(y), float(w), float(h)) for x, y, w, h in m["shapes"]]
        elif what == "typing":
            self.typing = bool(m["on"])
            self.on_main(self.take_keys if self.typing else self.give_keys_back, wait=False)
        elif what == "typed":
            self.typed = time.monotonic()
        elif what == "drag":
            self.drag = bool(m["on"])
        elif what == "ready":
            self.place(first=True)
            self.ready.set()
            if not setup.view(self.app)["ready"]:    # nothing can work yet: the full window connects a model
                self.open_full()
        elif what == "full":
            self.open_full()
        elif what == "dropped":
            self.dropped(self.places(m["names"]))
        elif what == "quit":
            self.close()

    def take_keys(self) -> None:
        pass

    def places(self, names: list[str]) -> list[str]:
        """Where the files are that were just dropped, on systems that say it apart from the drop."""
        return []

    def dropped(self, paths: list[str], full: bool = False) -> None:
        """Files were dropped on the bubble, its card or the full window: they show above the box to write in, and go with the next job."""
        from ..app.server import about
        files = [about(Path(p)) for p in paths if Path(p).exists()]
        if files:
            self.js_in(f"window.given({json.dumps(files)})", True) if full else self.tell("files", files=files)

    def js_in(self, code: str, full: bool) -> None:
        self.js(code)

    def open_full(self) -> None:
        """The full window: the program's own one where the system has it."""
        webbrowser.open(self.full_url)

    @property
    def full_url(self) -> str:
        return self.url.replace("/bubble#", "/#")

    @contextmanager
    def unseen(self) -> Iterator[None]:
        """Aura takes a picture of the screen: its own windows stay out of it."""
        yield

    def place(self, first: bool = False) -> None:
        """Tell the page how much of the screen's edge is taken."""
        self.tell("screen", top=0, right=0, bottom=0, left=0, keys=self.keys, first=first)

    # -- thirty times a second, on the main thread -------------------------------------------------

    def tick(self) -> None:
        ox, oy, k = self.origin()
        x, y, down = self.mouse()
        x, y = (x - ox) / k, (y - oy) / k
        inside = any(a <= x < a + w and b <= y < b + h for a, b, w, h in self.solid)
        self.let_through(bool(self._clear) or not (inside or self.drag))
        if inside or self._hover:
            self.tell("mouse", x=round(x) if inside else -1, y=round(y))
        self._hover = inside
        esc, now = self.key_down(), time.monotonic()
        if self._late and now - self._late > 0.1:    # the system didn't tell of it, so this is all there is to go by
            self.escape(self._late)
        if esc and not self._down:
            if not self.hears:
                self.escape(now)
            elif now - self._told > 0.15:
                self._late = now
        self._down = esc

    def escape(self, at: float) -> None:
        """The person pressed Escape, then. When counts, not when it is heard: two quick presses stop Aura, also while the bubble is slow."""
        self._late = 0.0
        self._told = time.monotonic()
        if at > self._own:
            self.tell("esc", mine=self.has_keys(), at=round(at * 1000))

    def follow(self) -> None:
        """Keep the outline on the window Aura works in, while that window is in sight."""
        while not self.closed.wait(0.2):
            self.outline()
            if self.called():
                self.open_full()

    def outline(self) -> None:
        try:
            b = self._work() if self._work else None
            if b is not None and (b.width < 60 or b.height < 40 or not self.screen_for(b)):
                b = None
        except Exception:  # noqa: BLE001 - the window went away while it was asked about
            b = None
        now: Area | None = None
        if b is not None:
            ox, oy, k = self.origin()
            now = (round((b.x - ox) / k), round((b.y - oy) / k), round(b.width / k), round(b.height / k))
        if now != self._shown:
            self._shown = now
            self.tell("work", **(dict(zip("xywh", now)) if now else {}))

    # -- what Aura's hands say ------------------------------------------------------------------------

    def work(self, where: Callable[[], Bounds | None] | None) -> None:
        self._work = where
        if where is None:
            self.outline()

    def aim(self, x: float, y: float) -> None:
        """Show where Aura is about to press, and give the person a moment to see it."""
        if self._shown is None:
            self.outline()
        if self._shown is None or not self.ready.is_set():
            return
        ox, oy, k = self.origin()
        self.tell("aim", x=round((x - ox) / k), y=round((y - oy) / k), ms=int(SHOW * 1000))
        time.sleep(SHOW)

    @contextmanager
    def aside(self) -> Iterator[None]:
        """Aura's own mouse goes through the bubble, whatever is under it."""
        with self._lock:
            self._clear += 1
            self.on_main(lambda: self.let_through(True))
            time.sleep(0.03)
            try:
                yield
            finally:
                time.sleep(0.03)
                self._clear -= 1

    @contextmanager
    def quiet(self, stop: Callable[[], bool] = lambda: False) -> Iterator[None]:
        """Aura's own keys never land in the bubble. A person who is writing there is let finish."""
        with self._lock:
            end = time.monotonic() + 60
            while (self.typing or self.has_keys()) and time.monotonic() - self.typed < 4 and time.monotonic() < end and not stop():
                time.sleep(0.1)
            if self.has_keys():
                self.on_main(self.give_keys_back)
                self.tell("blur")
                self.typing = False
                time.sleep(0.08)
            self._own = time.monotonic() + 30
            try:
                yield
            finally:
                self._own = time.monotonic() + 0.3


class Watched:
    """The computer's own hands, with the bubble told of every move first."""

    def __init__(self, hands: Any, stage: Stage) -> None:
        self._sys, self._stage = hands, stage
        self._roots: dict[str, Any] = {}

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sys, name)

    def _at(self, window_id: str) -> None:
        self._stage.work(lambda: self._stage.bounds_of(self._sys, window_id))

    def windows(self) -> list[WindowInfo]:
        return [w for w in self._sys.windows() if w.pid != os.getpid()]

    def tree(self, window_id: str) -> Any:
        root = self._sys.tree(window_id)
        self._roots[window_id] = root
        self._at(window_id)
        return root

    def focus(self, window_id: str) -> None:
        self._at(window_id)
        with self._stage.quiet():
            self._sys.focus(window_id)

    def perform(self, window_id: str, node_id: str, action: Action, value: str | None = None) -> None:
        root = self._roots.get(window_id)
        n = root.find(node_id) if root is not None else None
        if n is not None and n.bounds and n.bounds.area and action is not Action.FOCUS:
            self._stage.aim(*n.bounds.center)
        self._sys.perform(window_id, node_id, action, value)

    def click(self, x: float, y: float, button: str = "left", times: int = 1) -> None:
        self._stage.aim(x, y)
        with self._stage.aside():
            self._sys.click(x, y, button, times)

    def drag(self, x: float, y: float, to_x: float, to_y: float) -> None:
        self._stage.aim(x, y)
        with self._stage.aside():
            self._sys.drag(x, y, to_x, to_y)

    def grab(self, area: Any) -> Any:
        with self._stage.unseen():
            return self._sys.grab(area)

    def scroll(self, x: float, y: float, notches: int) -> None:
        with self._stage.aside():
            self._sys.scroll(x, y, notches)

    def type(self, text: str) -> None:
        with self._stage.quiet():
            self._sys.type(text)

    def press(self, mods: list[str], key: str) -> None:
        with self._stage.quiet():
            self._sys.press(mods, key)


class Web:
    """The same for Aura's own browser: its presses go to the page directly, so only where they are is shown."""

    def __init__(self, stage: Stage) -> None:
        self.stage = stage

    def __call__(self, page: Any, x: float | None = None, y: float | None = None) -> None:
        pid = page.browser.pid
        if not pid or page.run.depth or page.run.background or page.browser.set.get("headless"):
            return
        try:
            r = page.cmd("Runtime.evaluate", {"returnByValue": True, "expression":
                         "[screenX,screenY,outerWidth,outerHeight,innerWidth,innerHeight,devicePixelRatio,document.visibilityState=='visible'?1:0]"}, timeout=3)["result"]["value"]
        except Exception:  # noqa: BLE001 - it only decides what is shown
            return
        sx, sy, ow, oh, iw, ih, dpr, seen = r
        k = self.stage.origin()[2]                   # the page counts in the screen's points; the hands on Windows in real pixels
        b = Bounds(sx * k, sy * k, ow * k, oh * k)
        zoom = dpr / k if k != 1 else 1.0
        self.stage.work(self._follow(pid, b) if seen and ow > 60 else None)
        if x is not None and y is not None and seen:
            side = max(0.0, (ow - iw * zoom) / 2)
            self.stage.aim((sx + side + x * zoom) * k, (sy + oh - ih * zoom - side + y * zoom) * k)

    def _follow(self, pid: int, b: Bounds) -> Callable[[], Bounds | None]:
        """Which window that is, so that the outline goes with it when the person moves it between two steps."""
        off = lambda o: abs(o.x - b.x) + abs(o.y - b.y) + abs(o.width - b.width) + abs(o.height - b.height)        # noqa: E731
        there = self.stage.boxes(pid)
        which = min(there, key=lambda n: off(there[n]), default=None)

        def where() -> Bounds | None:
            now = self.stage.boxes(pid).get(which) if which is not None else b
            return now if now is not None and self.stage.owner_at(*now.center) == pid else None
        return where


def watch(app: "App", stage: Stage) -> None:
    """Put the bubble between Aura and its hands."""
    if (d := app.aura.desktop) is not None and not isinstance(d.sys, Watched):
        d.sys = Watched(d.sys, stage)
    app.aura.browser.show = Web(stage)
    app.idle = lambda: stage.work(None)


class Only:
    """One bubble for one person. A second start only asks the first one to come forward."""

    def __init__(self, home: Path) -> None:
        home.mkdir(parents=True, exist_ok=True)
        self.lock, self.call = home / "bubble.lock", home / "bubble.show"
        self._f: Any = None

    def first(self) -> bool:
        self._f = self.lock.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self._f.seek(0)
                msvcrt.locking(self._f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self._f.close()
            self.call.touch()
            return False
        self.call.unlink(missing_ok=True)
        return True

    def called(self) -> bool:
        if not self.call.exists():
            return False
        self.call.unlink(missing_ok=True)
        return True


def open_bubble(cfg: Any, app: "App | None" = None) -> int:
    """Show the bubble until it is closed. Needs the main thread."""
    import sys

    from ..app.server import App, start
    if sys.platform == "darwin":
        from .mac import MacStage as Kind
    elif sys.platform == "win32":
        from .windows import WindowsStage as Kind        # type: ignore[assignment]
    else:
        raise ValueError("the bubble is for Mac and Windows. Here, use: aura app")
    only = Only(cfg.home)
    if not only.first():
        print("Aura is already open: it comes forward now.")
        return 0
    app = app or App(cfg)
    srv = start(app)
    stage = Kind(app, f"http://127.0.0.1:{srv.server_port}/bubble#{app.secret}")
    stage.called = only.called
    watch(app, stage)
    try:
        stage.run()
    finally:
        stage.closed.set()
        app.close()
        srv.shutdown()
    print("The bubble is closed.")
    return 0
