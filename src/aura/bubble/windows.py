"""The bubble on Windows: a see-through window over the whole screen that never becomes the program in front by itself."""

from __future__ import annotations

import ctypes
import os
import threading
import time
from contextlib import contextmanager
from ctypes import wintypes
from typing import Any, Callable, Iterator

from ..desktop.model import Bounds
from .shell import Stage

_EX, _LAYERED, _THROUGH, _QUIET, _TOOL = -20, 0x80000, 0x20, 0x08000000, 0x80
_NOT_IN_PICTURES = 0x11


class _Screen(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("all", wintypes.RECT), ("work", wintypes.RECT), ("flags", wintypes.DWORD)]


class _Clear(ctypes.Structure):
    _fields_ = [("flags", wintypes.DWORD), ("on", wintypes.BOOL), ("part", wintypes.HANDLE), ("maximized", wintypes.BOOL)]


class _Heard:
    def __init__(self, stage: "WindowsStage") -> None:
        self._stage = stage

    def heard(self, m: dict[str, Any]) -> None:
        self._stage.heard(m)


class _Full:
    """What the full window's page may tell: only that the person is writing in it."""

    def __init__(self, stage: "WindowsStage") -> None:
        self._stage = stage

    def heard(self, m: dict[str, Any]) -> None:
        if m.get("do") == "typed":
            self._stage.typed = time.monotonic()
        elif m.get("do") == "dropped":
            self._stage.dropped(self._stage.places(m["names"]), full=True)


class WindowsStage(Stage):
    keys = "Ctrl Alt Space"

    def __init__(self, app: Any, url: str) -> None:
        super().__init__(app, url)
        import webview
        self.u, self.dwm = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("dwmapi")
        u = self.u
        for f in (u.GetWindowLongPtrW, u.SetWindowLongPtrW, u.GetForegroundWindow, u.MonitorFromPoint, u.MonitorFromWindow, u.WindowFromPoint):
            f.restype = ctypes.c_ssize_t
        u.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
        u.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
        u.SetWindowPos.argtypes = [wintypes.HWND, ctypes.c_ssize_t, *[ctypes.c_int] * 4, ctypes.c_uint]
        u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        u.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.GetMonitorInfoW.argtypes = [ctypes.c_ssize_t, ctypes.c_void_p]
        u.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
        u.SetForegroundWindow.argtypes = [wintypes.HWND]
        try:
            u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            u.SetProcessDPIAware()
        ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID("Aura")      # an own place in the taskbar, not Python's
        self.webview = webview
        from webview.dom import _dnd_state
        _dnd_state["num_listeners"] = 1              # so that it keeps where dropped files are
        self.hwnd, self.before = 0, 0
        self._through: bool | None = None
        self._order = -1
        self.full: Any = None                        # the full window, while it is open
        self.full_hwnd, self._full_through = 0, False
        app.pick_folder, app.pick_files = self.pick_folder, self.pick_files
        self.box = self._screen(self.u.MonitorFromPoint(wintypes.POINT(0, 0), 1))
        self.win = webview.create_window("Aura · bubble", url, js_api=_Heard(self), frameless=True, transparent=True, on_top=True, focus=False, easy_drag=False,
                                         resizable=True, shadow=False, x=0, y=0, width=800, height=600, background_color="#000000")

    # -- running -----------------------------------------------------------------------------------

    def run(self) -> None:
        self.win.events.shown += self._shown_first
        self.webview.start(gui="edgechromium", private_mode=True)

    def _shown_first(self) -> None:
        self.hwnd = int(self.win.native.Handle.ToInt64())
        self.u.SetWindowLongPtrW(self.hwnd, _EX, self.u.GetWindowLongPtrW(self.hwnd, _EX) | _LAYERED | _TOOL | _QUIET)
        self.u.SetLayeredWindowAttributes(self.hwnd, 0, 255, 2)
        self._see_through()
        self.hide_from_pictures(True)
        self._cover()
        threading.Thread(target=self._ticks, name="aura-bubble", daemon=True).start()
        threading.Thread(target=self.follow, name="aura-outline", daemon=True).start()
        threading.Thread(target=self._hot_key, name="aura-hot-key", daemon=True).start()

    def _see_through(self) -> None:
        """Windows mixes a window with what is below it once it is asked to blur nothing at all, and black counts as empty then."""
        from System import Action
        from System.Drawing import Color
        form, gdi = self.win.native, ctypes.WinDLL("gdi32")
        gdi.CreateRectRgn.restype = wintypes.HANDLE
        form.BeginInvoke(Action(lambda: setattr(form, "BackColor", Color.Black)))
        c = _Clear(3, True, gdi.CreateRectRgn(0, 0, -1, -1), False)
        self.dwm.DwmEnableBlurBehindWindow(wintypes.HWND(self.hwnd), ctypes.byref(c))

    def hide_from_pictures(self, on: bool) -> None:
        self.u.SetWindowDisplayAffinity(self.hwnd, _NOT_IN_PICTURES if on else 0)

    def _ticks(self) -> None:
        while not self.closed.wait(1 / 60):
            try:
                self.tick()
            except Exception:  # noqa: BLE001 - the window is closing, or its page isn't there yet
                time.sleep(0.2)

    def close(self) -> None:
        self.closed.set()
        if self.full is not None:
            self.full.destroy()
        self.win.destroy()

    # -- the full window ---------------------------------------------------------------------------------

    def open_full(self) -> None:
        if self.full is not None and self.full_hwnd:
            self.u.ShowWindow(self.full_hwnd, 9)
            self.u.SetForegroundWindow(self.full_hwnd)
            return
        if self.full is not None:
            return                                   # it is on its way
        w, k = self.box.work, self.scale()
        width, height = (min(want, int((b - a) / k) - 24) for want, a, b in ((1120, w.left, w.right), (780, w.top, w.bottom)))
        self.full = self.webview.create_window("Aura · window", self.full_url, js_api=_Full(self), width=width, height=height, x=int((w.left + (w.right - w.left - width * k) / 2) / k), y=int((w.top + (w.bottom - w.top - height * k) / 2) / k), min_size=(560, 420), background_color="#f6f8f7", text_select=True)
        self.full.events.shown += self._full_shown
        self.full.events.closed += self._full_closed

    def _full_shown(self) -> None:
        self.full_hwnd = int(self.full.native.Handle.ToInt64())
        self._icon(self.full.native)
        self.u.SetForegroundWindow(self.full_hwnd)

    def _icon(self, form: Any) -> None:
        from System import Action
        from System.Drawing import Icon

        from ..install import _icon
        f = self.app.aura.cfg.home / "aura.ico"
        try:
            if not f.exists():
                _icon(f, "ICO")
            form.BeginInvoke(Action(lambda: setattr(form, "Icon", Icon(str(f)))))
        except Exception:  # noqa: BLE001 - only a picture hangs on it
            pass

    def _full_closed(self) -> None:
        self.full, self.full_hwnd = None, 0

    @contextmanager
    def unseen(self) -> Iterator[None]:
        h = self.full_hwnd
        if not h or self.u.IsIconic(h):
            yield
            return
        self.u.SetWindowDisplayAffinity(h, _NOT_IN_PICTURES)      # only while Aura looks: the person's own pictures may show it
        time.sleep(0.06)
        try:
            yield
        finally:
            self.u.SetWindowDisplayAffinity(h, 0)

    def pick_folder(self) -> str:
        got = (self.full or self.win).create_file_dialog(self.webview.FileDialog.FOLDER)
        return str(got[0]) if got else ""

    def pick_files(self) -> list[str]:
        return [str(p) for p in (self.full or self.win).create_file_dialog(self.webview.FileDialog.OPEN, allow_multiple=True) or []]

    def places(self, names: list[str]) -> list[str]:
        from webview.dom import _dnd_state
        out: list[str] = []
        for _ in range(40):                          # the page's word and WebView2's list of places come one after the other
            for x in [x for x in _dnd_state["paths"] if x[0] in names]:
                _dnd_state["paths"].remove(x)
                out.append(x[1])
            if len(out) >= len(names):
                break
            time.sleep(0.05)
        _dnd_state["paths"].clear()
        return out

    def js_in(self, code: str, full: bool) -> None:
        (self.full if full else self.win).run_js(code)

    def on_main(self, fn: Callable[[], Any], wait: bool = True) -> None:
        fn()                                         # Windows takes these from any thread

    def js(self, code: str) -> None:
        if not self.closed.is_set():
            self.win.run_js(code)

    def value(self, code: str, full: bool = False) -> Any:
        return (self.full if full else self.win).evaluate_js(code)

    def heard(self, m: dict[str, Any]) -> None:
        if m.get("do") == "shapes":                  # each message comes on a thread of its own, so an older one can come later
            if m["n"] < self._order:
                return
            self._order = m["n"]
        super().heard(m)

    # -- where things are --------------------------------------------------------------------------------

    def _screen(self, monitor: int) -> _Screen:
        s = _Screen(ctypes.sizeof(_Screen))
        self.u.GetMonitorInfoW(monitor, ctypes.byref(s))
        return s

    def _cover(self) -> None:
        a = self.box.all
        self.u.SetWindowPos(self.hwnd, -1, a.left, a.top, a.right - a.left, a.bottom - a.top - 1, 0x0010 | 0x0040)       # one line short, or Windows thinks a game is on

    def scale(self) -> float:
        return (self.u.GetDpiForWindow(self.hwnd) or 96) / 96

    def origin(self) -> tuple[float, float, float]:
        return self.box.all.left, self.box.all.top, self.scale()

    def screen_for(self, b: Bounds) -> bool:
        m = self.u.MonitorFromPoint(wintypes.POINT(int(b.center[0]), int(b.center[1])), 0)
        if not m:
            return False
        s = self._screen(m)
        if (s.all.left, s.all.top) != (self.box.all.left, self.box.all.top):
            self.box = s
            self._cover()
            time.sleep(0.15)
            self.place()
        return True

    def place(self, first: bool = False) -> None:
        a, w, k = self.box.all, self.box.work, self.scale()
        self.tell("screen", first=first, keys=self.keys, left=(w.left - a.left) / k, top=(w.top - a.top) / k, right=(a.right - w.right) / k, bottom=(a.bottom - w.bottom) / k)

    # -- mouse and keys --------------------------------------------------------------------------------------

    def let_through(self, on: bool) -> None:
        if on != self._through:
            self._through = on
            now = self.u.GetWindowLongPtrW(self.hwnd, _EX)
            self.u.SetWindowLongPtrW(self.hwnd, _EX, now | _THROUGH if on else now & ~_THROUGH)
        if (h := self.full_hwnd) and bool(self._clear) != self._full_through:
            self._full_through = bool(self._clear)       # Aura's own clicks go through this window too
            now = self.u.GetWindowLongPtrW(h, _EX)
            if self._full_through:
                self.u.SetWindowLongPtrW(h, _EX, now | _THROUGH | _LAYERED)
                self.u.SetLayeredWindowAttributes(h, 0, 255, 2)
            else:
                self.u.SetWindowLongPtrW(h, _EX, now & ~_THROUGH & ~_LAYERED)

    def mouse(self) -> tuple[float, float, bool]:
        p = wintypes.POINT()
        self.u.GetCursorPos(ctypes.byref(p))
        return p.x, p.y, bool(self.u.GetAsyncKeyState(1) & 0x8000)

    def key_down(self) -> bool:
        return bool(self.u.GetAsyncKeyState(0x1B) & 0x8001)           # the last bit: it was pressed since the last look, and may be up again

    def has_keys(self) -> bool:
        return bool(self.u.GetForegroundWindow() in (self.hwnd, self.full_hwnd or self.hwnd))

    def take_keys(self) -> None:
        if self.u.GetForegroundWindow() != self.hwnd:
            self.before = self.u.GetForegroundWindow()
            self.u.SetWindowLongPtrW(self.hwnd, _EX, self.u.GetWindowLongPtrW(self.hwnd, _EX) & ~_QUIET)
            self.u.SetForegroundWindow(self.hwnd)
        self.js("document.getElementById('say1')?.focus({preventScroll:true})")

    def give_keys_back(self) -> None:
        self.typing = False
        self.u.SetWindowLongPtrW(self.hwnd, _EX, self.u.GetWindowLongPtrW(self.hwnd, _EX) | _QUIET)
        if self.has_keys() and self.before and self.u.IsWindow(self.before):
            self.u.SetForegroundWindow(self.before)

    def _hot_key(self) -> None:
        if not self.u.RegisterHotKey(None, 1, 0x0001 | 0x0002 | 0x4000, 0x20):
            self.keys = ""                           # another program has it
            self.place()
            return
        m = wintypes.MSG()
        while self.u.GetMessageW(ctypes.byref(m), None, 0, 0) > 0 and not self.closed.is_set():
            if m.message == 0x0312:
                self.tell("toggle")

    # -- the window in use ---------------------------------------------------------------------------------------

    def owner_at(self, x: float, y: float) -> int:
        found = [0]

        def look(h: int, _: int) -> bool:
            r, pid, hidden = wintypes.RECT(), wintypes.DWORD(), wintypes.DWORD()
            if h == self.hwnd or not self.u.IsWindowVisible(h) or self.u.IsIconic(h):
                return True
            self.dwm.DwmGetWindowAttribute(wintypes.HWND(h), 14, ctypes.byref(hidden), 4)
            self.u.GetWindowRect(h, ctypes.byref(r))
            if hidden.value or not (r.left <= x < r.right and r.top <= y < r.bottom) or self.u.GetWindowLongPtrW(h, _EX) & _THROUGH:
                return True
            self.u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            found[0] = pid.value
            return False
        self.u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(look), 0)
        return found[0]

    def _box(self, h: int) -> Bounds:
        r = wintypes.RECT()
        if self.dwm.DwmGetWindowAttribute(wintypes.HWND(h), 9, ctypes.byref(r), ctypes.sizeof(r)):       # without the invisible border Windows adds
            self.u.GetWindowRect(h, ctypes.byref(r))
        return Bounds(r.left, r.top, r.right - r.left, r.bottom - r.top)

    def boxes(self, pid: int) -> dict[int, Bounds]:
        out: dict[int, Bounds] = {}

        def look(h: int, _: int) -> bool:
            whose = wintypes.DWORD()
            self.u.GetWindowThreadProcessId(h, ctypes.byref(whose))
            if whose.value == pid and self.u.IsWindowVisible(h) and not self.u.IsIconic(h):
                out[int(h)] = self._box(h)
            return True
        self.u.EnumWindows(ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)(look), 0)
        return out

    def bounds_of(self, sys_: Any, window_id: str) -> Bounds | None:
        h, pid = int(window_id.removeprefix("hwnd")), wintypes.DWORD()
        if not self.u.IsWindow(h) or self.u.IsIconic(h):
            return None
        self.u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        b = self._box(h)
        return b if pid.value != os.getpid() and self.owner_at(*b.center) == pid.value else None
