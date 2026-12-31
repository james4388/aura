"""Windows through UI Automation, the system's own way to read and work a program's controls.

``Windows`` turns what UI Automation reports into Aura's shape and is tested on
any machine with a made-up backend. ``UIABackend`` and ``Input`` are the parts
that need a real Windows PC: one reads a whole window in a single batched call
and works its controls, the other moves the mouse and types.
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as Late
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

from .model import Action, Bounds, Node, Role, State, WindowInfo
from .roles import normalize
from .system import System, app_called

if TYPE_CHECKING:
    from PIL.Image import Image

#: UIA control type ids (UIA_*ControlTypeId) to their programmatic names, as the role table spells them.
CONTROL_TYPES: dict[int, str] = {
    50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Hyperlink",
    50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu", 50010: "MenuBar", 50011: "MenuItem",
    50012: "ProgressBar", 50013: "RadioButton", 50014: "ScrollBar", 50015: "Slider", 50016: "Spinner",
    50017: "StatusBar", 50018: "Tab", 50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50022: "ToolTip",
    50023: "Tree", 50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb", 50028: "DataGrid",
    50029: "DataItem", 50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane", 50034: "Header",
    50035: "HeaderItem", 50036: "Table", 50037: "TitleBar", 50038: "Separator", 50039: "SemanticZoom",
    50040: "AppBar",
}

#: Friendlier app names for common executables, so skills can say app "File Explorer".
APP_NAMES = {
    "explorer": "File Explorer", "notepad": "Notepad", "msedge": "Microsoft Edge", "chrome": "Google Chrome",
    "firefox": "Firefox", "outlook": "Outlook", "olk": "Outlook", "winword": "Word", "excel": "Excel",
    "powerpnt": "PowerPoint", "systemsettings": "Settings", "calculatorapp": "Calculator", "calc": "Calculator",
    "mspaint": "Paint", "teams": "Teams", "ms-teams": "Teams", "slack": "Slack", "code": "Visual Studio Code",
    "windowsterminal": "Terminal", "cmd": "Command Prompt", "powershell": "PowerShell", "taskmgr": "Task Manager",
}

#: Toggle states (UIA ToggleState) and expand states (ExpandCollapseState).
TOGGLE_ON, TOGGLE_OFF = 1, 0
EXPANDED, COLLAPSED, PARTLY, LEAF = 1, 0, 2, 3

MAX_NODES = 4000


@dataclass
class RawElement:
    """One UIA element as read from a cache request. `live` is the backend's handle to act on it."""

    control_type: int
    name: str = ""
    automation_id: str = ""
    class_name: str = ""
    rect: tuple[float, float, float, float] | None = None   # left, top, right, bottom in physical pixels
    enabled: bool = True
    focused: bool = False
    offscreen: bool = False
    password: bool = False
    value: str | None = None
    read_only: bool = False
    toggle: int | None = None
    expand: int | None = None
    selected: bool | None = None
    default: bool = False                    # the button Enter presses
    patterns: frozenset[str] = frozenset()   # invoke, value, toggle, select, expand, scroll
    children: list["RawElement"] = field(default_factory=list)
    live: Any = None


@dataclass
class RawWindow:
    handle: int
    title: str
    exe: str
    rect: tuple[float, float, float, float] | None = None
    focused: bool = False
    modal: bool = False
    minimized: bool = False
    pid: int = 0
    kind: int = 50032                        # its control type
    cls: str = ""


#: Untitled windows that belong to the system, not to an open menu or list.
_NOT_POPUPS = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "Windows.UI.Core.CoreWindow", "IME", "MSCTFIME UI", "tooltips_class32"}


class Backend(Protocol):
    def top_windows(self) -> list[RawWindow]: ...
    def tree(self, handle: int, depth: int | None = None) -> RawElement: ...
    def perform(self, live: Any, action: Action, value: str | None) -> None: ...


def app_name(exe: str) -> str:
    stem = os.path.splitext(re.split(r"[\\/]", exe or "")[-1])[0]   # Windows paths, on any OS
    return APP_NAMES.get(stem.lower(), stem[:1].upper() + stem[1:] if stem else "")


_ID_SAFE = re.compile(r"[^A-Za-z0-9_.\-]+")


def _segment(raw: RawElement, index: int) -> str:
    """One step of a node id: the AutomationId when the app gives one, else control type + sibling index."""
    aid = _ID_SAFE.sub("_", raw.automation_id).strip("_")[:40]
    kind = CONTROL_TYPES.get(raw.control_type, str(raw.control_type))
    return f"{kind}.{aid}" if aid else f"{kind}{index}"


def _role(raw: RawElement, parent: Role | None) -> tuple[Role, str]:
    native = CONTROL_TYPES.get(raw.control_type, f"ControlType{raw.control_type}")
    role = normalize("windows", native, parent)
    # A window inside a window is a dialog (the gate reads dialogs).
    if role is Role.WINDOW and parent is not None:
        role = Role.DIALOG
    # A Windows toggle switch is a Button with the Toggle pattern; it acts as one.
    if role is Role.BUTTON and "toggle" in raw.patterns:
        role = Role.CHECKBOX
    # A list item that can only be toggled (a check list) acts as a checkbox.
    if role is Role.LIST_ITEM and "toggle" in raw.patterns and "select" not in raw.patterns:
        role = Role.CHECKBOX
    return role, native


def _actions(raw: RawElement) -> frozenset[Action]:
    acts: set[Action] = set()
    p = raw.patterns
    if "invoke" in p:
        acts.add(Action.INVOKE)
    if "value" in p and not raw.read_only and not raw.password:
        acts.add(Action.SET_VALUE)
    if "toggle" in p:
        acts.add(Action.TOGGLE)
    if "select" in p:
        acts.add(Action.SELECT)
    if "expand" in p and raw.expand != LEAF:
        acts.update((Action.EXPAND, Action.COLLAPSE))
    if "scroll" in p:
        acts.add(Action.SCROLL_INTO_VIEW)
    if raw.enabled and (acts or raw.control_type in (50004, 50030)):   # Edit and Document take focus
        acts.add(Action.FOCUS)
    return frozenset(acts)


class Windows(System):
    """Give it a backend and an input: the real ones on Windows, made-up ones in tests."""

    name = "windows"

    def __init__(self, backend: Backend | None = None, input: Any = None, max_nodes: int = MAX_NODES) -> None:
        if input is None:
            input = Input()                     # before the first window is read: it makes positions true pixels
        self.input = input
        self.backend = backend or UIABackend()
        self.max_nodes = max_nodes
        self._live: dict[str, dict[str, Any]] = {}   # window id -> node id -> live element (from the last read)
        self._lock = threading.Lock()

    @staticmethod
    def _handle(window_id: str) -> int:
        return int(window_id.removeprefix("hwnd"))

    def windows(self) -> list[WindowInfo]:
        out = []
        for w in self.backend.top_windows():
            popup = not w.title.strip()
            if popup and (w.cls in _NOT_POPUPS or not w.rect or w.rect[2] - w.rect[0] < 8 or w.rect[3] - w.rect[1] < 8):
                continue
            app = app_name(w.exe)
            if app == "PowerShell" and w.cls.startswith(("WindowsForms", "HwndWrapper")):
                app = w.title                        # a script's own window, not a place to type commands
            out.append(WindowInfo(f"hwnd{int(w.handle)}", w.title, app_called(app, w.title), self._bounds(w.rect), focused=w.focused, modal=w.modal,
                                  popup=popup, minimized=w.minimized, pid=w.pid))
        out.sort(key=lambda w: w.minimized)
        return out

    @staticmethod
    def _bounds(rect: tuple[float, float, float, float] | None) -> Bounds | None:
        if not rect:
            return None
        left, top, right, bottom = rect
        return Bounds(left, top, max(0.0, right - left), max(0.0, bottom - top))

    def tree(self, window_id: str) -> Node:
        raw = self.backend.tree(self._handle(window_id), None)
        live: dict[str, Any] = {}
        count = [0]

        def convert(r: RawElement, node_id: str, parent: Role | None) -> Node:
            count[0] += 1
            role, native = _role(r, parent)
            checked = None
            if role in (Role.CHECKBOX, Role.RADIO) or r.toggle is not None:
                checked = (r.toggle == TOGGLE_ON) if r.toggle is not None else bool(r.selected)
            expanded = None if r.expand in (None, LEAF) else r.expand in (EXPANDED, PARTLY)
            node = Node(
                node_id=node_id, role=role, name=(r.name or "").strip(),
                value=None if r.password else r.value,
                description="password" if r.password else "",
                state=State(enabled=r.enabled, focused=r.focused, selected=bool(r.selected), checked=checked,
                            expanded=expanded, read_only=r.read_only, offscreen=r.offscreen, default=r.default),
                bounds=self._bounds(r.rect), actions=_actions(r), native_role="PasswordBox" if r.password else native,
            )
            live[node_id] = r.live
            seen: dict[str, int] = {}
            per_type: dict[int, int] = {}
            for child in r.children:
                if count[0] >= self.max_nodes:
                    break
                kind_index = per_type.get(child.control_type, 0)
                per_type[child.control_type] = kind_index + 1
                seg = _segment(child, kind_index)
                n = seen.get(seg, 0)
                seen[seg] = n + 1
                node.children.append(convert(child, f"{node_id}/{seg}" + (f"#{n}" if n else ""), role))
            return node

        root = convert(raw, "w", None)
        with self._lock:
            self._live[window_id] = live
        return root

    def perform(self, window_id: str, node_id: str, action: Action, value: str | None = None) -> None:
        with self._lock:
            live = self._live.get(window_id, {}).get(node_id)
        if live is None:
            raise KeyError(f"{node_id} isn't in the last read of this window")
        self.backend.perform(live, action, value)

    def focus(self, window_id: str) -> None:
        self.input.focus(self._handle(window_id))

    def pointer(self) -> tuple[int, int]:
        return self.input.pointer()

    def click(self, x: float, y: float, button: str = "left", times: int = 1) -> None:
        self.input.click(x, y, button, times)

    def drag(self, x: float, y: float, to_x: float, to_y: float) -> None:
        self.input.drag(x, y, to_x, to_y)

    def scroll(self, x: float, y: float, notches: int) -> None:
        self.input.scroll(x, y, notches)

    def type(self, text: str) -> None:
        self.input.type(text)

    def press(self, mods: list[str], key: str) -> None:
        self.input.press(mods, key)

    def held(self) -> list[str]:
        return self.input.held()

    def let_go(self, mods: list[str]) -> None:
        self.input.let_go(mods)

    def grab(self, area: Bounds | None) -> tuple["Image", Bounds]:
        from PIL import ImageGrab
        g = ctypes.windll.user32.GetSystemMetrics
        whole = Bounds(g(76), g(77), g(78), g(79))   # every screen together
        if area is None:
            area = whole
        x, y = max(whole.x, area.x), max(whole.y, area.y)
        r, b = min(whole.right, area.right), min(whole.bottom, area.bottom)
        return ImageGrab.grab(bbox=(int(x), int(y), int(r), int(b)), all_screens=True), Bounds(int(x), int(y), int(r) - int(x), int(b) - int(y))

    def open_app(self, name: str) -> None:
        """Open what the Start menu would open for this name."""
        script = "Get-StartApps | ForEach-Object { $_.Name + [char]9 + $_.AppID }"
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "[Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script],
                             capture_output=True, text=True, encoding="utf-8", timeout=30, creationflags=0x08000000).stdout
        apps = [tuple(x.split("\t", 1)) for x in out.splitlines() if "\t" in x]
        want = name.lower().strip()
        best = [a for a in apps if a[0].lower() == want] or sorted((a for a in apps if want in a[0].lower()), key=lambda a: len(a[0]))
        if not best:
            raise RuntimeError(f"the Start menu has no app called {name}")
        subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{best[0][1].strip()}"])

    def open_file(self, path: str) -> None:
        os.startfile(path)                           # type: ignore[attr-defined]


# ----- the real backend (Windows only) ------------------------------------------------------


_stays: Any = None


def _keep_com() -> None:
    """Keep COM set up for as long as the program runs. It goes with the last thread that set it up, and an object of Windows' that Python lets go of after that takes the whole program down."""
    global _stays
    if _stays is None:
        cookie = ctypes.c_void_p()
        ctypes.WinDLL("ole32").CoIncrementMTAUsage(ctypes.byref(cookie))
        _stays = cookie


class UIABackend:
    """Windows UI Automation through comtypes. Every COM call runs on one thread of its own."""

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("UI Automation only exists on Windows")
        self._new_thread()

    def _new_thread(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="aura-uia")
        self._pool.submit(self._init).result(timeout=60)      # the first time, comtypes writes its bindings

    # everything below runs on the UIA thread
    def _init(self) -> None:
        _keep_com()
        sys.coinit_flags = 0                          # type: ignore[attr-defined]  # or importing comtypes sets this thread up the other way
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
        except OSError:
            pass                                      # already set up
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA  # noqa: N814
        self.UIA = UIA
        self.uia = comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)
        self._props = {
            "value": UIA.UIA_ValueValuePropertyId, "read_only": UIA.UIA_ValueIsReadOnlyPropertyId,
            "toggle": UIA.UIA_ToggleToggleStatePropertyId,
            "expand": UIA.UIA_ExpandCollapseExpandCollapseStatePropertyId,
            "selected": UIA.UIA_SelectionItemIsSelectedPropertyId,
        }
        self._has = {
            "invoke": UIA.UIA_IsInvokePatternAvailablePropertyId, "value": UIA.UIA_IsValuePatternAvailablePropertyId,
            "toggle": UIA.UIA_IsTogglePatternAvailablePropertyId,
            "select": UIA.UIA_IsSelectionItemPatternAvailablePropertyId,
            "expand": UIA.UIA_IsExpandCollapsePatternAvailablePropertyId,
            "scroll": UIA.UIA_IsScrollItemPatternAvailablePropertyId,
        }
        base = [UIA.UIA_ControlTypePropertyId, UIA.UIA_NamePropertyId, UIA.UIA_AutomationIdPropertyId,
                UIA.UIA_ClassNamePropertyId, UIA.UIA_BoundingRectanglePropertyId, UIA.UIA_IsEnabledPropertyId,
                UIA.UIA_HasKeyboardFocusPropertyId, UIA.UIA_IsOffscreenPropertyId, UIA.UIA_IsPasswordPropertyId,
                UIA.UIA_NativeWindowHandlePropertyId, UIA.UIA_ProcessIdPropertyId]
        self._msaa = getattr(UIA, "UIA_LegacyIAccessibleStatePropertyId", 30096)
        base.append(self._msaa)
        self._modal = getattr(UIA, "UIA_WindowIsModalPropertyId", 30077)
        base.append(self._modal)
        self._tree_props = base + list(self._props.values()) + list(self._has.values())

    def _run(self, fn, *args, wait: float = 40):
        """Some programs hold the call until a box they opened is closed. Leave that call
        waiting on its own thread and carry on with a new one."""
        f = self._pool.submit(fn, *args)
        try:
            return f.result(timeout=wait)
        except Late:
            self._pool.shutdown(wait=False)
            self._new_thread()
            if fn == self._perform:
                return None
            raise RuntimeError("that program isn't answering") from None

    def _cache(self, scope: int):
        cr = self.uia.CreateCacheRequest()
        for pid in self._tree_props:
            cr.AddProperty(pid)
        cr.TreeScope = scope
        cr.TreeFilter = self.uia.ControlViewCondition
        cr.AutomationElementMode = self.UIA.AutomationElementMode_Full
        return cr

    def top_windows(self) -> list[RawWindow]:
        return self._run(self._top_windows)

    def _top_windows(self) -> list[RawWindow]:
        UIA, u32 = self.UIA, ctypes.windll.user32
        root = self.uia.GetRootElement()
        arr = root.FindAllBuildCache(UIA.TreeScope_Children, self.uia.CreateTrueCondition(), self._cache(UIA.TreeScope_Element))
        fg = u32.GetForegroundWindow()
        out = []
        for i in range(arr.Length if arr else 0):
            el = arr.GetElement(i)
            hwnd = int(el.CachedNativeWindowHandle or 0)
            small = bool(hwnd and u32.IsIconic(hwnd))
            if not hwnd or el.CachedIsOffscreen and not small or _cloaked(hwnd):
                continue
            r, pid = el.CachedBoundingRectangle, int(el.CachedProcessId or 0)
            out.append(RawWindow(hwnd, el.CachedName or "", _exe(pid), (r.left, r.top, r.right, r.bottom), focused=(hwnd == fg),
                                 modal=_ok(el.GetCachedPropertyValue(self._modal)) is True, minimized=small, pid=pid,
                                 kind=int(el.CachedControlType), cls=el.CachedClassName or ""))
        return out

    def tree(self, handle: int, depth: int | None = None) -> RawElement:
        try:
            return self._run(self._tree, handle, depth)
        except Exception as e:
            if type(e).__name__ == "COMError":       # closed while it was read
                raise KeyError("that window is gone") from None
            raise

    def _tree(self, handle: int, depth: int | None) -> RawElement:
        UIA = self.UIA
        el = self.uia.ElementFromHandle(handle)
        cached = el.BuildUpdatedCache(self._cache(UIA.TreeScope_Subtree))
        budget = [MAX_NODES]

        def raw(e, level: int) -> RawElement:
            budget[0] -= 1
            r = e.CachedBoundingRectangle
            vals = {k: _ok(e.GetCachedPropertyValue(p)) for k, p in self._props.items()}
            patterns = frozenset(k for k, p in self._has.items() if _ok(e.GetCachedPropertyValue(p)) is True)
            password = bool(e.CachedIsPassword)
            kind, msaa = int(e.CachedControlType), _ok(e.GetCachedPropertyValue(self._msaa))
            if kind == 50030 and not password and not vals["value"]:
                vals["value"] = self._document_text(e)
            node = RawElement(
                control_type=kind, name=e.CachedName or "",
                automation_id=e.CachedAutomationId or "", class_name=e.CachedClassName or "",
                rect=(r.left, r.top, r.right, r.bottom), enabled=bool(e.CachedIsEnabled),
                focused=bool(e.CachedHasKeyboardFocus), offscreen=bool(e.CachedIsOffscreen), password=password,
                value=None if password or not isinstance(vals["value"], str) else vals["value"],
                read_only=vals["read_only"] is True and "value" in patterns,   # UIA's default is True
                toggle=vals["toggle"] if isinstance(vals["toggle"], int) and "toggle" in patterns else None,
                expand=vals["expand"] if isinstance(vals["expand"], int) and "expand" in patterns else None,
                selected=vals["selected"] if isinstance(vals["selected"], bool) else None,
                default=isinstance(msaa, int) and bool(msaa & 0x100) and kind == 50000, patterns=patterns, live=e)
            if depth is None or level < depth:
                kids = e.GetCachedChildren()
                for i in range(kids.Length if kids else 0):
                    if budget[0] <= 0:
                        break
                    node.children.append(raw(kids.GetElement(i), level + 1))
            return node

        return raw(cached, 0)

    def _document_text(self, e: Any) -> str | None:
        """Word and the like keep their text behind another door than a plain box does."""
        UIA = self.UIA
        try:
            p = e.GetCurrentPattern(UIA.UIA_TextPatternId)
            return p.QueryInterface(UIA.IUIAutomationTextPattern).DocumentRange.GetText(20_000).replace("\r", "\n") if p else None
        except Exception:  # noqa: BLE001 - no text to read this way
            return None

    def perform(self, live: Any, action: Action, value: str | None) -> None:
        try:
            self._run(self._perform, live, action, value, wait=4)
        except Exception as e:
            if type(e).__name__ == "COMError":
                raise RuntimeError(f"the program refused ({e.args[1] if len(e.args) > 1 else e})") from None
            raise

    def _perform(self, e, action: Action, value: str | None) -> None:
        UIA = self.UIA

        def pattern(pid, iface):
            return e.GetCurrentPattern(pid).QueryInterface(iface)

        if action is Action.INVOKE:
            # In older kinds of program Invoke only returns once a dialog it opened is closed, and until
            # then the program answers nothing else. A posted click returns at once.
            made_with, hwnd = str(e.CurrentFrameworkId or ""), int(e.CurrentNativeWindowHandle or 0)
            if made_with in ("WinForm", "Win32") and hwnd and int(e.CurrentControlType) == 50000:
                ctypes.windll.user32.PostMessageW(ctypes.c_void_p(hwnd), 0x00F5, 0, 0)      # BM_CLICK
                return
            if made_with == "WinForm":
                raise RuntimeError("this control needs the mouse")
            pattern(UIA.UIA_InvokePatternId, UIA.IUIAutomationInvokePattern).Invoke()
        elif action is Action.SET_VALUE:
            pattern(UIA.UIA_ValuePatternId, UIA.IUIAutomationValuePattern).SetValue(value or "")
        elif action is Action.TOGGLE:
            pattern(UIA.UIA_TogglePatternId, UIA.IUIAutomationTogglePattern).Toggle()
        elif action is Action.SELECT:
            pattern(UIA.UIA_SelectionItemPatternId, UIA.IUIAutomationSelectionItemPattern).Select()
        elif action is Action.EXPAND:
            pattern(UIA.UIA_ExpandCollapsePatternId, UIA.IUIAutomationExpandCollapsePattern).Expand()
        elif action is Action.COLLAPSE:
            pattern(UIA.UIA_ExpandCollapsePatternId, UIA.IUIAutomationExpandCollapsePattern).Collapse()
        elif action is Action.SCROLL_INTO_VIEW:
            pattern(UIA.UIA_ScrollItemPatternId, UIA.IUIAutomationScrollItemPattern).ScrollIntoView()
        elif action is Action.FOCUS:
            e.SetFocus()
        else:
            raise ValueError(f"unsupported action {action}")

    def close(self) -> None:
        self._pool.shutdown(wait=False)


def _ok(v):
    """UIA answers 'not supported' with a special COM object; treat anything that isn't plain data as missing."""
    return v if isinstance(v, (str, int, float, bool)) else None


def _exe(pid: int) -> str:
    if not pid:
        return ""
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(len(buf))
        if k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        k32.CloseHandle(h)


def _cloaked(hwnd: int) -> bool:
    """A window Windows keeps but doesn't show, like a suspended app."""
    v = ctypes.c_int(0)
    try:
        ctypes.windll.dwmapi.DwmGetWindowAttribute(ctypes.c_void_p(hwnd), 14, ctypes.byref(v), 4)
    except OSError:
        return False
    return bool(v.value)


# ----- mouse and keyboard (Windows only) -----------------------------------------------------

VK = {"enter": 0x0D, "tab": 0x09, "escape": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
      "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "ctrl": 0x11, "shift": 0x10, "alt": 0x12, "cmd": 0x5B,
      **{f"f{n}": 0x6F + n for n in range(1, 13)}}
#: Keys that share a code with the number pad and need the "extended" mark.
_EXTENDED = {0x2E, 0x26, 0x28, 0x25, 0x27, 0x24, 0x23, 0x21, 0x22, 0x5B}


class _Mouse(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("data", ctypes.c_ulong), ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.c_size_t)]


class _Key(ctypes.Structure):
    _fields_ = [("vk", ctypes.c_ushort), ("scan", ctypes.c_ushort), ("flags", ctypes.c_ulong), ("time", ctypes.c_ulong), ("extra", ctypes.c_size_t)]


class _Either(ctypes.Union):
    _fields_ = [("mouse", _Mouse), ("key", _Key)]


class _Event(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ulong), ("u", _Either)]


class _Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def key_events(text: str) -> list[tuple[int, int, int]]:
    """(vk, scan, flags) for typing text as text, whatever the keyboard's layout is."""
    out = []
    for ch in text.replace("\r\n", "\n"):
        if ch in "\n\t":
            vk = VK["enter"] if ch == "\n" else VK["tab"]
            out += [(vk, 0, 0), (vk, 0, 2)]
            continue
        units = ch.encode("utf-16-le")
        for k in range(0, len(units), 2):
            unit = units[k] | units[k + 1] << 8
            out += [(0, unit, 4), (0, unit, 6)]
    return out


class Input:
    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("this mouse and keyboard layer is for Windows")
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        try:
            self.u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))    # real pixels on every screen, whatever its zoom
        except (AttributeError, OSError):
            self.u.SetProcessDPIAware()

    def _send(self, events: list[_Event]) -> None:
        n = self.u.SendInput(len(events), (_Event * len(events))(*events), ctypes.sizeof(_Event))
        if n != len(events):
            raise RuntimeError("Windows blocked the input. The window in front may be running as administrator")

    def _mouse(self, flags: int, data: int = 0) -> None:
        e = _Event(kind=0)
        e.u.mouse = _Mouse(0, 0, data & 0xFFFFFFFF, flags, 0, 0)
        self._send([e])

    def _keys(self, keys: list[tuple[int, int, int]]) -> None:
        out = []
        for vk, scan, flags in keys:
            e = _Event(kind=1)
            e.u.key = _Key(vk, scan, flags | (1 if vk in _EXTENDED else 0), 0, 0)
            out.append(e)
        if out:
            self._send(out)

    def pointer(self) -> tuple[int, int]:
        p = _Point()
        self.u.GetCursorPos(ctypes.byref(p))
        return p.x, p.y

    def click(self, x: float, y: float, button: str, times: int) -> None:
        self.u.SetCursorPos(int(x), int(y))
        time.sleep(0.03)
        down, up = (0x08, 0x10) if button == "right" else (0x02, 0x04)
        for _ in range(times):
            self._mouse(down)
            self._mouse(up)
            time.sleep(0.04)

    def drag(self, x: float, y: float, to_x: float, to_y: float) -> None:
        self.u.SetCursorPos(int(x), int(y))
        time.sleep(0.05)
        self._mouse(0x02)
        for k in range(1, 16):
            self.u.SetCursorPos(int(x + (to_x - x) * k / 15), int(y + (to_y - y) * k / 15))
            self._mouse(0x01)                        # a move event, so programs notice
            time.sleep(0.015)
        self._mouse(0x04)

    def scroll(self, x: float, y: float, notches: int) -> None:
        self.u.SetCursorPos(int(x), int(y))
        for _ in range(abs(notches)):
            self._mouse(0x0800, -120 if notches > 0 else 120)
            time.sleep(0.01)

    def type(self, text: str) -> None:
        ev = key_events(text)
        for k in range(0, len(ev), 40):
            self._keys(ev[k: k + 40])
            time.sleep(0.012)                        # slow programs drop keys that come all at once

    def press(self, mods: list[str], key: str) -> None:
        vk = VK.get(key) or self.u.VkKeyScanW(ord(key)) & 0xFF
        codes = [VK[m] for m in mods] + [vk]
        self._keys([(c, 0, 0) for c in codes] + [(c, 0, 2) for c in reversed(codes)])

    def held(self) -> list[str]:
        return [m for m in ("ctrl", "shift", "alt", "cmd") if self.u.GetAsyncKeyState(VK[m]) & 0x8000 or m == "cmd" and self.u.GetAsyncKeyState(0x5C) & 0x8000]

    def let_go(self, mods: list[str]) -> None:
        self._keys([(vk, 0, 2) for m in mods for vk in {"ctrl": (0xA2, 0xA3), "shift": (0xA0, 0xA1), "alt": (0xA4, 0xA5), "cmd": (0x5B, 0x5C)}[m]])

    def focus(self, hwnd: int) -> None:
        if self.u.IsIconic(hwnd):
            self.u.ShowWindow(hwnd, 9)
        if self.u.GetForegroundWindow() == hwnd:
            return
        self.u.SetForegroundWindow(hwnd)
        if self.u.GetForegroundWindow() != hwnd:     # Windows only lets the program with the latest input switch: send an empty mouse event
            self._mouse(0)
            self.u.SetForegroundWindow(hwnd)
        end = time.monotonic() + 1
        while self.u.GetForegroundWindow() != hwnd and time.monotonic() < end:
            time.sleep(0.02)
        if self.u.GetForegroundWindow() != hwnd:
            raise RuntimeError("Windows wouldn't bring that window to the front")
