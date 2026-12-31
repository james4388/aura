"""Mac through the Accessibility API, the system's own way to read and work a program's controls.

``Mac`` turns what it reports into Aura's shape and is tested on any machine with
a made-up backend. ``AXBackend`` is the part that needs a real Mac, through pyobjc.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .model import Action, Bounds, Node, Role, State, WindowInfo
from .roles import normalize
from .system import System, app_called

if TYPE_CHECKING:
    from PIL.Image import Image

MAX_NODES = 3000
BUSY, GONE = -25204, -25202          # what the Accessibility API says when a program doesn't answer, and when the thing asked about no longer exists
ATTRS = ("AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXValue", "AXPosition", "AXSize", "AXEnabled", "AXFocused", "AXSelected", "AXExpanded",
         "AXIdentifier", "AXPlaceholderValue", "AXHelp", "AXDisclosing", "AXTitleUIElement", "AXChildren", "AXVisibleRows", "AXMenuItemMarkChar")
VERBS = {Action.INVOKE: ("AXPress", "AXConfirm", "AXOpen", "AXPick"), Action.TOGGLE: ("AXPress",), Action.SCROLL_INTO_VIEW: ("AXScrollToVisible",),
         Action.EXPAND: ("AXShowMenu",)}
NO_PICTURES = ("macOS hasn't allowed pictures of the screen yet. In System Settings, Privacy & Security, turn on Screen Recording for the app you started Aura from "
               "(Terminal, for example), then quit that app and open it again. Everything that works by reading the controls works without it")
_SAFE = re.compile(r"[^A-Za-z0-9_.\-]+")


class Mac(System):
    """Give it a backend: AXBackend on a Mac, a made-up one in tests."""

    name = "macos"
    main_mod = "cmd"
    without = 0                                      # the program to leave out of pictures: Aura's own bubble, while there is one

    def __init__(self, backend: Any = None) -> None:
        self.ax = backend or AXBackend()
        self._live: dict[str, dict[str, Any]] = {}
        self._tops: dict[str, tuple[Any, Any]] = {}      # window id -> (window, its app)
        self._ever: dict[str, Any] = {}                  # the same for windows that were open before, to ask about one that is missing

    def problem(self) -> str:
        return self.ax.problem()

    def ask(self) -> list[str]:
        return self.ax.ask()

    def windows(self) -> list[WindowInfo]:
        out, self._tops = [], {}
        front = self.ax.front_pid()
        for pid, app_name, app in self.ax.apps():
            main = self.ax.get(app, "AXFocusedWindow")
            for w in self.ax.get(app, "AXWindows") or []:
                a = self.ax.many(w, ("AXTitle", "AXPosition", "AXSize", "AXSubrole", "AXMinimized", "AXModal"))
                b = _bounds(a)
                if not b:
                    continue
                wid = f"{pid}.{self.ax.number(w)}"
                self._tops[wid] = (w, app)
                self._ever[wid] = w
                title = str(a.get("AXTitle") or "") or app_name
                sub = str(a.get("AXSubrole") or "")
                out.append(WindowInfo(wid, title, app_called(app_name, title), b, focused=pid == front and (main is None or self.ax.same(w, main)),
                                      modal=bool(a.get("AXModal")) or sub in ("AXDialog", "AXSystemDialog"), minimized=bool(a.get("AXMinimized")), pid=pid))
        order = self.ax.order()
        out.sort(key=lambda w: (w.minimized, not w.focused, order.get(w.window_id, 999)))
        return out

    def closed(self, window_id: str) -> bool | None:
        w = self._ever.get(window_id)
        return None if w is None else self.ax.closed(w)

    def tree(self, window_id: str) -> Node:
        if window_id not in self._tops:
            self.windows()
        if window_id not in self._tops:
            raise KeyError("that window is gone")
        top, app = self._tops[window_id]
        live: dict[str, Any] = {}
        count = [0]

        def read(el: Any, a: dict[str, Any], node_id: str, parent: Role | None, menu: bool = False) -> Node | None:
            count[0] += 1
            native = str(a.get("AXRole") or "")
            if not native:
                return None
            role = normalize("macos", native, parent)
            sub, value = str(a.get("AXSubrole") or ""), a.get("AXValue")
            secret = sub == "AXSecureTextField" or native == "AXSecureTextField"
            if sub == "AXSwitch" or sub == "AXToggle":
                role = Role.CHECKBOX
            if role is Role.WINDOW and parent is not None:
                role = Role.DIALOG
            name = str(a.get("AXTitle") or a.get("AXDescription") or "")
            if not name and role is Role.TEXT:
                name, value = str(value or ""), None
            if not name:
                t = a.get("AXTitleUIElement") if role in (Role.TEXT_FIELD, Role.COMBOBOX, Role.CHECKBOX, Role.SLIDER) else None
                name = str(self.ax.get(t, "AXValue") or "") if t is not None else ""
                name = name or str(a.get("AXPlaceholderValue") or a.get("AXHelp") or "")
            if native == "AXButton" and sub in ("AXCloseButton", "AXMinimizeButton", "AXZoomButton", "AXFullScreenButton"):
                name = {"AXCloseButton": "Close window", "AXMinimizeButton": "Minimize window"}.get(sub, "Zoom window")
            verbs = self.ax.verbs(el) if role not in (Role.TEXT, Role.GROUP, Role.PANE, Role.IMAGE, Role.UNKNOWN, Role.SCROLLBAR) else ()
            acts: set[Action] = set()
            if "AXPress" in verbs or "AXOpen" in verbs or "AXConfirm" in verbs and role is not Role.TEXT_FIELD:
                acts.add(Action.TOGGLE if role is Role.CHECKBOX else Action.INVOKE)
            if "AXScrollToVisible" in verbs:
                acts.add(Action.SCROLL_INTO_VIEW)
            if role in (Role.TEXT_FIELD, Role.SLIDER) and not secret and self.ax.can_set(el, "AXValue"):
                acts.add(Action.SET_VALUE)
            if role in (Role.TEXT_FIELD, Role.DOCUMENT):
                acts.add(Action.FOCUS)
            if role in (Role.ROW, Role.LIST_ITEM, Role.TREE_ITEM) and self.ax.can_set(el, "AXSelected"):
                acts.add(Action.SELECT)
            opens = a.get("AXExpanded") if a.get("AXExpanded") is not None else a.get("AXDisclosing") if role in (Role.TREE_ITEM,) else None
            checked = None
            if role in (Role.CHECKBOX, Role.RADIO) and isinstance(value, (int, float, bool)):
                checked, value = value == 1, None
            elif role is Role.MENU_ITEM and a.get("AXMenuItemMarkChar"):
                checked = True
            if isinstance(value, float):
                value = f"{value:g}"
            node = Node(node_id, role, name.strip(), None if secret or value is None or not isinstance(value, (str, int)) else str(value)[:20_000],
                        "password" if secret else "",
                        State(a.get("AXEnabled") is not False, bool(a.get("AXFocused")), bool(a.get("AXSelected")), checked, None if opens is None else bool(opens),
                              role is Role.TEXT_FIELD and not secret and Action.SET_VALUE not in acts),
                        _bounds(a), frozenset(acts), native)
            live[node_id] = el
            kids = a.get("AXVisibleRows") if role in (Role.TABLE, Role.TREE, Role.LIST) and a.get("AXVisibleRows") else a.get("AXChildren")
            if menu and native == "AXMenuBarItem" and not node.state.selected:
                kids = []                            # closed menus: only their titles
            if menu and native == "AXMenuItem" and not node.state.selected:
                kids = []
            seen: dict[str, int] = {}
            for k in kids or []:
                if count[0] >= MAX_NODES:
                    break
                mine = self.ax.many(k, ATTRS)        # all at once: each question to the app takes its time, and a long page has thousands
                kind = str(mine.get("AXRole") or "x").removeprefix("AX")
                ident = _SAFE.sub("_", str(mine.get("AXIdentifier") or "")).strip("_")[:40]
                seg = f"{kind}.{ident}" if ident and not ident.startswith("_NS") else kind
                seen[seg] = seen.get(seg, -1) + 1
                child = read(k, mine, f"{node_id}/{seg}{seen[seg] or ''}", role, menu)
                if child:
                    node.children.append(child)
            return node

        root = read(top, self.ax.many(top, ATTRS), "w", None)
        if root is None:
            raise KeyError("that window is gone")
        if (d := self.ax.get(top, "AXDefaultButton")) is not None:
            for nid, el in live.items():
                if self.ax.same(el, d) and (n := root.find(nid)):
                    n.state.default = True
        bar = self.ax.get(app, "AXMenuBar")
        if bar is not None and (m := read(bar, self.ax.many(bar, ATTRS), "m", None, True)):
            m.name = "Menu bar"
            m.children = m.children[1:]              # the Apple menu is the computer's, not the app's
            root.children.append(m)
        self._live[window_id] = live
        return root

    def perform(self, window_id: str, node_id: str, action: Action, value: str | None = None) -> None:
        el = self._live.get(window_id, {}).get(node_id)
        if el is None:
            raise KeyError(node_id)
        if action is Action.SET_VALUE:
            self.ax.set(el, "AXValue", value or "")
        elif action is Action.FOCUS:
            self.ax.set(el, "AXFocused", True)
        elif action is Action.SELECT:
            self.ax.set(el, "AXSelected", True)
        else:
            have = self.ax.verbs(el)
            verb = next((v for v in VERBS.get(action, ()) if v in have), None)
            if verb is None:
                raise RuntimeError(f"it can't {action.value}")
            if self.ax.get(el, "AXRole") == "AXMenuItem" and (b := _bounds({k: self.ax.get(el, k) for k in ("AXPosition", "AXSize")})) and b.area:
                self.ax.hover(*b.center)             # an open menu takes the line the mouse is on, whichever one was meant: so that has to be this one
                time.sleep(0.06)
            self.ax.do(el, verb)

    def focus(self, window_id: str) -> None:
        if window_id not in self._tops:
            self.windows()
        w, app = self._tops[window_id]
        self.ax.raise_window(w, app, int(window_id.split(".")[0]))

    def pointer(self) -> tuple[int, int]:
        return self.ax.pointer()

    def click(self, x: float, y: float, button: str = "left", times: int = 1) -> None:
        self.ax.click(x, y, button, times)

    def drag(self, x: float, y: float, to_x: float, to_y: float) -> None:
        self.ax.drag(x, y, to_x, to_y)

    def scroll(self, x: float, y: float, notches: int) -> None:
        self.ax.scroll(x, y, notches)

    def type(self, text: str) -> None:
        self.ax.type(text)

    def press(self, mods: list[str], key: str) -> None:
        self.ax.press(mods, key)

    def held(self) -> list[str]:
        return self.ax.held()

    def let_go(self, mods: list[str]) -> None:
        self.ax.let_go(mods)

    def grab(self, area: Bounds | None) -> tuple["Image", Bounds]:
        from PIL import Image
        area = area or self.ax.screen()
        if not self.ax.can_see():
            raise RuntimeError(NO_PICTURES)
        if self.without:
            from ..bubble.mac import picture_without
            if (im := picture_without(self.without, area.x, area.y, area.width, area.height)) is not None:
                return im, area
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.png"
            r = subprocess.run(["screencapture", "-x", "-R", f"{int(area.x)},{int(area.y)},{int(area.width)},{int(area.height)}", str(f)], capture_output=True, text=True, timeout=20)
            if r.returncode or not f.exists():
                raise RuntimeError(f"macOS took no picture of the screen: {(r.stderr or r.stdout).strip() or 'it gave no reason'}")
            im = Image.open(f)
            im.load()
        return im, area

    def open_app(self, name: str) -> None:
        r = subprocess.run(["open", "-a", name], capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise RuntimeError(f"there is no app called {name}")

    def open_file(self, path: str) -> None:
        subprocess.run(["open", path], check=True, timeout=30)


def _bounds(a: dict[str, Any]) -> Bounds | None:
    p, s = a.get("AXPosition"), a.get("AXSize")
    return Bounds(p[0], p[1], s[0], s[1]) if p and s else None


#: Key codes on every Mac keyboard for keys that aren't letters.
CODES = {"enter": 36, "tab": 48, "escape": 53, "space": 49, "backspace": 51, "delete": 117, "up": 126, "down": 125, "left": 123, "right": 124, "home": 115,
         "end": 119, "pageup": 116, "pagedown": 121, "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101, "f10": 109,
         "f11": 103, "f12": 111}
#: Letters and signs by their place on a US keyboard, for shortcuts.
LETTERS = {c: n for n, c in {0: "a", 1: "s", 2: "d", 3: "f", 4: "h", 5: "g", 6: "z", 7: "x", 8: "c", 9: "v", 11: "b", 12: "q", 13: "w", 14: "e", 15: "r", 16: "y",
           17: "t", 18: "1", 19: "2", 20: "3", 21: "4", 22: "6", 23: "5", 24: "=", 25: "9", 26: "7", 27: "-", 28: "8", 29: "0", 30: "]", 31: "o", 32: "u",
           33: "[", 34: "i", 35: "p", 37: "l", 38: "j", 39: "'", 40: "k", 41: ";", 42: "\\", 43: ",", 44: "/", 45: "n", 46: "m", 47: ".", 50: "`"}.items()}


class AXBackend:
    def __init__(self) -> None:
        import AppKit
        import ApplicationServices as AS
        import CoreFoundation
        import Quartz
        self.AS, self.Q, self.AK, self.CF = AS, Quartz, AppKit, CoreFoundation
        self._all = AS.AXUIElementCreateSystemWide()
        self._ids: list[tuple[Any, int]] = []
        self._opened: set[int] = set()

    def problem(self) -> str:
        if not self.AS.AXIsProcessTrusted():
            return ("macOS hasn't given this app control yet. In System Settings, Privacy & Security, turn on Accessibility for the app you started Aura from "
                    "(Terminal, for example), then start Aura again")
        return ""

    def can_see(self) -> bool:
        return bool(self.Q.CGPreflightScreenCaptureAccess())

    def ask(self) -> list[str]:
        """macOS shows its own question for each one; only the person can answer it."""
        out = []
        if not self.AS.AXIsProcessTrustedWithOptions({self.AS.kAXTrustedCheckOptionPrompt: True}):
            out.append("Accessibility")
        if not self.can_see() and not self.Q.CGRequestScreenCaptureAccess():
            out.append("Screen Recording")
        return out

    # NSWorkspace's own lists only move on while the main thread runs an event loop, which Aura's doesn't.
    # So who is running and who is in front comes from the window server and the Accessibility API.

    def _rows(self, on_screen: bool) -> list[Any]:
        Q = self.Q
        which = (Q.kCGWindowListOptionOnScreenOnly if on_screen else Q.kCGWindowListOptionAll) | Q.kCGWindowListExcludeDesktopElements
        return [r for r in Q.CGWindowListCopyWindowInfo(which, 0) or [] if not r.get("kCGWindowLayer")]

    def front_pid(self) -> int:
        a = self.get(self._all, "AXFocusedApplication")
        if a is not None and (pid := self._pid(a)):
            return pid
        rows = self._rows(True)
        return int(rows[0].get("kCGWindowOwnerPID", 0)) if rows else 0

    def apps(self) -> list[tuple[int, str, Any]]:
        out = []
        for pid in dict.fromkeys(int(r.get("kCGWindowOwnerPID", 0)) for r in self._rows(False)):
            a = self.AK.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
            if a is None or a.activationPolicy() != 0 or a.isHidden():
                continue
            el = self.AS.AXUIElementCreateApplication(pid)
            self.AS.AXUIElementSetMessagingTimeout(el, 3.0)
            if pid not in self._opened:              # Electron apps only show their controls when asked to
                self._opened.add(pid)
                self.AS.AXUIElementSetAttributeValue(el, "AXManualAccessibility", True)
            out.append((pid, str(a.localizedName() or ""), el))
        return out

    def order(self) -> dict[str, int]:
        """Front to back, as window id -> place. Matches windows by app and position in its stack."""
        places: dict[int, int] = {}
        for n, r in enumerate(self._rows(True)):
            places.setdefault(int(r.get("kCGWindowOwnerPID", 0)), n)
        return {f"{int(self._pid(el))}.{num}": places.get(int(self._pid(el)), 999) for el, num in self._ids}

    def _pid(self, el: Any) -> int:
        err, pid = self.AS.AXUIElementGetPid(el, None)
        return pid if not err else 0

    def number(self, w: Any) -> int:
        """A number for a window that stays the same while it is open."""
        for el, n in self._ids:
            if el == w:
                return n
        n = self._ids[-1][1] + 1 if self._ids else 1
        self._ids = [*self._ids[-200:], (w, n)]
        return n

    @staticmethod
    def same(a: Any, b: Any) -> bool:
        return a == b

    @staticmethod
    def _ask(fn: Any, *args: Any) -> tuple[int, Any]:
        """Ask a program something. A busy one answers -25204 at once; it gets two more chances. One that let the time run out doesn't."""
        for n in range(3):
            t0 = time.monotonic()
            err, v = fn(*args, None)
            if err != BUSY or time.monotonic() - t0 > 0.5 or n == 2:
                break
            time.sleep(0.05)
        return err, v

    def closed(self, w: Any) -> bool | None:
        err, _ = self._ask(self.AS.AXUIElementCopyAttributeValue, w, "AXRole")
        return False if not err or err == BUSY else True if err == GONE else None

    def get(self, el: Any, name: str) -> Any:
        err, v = self._ask(self.AS.AXUIElementCopyAttributeValue, el, name)
        return None if err else self._plain(v)

    def many(self, el: Any, names: tuple[str, ...]) -> dict[str, Any]:
        err, vals = self._ask(self.AS.AXUIElementCopyMultipleAttributeValues, el, list(names), 0)
        if err or vals is None:
            return {}
        return {n: p for n, v in zip(names, vals) if (p := self._plain(v)) is not None}

    def _plain(self, v: Any) -> Any:
        if v is None or isinstance(v, (str, int, float, bool)):
            return v
        if v == self.AK.NSNull.null():
            return None
        if self.CF.CFGetTypeID(v) == self.AS.AXValueGetTypeID():
            kind = self.AS.AXValueGetType(v)
            if kind == self.AS.kAXValueCGPointType:
                p = self.AS.AXValueGetValue(v, kind, None)[1]
                return (p.x, p.y)
            if kind == self.AS.kAXValueCGSizeType:
                z = self.AS.AXValueGetValue(v, kind, None)[1]
                return (z.width, z.height)
            return None                              # an error in place of a value
        return v

    def verbs(self, el: Any) -> tuple[str, ...]:
        err, v = self.AS.AXUIElementCopyActionNames(el, None)
        return () if err or not v else tuple(map(str, v))

    def can_set(self, el: Any, name: str) -> bool:
        err, v = self.AS.AXUIElementIsAttributeSettable(el, name, None)
        return not err and bool(v)

    def set(self, el: Any, name: str, v: Any) -> None:
        err = self.AS.AXUIElementSetAttributeValue(el, name, v)
        if err:
            raise RuntimeError(f"the app refused ({err})")

    def do(self, el: Any, verb: str) -> None:
        err = self.AS.AXUIElementPerformAction(el, verb)
        if err and err != BUSY:                    # -25204: no answer yet, as when the press opened a dialog
            raise RuntimeError(f"the app refused ({err})")

    def raise_window(self, w: Any, app: Any, pid: int) -> None:
        self.AS.AXUIElementSetAttributeValue(w, "AXMinimized", False)
        self.AS.AXUIElementPerformAction(w, "AXRaise")
        self.AS.AXUIElementSetAttributeValue(app, "AXFrontmost", True)
        end = time.monotonic() + 1.5
        while self.front_pid() != pid and time.monotonic() < end:
            time.sleep(0.03)
        if self.front_pid() != pid:
            raise RuntimeError("macOS wouldn't bring that window to the front")

    # -- mouse, keyboard, screen ---------------------------------------------------------

    def screen(self) -> Bounds:
        b = self.Q.CGDisplayBounds(self.Q.CGMainDisplayID())
        return Bounds(b.origin.x, b.origin.y, b.size.width, b.size.height)

    def pointer(self) -> tuple[int, int]:
        p = self.Q.CGEventGetLocation(self.Q.CGEventCreate(None))
        return int(p.x), int(p.y)

    def _mouse(self, kind: int, x: float, y: float, button: int = 0, n: int = 1) -> None:
        e = self.Q.CGEventCreateMouseEvent(None, kind, (x, y), button)
        self.Q.CGEventSetFlags(e, 0)                 # a plain click, whatever was held a moment ago
        self.Q.CGEventSetIntegerValueField(e, self.Q.kCGMouseEventClickState, n)
        self.Q.CGEventPost(self.Q.kCGHIDEventTap, e)

    def hover(self, x: float, y: float) -> None:
        self._mouse(self.Q.kCGEventMouseMoved, x, y)

    def click(self, x: float, y: float, button: str, times: int) -> None:
        Q = self.Q
        self._mouse(Q.kCGEventMouseMoved, x, y)
        time.sleep(0.04)
        down, up, b = (Q.kCGEventRightMouseDown, Q.kCGEventRightMouseUp, 1) if button == "right" else (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp, 0)
        for n in range(1, times + 1):
            self._mouse(down, x, y, b, n)
            time.sleep(0.02)
            self._mouse(up, x, y, b, n)
            time.sleep(0.04)

    def drag(self, x: float, y: float, to_x: float, to_y: float) -> None:
        Q = self.Q
        self._mouse(Q.kCGEventMouseMoved, x, y)
        self._mouse(Q.kCGEventLeftMouseDown, x, y)
        time.sleep(0.1)
        for k in range(1, 16):
            self._mouse(Q.kCGEventLeftMouseDragged, x + (to_x - x) * k / 15, y + (to_y - y) * k / 15)
            time.sleep(0.015)
        self._mouse(Q.kCGEventLeftMouseUp, to_x, to_y)

    def scroll(self, x: float, y: float, notches: int) -> None:
        Q = self.Q
        self._mouse(Q.kCGEventMouseMoved, x, y)
        for _ in range(abs(notches)):
            Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitLine, 1, -3 if notches > 0 else 3))
            time.sleep(0.01)

    def type(self, text: str) -> None:
        Q = self.Q
        for ch in text.replace("\r\n", "\n"):
            if ch in "\n\t":
                self.press([], "enter" if ch == "\n" else "tab")
                continue
            for down in (True, False):
                e = Q.CGEventCreateKeyboardEvent(None, 0, down)
                Q.CGEventSetFlags(e, 0)              # a letter, whatever was held a moment ago
                Q.CGEventKeyboardSetUnicodeString(e, len(ch.encode("utf-16-le")) // 2, ch)
                Q.CGEventPost(Q.kCGHIDEventTap, e)
            time.sleep(0.006)

    def press(self, mods: list[str], key: str) -> None:
        Q = self.Q
        code = CODES.get(key, LETTERS.get(key))
        if code is None:
            return self.type(key)
        held = self._mods()
        flags = 0

        def send(code: int, down: bool) -> None:
            e = Q.CGEventCreateKeyboardEvent(None, code, down)
            Q.CGEventSetFlags(e, flags)
            Q.CGEventPost(Q.kCGHIDEventTap, e)
        try:
            for m in mods:                           # held down and let go like a person does: otherwise macOS takes Cmd for still held, and the next letters for shortcuts
                flags |= held[m][1]
                send(held[m][0], True)
            for down in (True, False):
                send(code, down)
                time.sleep(0.02)
        finally:                                     # whatever happens, none of them stays down
            for m in reversed(mods):
                flags &= ~held[m][1]
                send(held[m][0], False)

    def _mods(self) -> dict[str, tuple[int, int]]:
        Q = self.Q
        return {"cmd": (55, Q.kCGEventFlagMaskCommand), "ctrl": (59, Q.kCGEventFlagMaskControl), "alt": (58, Q.kCGEventFlagMaskAlternate), "shift": (56, Q.kCGEventFlagMaskShift)}

    def held(self) -> list[str]:
        now = self.Q.CGEventSourceFlagsState(self.Q.kCGEventSourceStateHIDSystemState)
        return [m for m, (_, flag) in self._mods().items() if now & flag]

    def let_go(self, mods: list[str]) -> None:
        for m in mods:
            for code in (self._mods()[m][0], {"cmd": 54, "ctrl": 62, "alt": 61, "shift": 60}[m]):      # the left one and the right one
                e = self.Q.CGEventCreateKeyboardEvent(None, code, False)
                self.Q.CGEventSetFlags(e, 0)
                self.Q.CGEventPost(self.Q.kCGHIDEventTap, e)
