"""The bubble on a Mac: a see-through panel over the whole screen, on every desktop, that never takes the program in front away."""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import signal
import threading
import time
from typing import Any, Callable

import AppKit
import objc
import Quartz
import WebKit
from Foundation import NSURL, NSActivityUserInitiatedAllowingIdleSystemSleep, NSObject, NSProcessInfo, NSURLRequest, NSRunLoop, NSRunLoopCommonModes, NSTimer
from PyObjCTools import AppHelper

from ..desktop.model import Bounds
from .shell import Stage

_EDIT = {"v": "paste:", "c": "copy:", "x": "cut:", "a": "selectAll:", "z": "undo:"}


class AuraPanel(AppKit.NSPanel):
    stage = None

    def canBecomeKeyWindow(self) -> bool:
        return bool(self.stage and self.stage.typing)

    def canBecomeMainWindow(self) -> bool:
        return False

    def performKeyEquivalent_(self, e: Any) -> bool:
        # there is no menu bar to bring these
        if e.modifierFlags() & AppKit.NSEventModifierFlagCommand and (do := _EDIT.get((e.charactersIgnoringModifiers() or "").lower())):
            return bool(AppKit.NSApp.sendAction_to_from_(do, None, self))
        return bool(objc.super(AuraPanel, self).performKeyEquivalent_(e))


def _files(info: Any) -> list[str]:
    """The files somebody drags: their places, which a page itself is never told."""
    urls = info.draggingPasteboard().readObjectsForClasses_options_([NSURL], {AppKit.NSPasteboardURLReadingFileURLsOnlyKey: True}) or []
    return [str(u.path()) for u in urls if u.isFileURL()]


class AuraWeb(WebKit.WKWebView):
    stage = None
    full = False

    def acceptsFirstMouse_(self, e: Any) -> bool:
        return True

    def draggingEntered_(self, info: Any) -> int:
        return AppKit.NSDragOperationCopy if _files(info) else objc.super(AuraWeb, self).draggingEntered_(info)

    def draggingUpdated_(self, info: Any) -> int:
        return AppKit.NSDragOperationCopy if _files(info) else objc.super(AuraWeb, self).draggingUpdated_(info)

    def prepareForDragOperation_(self, info: Any) -> bool:
        return True if _files(info) else bool(objc.super(AuraWeb, self).prepareForDragOperation_(info))

    def performDragOperation_(self, info: Any) -> bool:
        paths = _files(info)
        if paths and self.stage is not None:
            self.stage.dropped(paths, self.full)
            return True
        return bool(objc.super(AuraWeb, self).performDragOperation_(info))

    def concludeDragOperation_(self, info: Any) -> None:
        if not _files(info):
            objc.super(AuraWeb, self).concludeDragOperation_(info)


class AuraBridge(NSObject):
    stage = None

    def userContentController_didReceiveScriptMessage_(self, c: Any, m: Any) -> None:
        self.stage.heard(_plain(m.body()))

    def tick_(self, t: Any) -> None:
        self.stage.tick()

    def applicationShouldHandleReopen_hasVisibleWindows_(self, app: Any, seen: bool) -> bool:
        self.stage.open_full()                       # its icon was pressed again
        return False

    def quit_(self, sender: Any) -> None:
        self.stage.close()

    def windowWillClose_(self, n: Any) -> None:
        self.stage.full_closed()

    def moved_(self, n: Any) -> None:
        self.stage.go_to(self.stage.screen)


def _paper(look: Any) -> Any:
    """The page's own background, light or dark, so that nothing flashes before it is drawn."""
    dark = "Dark" in str(look.name())
    r, g, b = (0x0c, 0x17, 0x16) if dark else (0xf6, 0xf8, 0xf7)
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(r / 255, g / 255, b / 255, 1)


def _menu() -> Any:
    """Just enough of a menu: hide, close, quit, and what every text box needs."""
    bar = AppKit.NSMenu.alloc().init()
    for name, rows in (("Aura", (("Hide Aura", "hide:", "h"), ("Close the window", "performClose:", "w"), ("Quit Aura", "quit:", "q"))),
                       ("Edit", (("Undo", "undo:", "z"), ("Cut", "cut:", "x"), ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")))):
        top, m = AppKit.NSMenuItem.alloc().init(), AppKit.NSMenu.alloc().initWithTitle_(name)
        for title, do, k in rows:
            m.addItemWithTitle_action_keyEquivalent_(title, do, k)
        top.setSubmenu_(m)
        bar.addItem_(top)
    return bar


def _plain(x: Any) -> Any:
    if hasattr(x, "keys"):
        return {str(k): _plain(x[k]) for k in x.keys()}
    if isinstance(x, (str, int, float, bool)) or x is None:
        return x
    return [_plain(v) for v in x]


class MacStage(Stage):
    keys = "Option Space"

    def __init__(self, app: Any, url: str) -> None:
        super().__init__(app, url)
        a = AppKit.NSApplication.sharedApplication()
        a.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)      # no icon in the Dock, and never the program in front
        self._awake = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(NSActivityUserInitiatedAllowingIdleSystemSleep, "the bubble moves")
        self.screen = AppKit.NSScreen.screens()[0]
        style = AppKit.NSWindowStyleMaskBorderless | AppKit.NSWindowStyleMaskNonactivatingPanel
        p = self.panel = AuraPanel.alloc().initWithContentRect_styleMask_backing_defer_(self.screen.frame(), style, AppKit.NSBackingStoreBuffered, False)
        p.stage = self
        p.setTitle_("Aura · bubble")
        p.setOpaque_(False)
        p.setBackgroundColor_(AppKit.NSColor.clearColor())
        p.setHasShadow_(False)
        p.setLevel_(AppKit.NSStatusWindowLevel)
        p.setHidesOnDeactivate_(False)
        p.setReleasedWhenClosed_(False)
        if not _can_leave_out():                     # an older macOS: then no program's pictures show the bubble, not even the person's own
            p.setSharingType_(AppKit.NSWindowSharingNone)
        p.setIgnoresMouseEvents_(True)
        p.setCollectionBehavior_(AppKit.NSWindowCollectionBehaviorCanJoinAllSpaces | AppKit.NSWindowCollectionBehaviorFullScreenAuxiliary |
                                 AppKit.NSWindowCollectionBehaviorStationary | AppKit.NSWindowCollectionBehaviorIgnoresCycle)
        self.bridge = AuraBridge.alloc().init()
        self.bridge.stage = self
        a.setDelegate_(self.bridge)
        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        cfg.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
        cfg.userContentController().addScriptMessageHandler_name_(self.bridge, "shell")
        self.web = AuraWeb.alloc().initWithFrame_configuration_(p.contentView().bounds(), cfg)
        self.web.stage = self
        self.web.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
        self.web.setValue_forKey_(False, "drawsBackground")
        p.setContentView_(self.web)
        self._through = True
        self._want_keys = 0.0
        self.full: Any = None                        # the full window, while it is open
        app.pick_folder, app.pick_files = self.pick_folder, self.pick_files
        if app.aura.desktop is not None and hasattr(app.aura.desktop.sys, "ax"):
            app.aura.desktop.sys.without = os.getpid()       # pictures leave the bubble out

    # -- running -----------------------------------------------------------------------------------

    def run(self) -> None:
        AppKit.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(self.bridge, "moved:", AppKit.NSApplicationDidChangeScreenParametersNotification, None)
        t = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(1 / 30, self.bridge, "tick:", None, True)
        NSRunLoop.mainRunLoop().addTimer_forMode_(t, NSRunLoopCommonModes)
        # a fast hand presses sooner than the next tick, so every move of the mouse counts too
        see = AppKit.NSEventMaskMouseMoved | AppKit.NSEventMaskLeftMouseDragged
        self._moves = AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(see, lambda e: self.tick())
        # and a tap on Escape can be over before the next tick. Elsewhere macOS tells of it only once Aura may control the computer, so the ticks look as well
        self._taps = [AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(AppKit.NSEventMaskKeyDown, self._tap),
                      AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(AppKit.NSEventMaskKeyDown, self._tap)]
        self.hears = True
        self._hot = _hot_key(lambda: self.tell("toggle"))
        self.web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(self.url)))
        self.panel.orderFrontRegardless()
        threading.Thread(target=self.follow, name="aura-outline", daemon=True).start()
        for s in (signal.SIGINT, signal.SIGTERM):    # Ctrl+C in Terminal: Python hears it at the next tick
            signal.signal(s, lambda *_: self.close())
        AppKit.NSApp.run()

    def _tap(self, e: Any) -> Any:
        if e.keyCode() == 53 and not e.isARepeat():
            self.escape(time.monotonic() - max(0.0, NSProcessInfo.processInfo().systemUptime() - e.timestamp()))
        return e

    def close(self) -> None:
        self.closed.set()
        AppHelper.callAfter(self._close)

    def _close(self) -> None:
        self.panel.orderOut_(None)
        if self.full is not None:
            self.full.orderOut_(None)
        AppKit.NSApp.stop_(None)
        # it only stops once another event comes by
        AppKit.NSApp.postEvent_atStart_(AppKit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
            AppKit.NSEventTypeApplicationDefined, (0, 0), 0, 0, 0, None, 0, 0, 0), True)

    def on_main(self, fn: Callable[[], Any], wait: bool = True, done: threading.Event | None = None) -> None:
        if threading.current_thread() is threading.main_thread():
            fn()
            return
        done = done or threading.Event()

        def go() -> None:
            try:
                fn()
            finally:
                done.set()
        AppHelper.callAfter(go)
        if wait:
            done.wait(3)

    def js(self, code: str) -> None:
        self.on_main(lambda: self.web.evaluateJavaScript_completionHandler_(code, None), wait=False)

    def value(self, code: str, full: bool = False) -> Any:
        done, got = threading.Event(), []

        def back(v: Any, e: Any) -> None:
            got.append(_plain(v))
            done.set()
        self.on_main(lambda: (self.full_web if full else self.web).evaluateJavaScript_completionHandler_(code, back), wait=False)
        return got[0] if done.wait(5) else None

    # -- the full window ---------------------------------------------------------------------------------

    def open_full(self) -> None:
        self.on_main(self._open_full, wait=False)

    def _open_full(self) -> None:
        a = AppKit.NSApp
        if self.full is None:
            style = AppKit.NSWindowStyleMaskTitled | AppKit.NSWindowStyleMaskClosable | AppKit.NSWindowStyleMaskMiniaturizable | AppKit.NSWindowStyleMaskResizable | AppKit.NSWindowStyleMaskFullSizeContentView
            w = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(((0, 0), (1120, 760)), style, AppKit.NSBackingStoreBuffered, False)
            w.setReleasedWhenClosed_(False)
            w.setMinSize_((560, 420))
            w.setTitle_("Aura · window")             # Aura's hands stay off any window whose name starts like this
            w.setTitleVisibility_(AppKit.NSWindowTitleHidden)
            w.setTitlebarAppearsTransparent_(True)
            w.setBackgroundColor_(AppKit.NSColor.colorWithName_dynamicProvider_(None, _paper))
            cfg = WebKit.WKWebViewConfiguration.alloc().init()
            cfg.setWebsiteDataStore_(WebKit.WKWebsiteDataStore.nonPersistentDataStore())
            cfg.userContentController().addScriptMessageHandler_name_(self.bridge, "shell")
            web = AuraWeb.alloc().initWithFrame_configuration_(((0, 0), (1120, 760)), cfg)
            web.stage, web.full = self, True
            web.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
            web.setValue_forKey_(False, "drawsBackground")
            w.setContentView_(web)
            w.setDelegate_(self.bridge)
            w.center()
            w.setFrameAutosaveName_("AuraWindow")
            self.full, self.full_web = w, web
            web.loadRequest_(NSURLRequest.requestWithURL_(NSURL.URLWithString_(self.full_url)))
        a.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)       # with a window it is a program like any other, in the Dock and with a menu
        if a.mainMenu() is None:
            a.setMainMenu_(_menu())
            for i in a.mainMenu().itemAtIndex_(0).submenu().itemArray():
                if str(i.title()).startswith("Quit"):
                    i.setTarget_(self.bridge)
        self.full.makeKeyAndOrderFront_(None)
        a.activateIgnoringOtherApps_(True)

    def full_closed(self) -> None:
        self.full = None
        AppKit.NSApp.setActivationPolicy_(AppKit.NSApplicationActivationPolicyAccessory)
        AppKit.NSApp.deactivate()
        self.panel.orderFrontRegardless()

    def js_in(self, code: str, full: bool) -> None:
        self.on_main(lambda: (self.full_web if full else self.web).evaluateJavaScript_completionHandler_(code, None), wait=False)

    def pick_folder(self) -> str:
        return next(iter(self._choose(folder=True)), "")

    def pick_files(self) -> list[str]:
        return self._choose(folder=False)

    def _choose(self, folder: bool) -> list[str]:
        got: list[str] = []

        def ask() -> None:
            p = AppKit.NSOpenPanel.openPanel()
            p.setCanChooseDirectories_(True)
            p.setCanChooseFiles_(not folder)
            p.setAllowsMultipleSelection_(not folder)
            p.setCanCreateDirectories_(folder)
            p.setPrompt_("Use this folder" if folder else "Give to Aura")
            p.setMessage_("Pick the folder Aura may work in" if folder else "Pick what Aura should look at: files, or a folder")
            p.setLevel_(AppKit.NSStatusWindowLevel + 1)      # over the bubble's card
            AppKit.NSApp.activateIgnoringOtherApps_(True)
            if p.runModal() == AppKit.NSModalResponseOK:
                got.extend(str(u.path()) for u in p.URLs())
        self.on_main(ask, wait=False, done=(done := threading.Event()))
        done.wait(600)
        return got

    # -- where things are --------------------------------------------------------------------------------

    @staticmethod
    def _tall() -> float:
        return float(AppKit.NSScreen.screens()[0].frame().size.height)      # Cocoa counts from the bottom of the first screen, the mouse from its top

    def origin(self) -> tuple[float, float, float]:
        f = self.panel.frame()
        return f.origin.x, self._tall() - f.origin.y - f.size.height, 1.0

    def go_to(self, screen: Any) -> None:
        self.screen = screen if screen in AppKit.NSScreen.screens() else AppKit.NSScreen.screens()[0]
        self.panel.setFrame_display_(self.screen.frame(), True)
        self.place()

    def screen_for(self, b: Bounds) -> bool:
        cx, cy = b.center[0], self._tall() - b.center[1]
        for s in AppKit.NSScreen.screens():
            f = s.frame()
            if f.origin.x <= cx < f.origin.x + f.size.width and f.origin.y <= cy < f.origin.y + f.size.height:
                if s.frame() != self.panel.frame():
                    self.on_main(lambda s=s: self.go_to(s))
                return True
        return False

    def place(self, first: bool = False) -> None:
        f, v = self.screen.frame(), self.screen.visibleFrame()
        self.tell("screen", first=first, keys=self.keys, left=v.origin.x - f.origin.x, bottom=v.origin.y - f.origin.y,
                  top=f.origin.y + f.size.height - v.origin.y - v.size.height, right=f.origin.x + f.size.width - v.origin.x - v.size.width)

    # -- mouse and keys --------------------------------------------------------------------------------------

    def let_through(self, on: bool) -> None:
        if on != self._through:
            self._through = on
            self.panel.setIgnoresMouseEvents_(on)
        if self.full is not None and bool(self._clear) != bool(self.full.ignoresMouseEvents()):
            self.full.setIgnoresMouseEvents_(bool(self._clear))      # Aura's own clicks go through this window too

    def mouse(self) -> tuple[float, float, bool]:
        p = AppKit.NSEvent.mouseLocation()
        return p.x, self._tall() - p.y, bool(AppKit.NSEvent.pressedMouseButtons())

    def key_down(self) -> bool:
        return bool(Quartz.CGEventSourceKeyState(Quartz.kCGEventSourceStateHIDSystemState, 53))

    def has_keys(self) -> bool:
        return bool(self.panel.isKeyWindow() or self.full is not None and self.full.isKeyWindow() and AppKit.NSApp.isActive())

    def tick(self) -> None:
        super().tick()
        if self.typing and time.monotonic() < self._want_keys and not self.panel.isKeyWindow():
            self.take_keys(again=True)               # another program was just coming to the front

    def take_keys(self, again: bool = False) -> None:
        if not again:
            self._want_keys = time.monotonic() + 1.5
        self.panel.makeKeyWindow()
        self.panel.makeFirstResponder_(self.web)

    def give_keys_back(self) -> None:
        if self.panel.isKeyWindow():
            self.typing = False
            self.panel.orderOut_(None)               # the only way a panel gives the keyboard back to the program behind it
            self.panel.orderFrontRegardless()
        elif self.full is not None and self.full.isKeyWindow():
            AppKit.NSApp.deactivate()

    # -- the window in use ---------------------------------------------------------------------------------------

    @staticmethod
    def _rows() -> list[Any]:
        which = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
        return [r for r in Quartz.CGWindowListCopyWindowInfo(which, 0) or [] if not r.get("kCGWindowLayer") and r.get("kCGWindowAlpha", 1) > 0.05]

    def owner_at(self, x: float, y: float) -> int:
        for r in self._rows():
            b = r.get("kCGWindowBounds")
            if b and b["X"] <= x < b["X"] + b["Width"] and b["Y"] <= y < b["Y"] + b["Height"]:
                return int(r.get("kCGWindowOwnerPID", 0))
        return 0

    def boxes(self, pid: int) -> dict[int, Bounds]:
        return {int(r["kCGWindowNumber"]): Bounds(b["X"], b["Y"], b["Width"], b["Height"]) for r in self._rows() if int(r.get("kCGWindowOwnerPID", 0)) == pid and (b := r.get("kCGWindowBounds"))}

    def bounds_of(self, sys_: Any, window_id: str) -> Bounds | None:
        w = sys_._tops.get(window_id) or (sys_._ever.get(window_id),)
        if w[0] is None:
            return None
        p, s = sys_.ax.get(w[0], "AXPosition"), sys_.ax.get(w[0], "AXSize")
        if not p or not s:
            return None
        b = Bounds(p[0], p[1], s[0], s[1])
        return b if self.owner_at(*b.center) == int(window_id.split(".")[0]) else None


_KEEP: list[Any] = []


def _hot_key(do: Callable[[], None]) -> bool:
    """Option+Space from anywhere. The system hands it over by itself, so it needs no permission."""
    class Kind(ctypes.Structure):
        _fields_ = [("cls", ctypes.c_uint32), ("kind", ctypes.c_uint32)]

    class Id(ctypes.Structure):
        _fields_ = [("sig", ctypes.c_uint32), ("id", ctypes.c_uint32)]
    try:
        c = ctypes.CDLL(ctypes.util.find_library("Carbon"))
        call = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)(lambda a, b, d: do() or 0)
        c.GetApplicationEventTarget.restype = ctypes.c_void_p
        c.InstallEventHandler.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
        c.RegisterEventHotKey.argtypes = [ctypes.c_uint32, ctypes.c_uint32, Id, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_void_p]
        kind, ref, at = Kind(int.from_bytes(b"keyb", "big"), 5), ctypes.c_void_p(), c.GetApplicationEventTarget()
        _KEEP.extend((c, call, kind, ref))
        return not c.InstallEventHandler(at, call, 1, ctypes.byref(kind), None, None) and not c.RegisterEventHotKey(49, 0x0800, Id(int.from_bytes(b"Aura", "big"), 1), at, 0, ctypes.byref(ref))
    except (OSError, AttributeError, TypeError):
        return False


def _can_leave_out() -> bool:
    try:
        import ScreenCaptureKit as S
        return hasattr(S, "SCScreenshotManager")
    except ImportError:
        return False


def picture_without(pid: int, x: float, y: float, w: float, h: float) -> Any:
    """A picture of part of the screen with one program's windows left out, or None where this macOS can't."""
    if not _can_leave_out():
        return None
    import ScreenCaptureKit as S
    from PIL import Image
    got: dict[str, Any] = {}

    def wait(start: Callable[[Callable[..., None]], None]) -> Any:
        done = threading.Event()

        def back(value: Any, error: Any) -> None:
            got["value"], got["error"] = value, error
            done.set()
        start(back)
        if not done.wait(8) or got.get("value") is None:
            raise RuntimeError(f"macOS took no picture of the screen: {got.get('error') or 'it gave no answer'}")
        return got["value"]
    have = wait(lambda back: S.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(False, True, back))
    cx, cy = x + w / 2, y + h / 2
    screens = list(have.displays())
    d = next((s for s in screens if (f := s.frame()).origin.x <= cx < f.origin.x + f.size.width and f.origin.y <= cy < f.origin.y + f.size.height), screens[0])
    mine = [a for a in have.applications() if a.processID() == pid]
    f = S.SCContentFilter.alloc().initWithDisplay_excludingApplications_exceptingWindows_(d, mine, [])
    c = S.SCStreamConfiguration.alloc().init()
    k = Quartz.CGDisplayModeGetPixelWidth(m) / max(1, Quartz.CGDisplayModeGetWidth(m)) if (m := Quartz.CGDisplayCopyDisplayMode(d.displayID())) else 1
    o = d.frame().origin
    c.setSourceRect_(Quartz.CGRectMake(x - o.x, y - o.y, w, h))
    c.setWidth_(int(w * k))
    c.setHeight_(int(h * k))
    c.setShowsCursor_(False)
    im = wait(lambda back: S.SCScreenshotManager.captureImageWithFilter_configuration_completionHandler_(f, c, back))
    size = (Quartz.CGImageGetWidth(im), Quartz.CGImageGetHeight(im))
    data = bytes(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(im)))
    return Image.frombuffer("RGBA", size, data, "raw", "BGRA", Quartz.CGImageGetBytesPerRow(im), 1).convert("RGB")
