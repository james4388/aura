"""Aura's own Chrome window, and the pages in it.

Aura starts Chrome with a profile of its own, so your everyday tabs and sign-ins
stay out of reach; sign in once in Aura's window for the sites it should use.
With ``attach`` in the settings it works in a Chrome you started yourself, and
only ever in tabs it opened.
"""

from __future__ import annotations

import base64
import difflib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx2
import PIL.Image

from ..models import Image
from ..tools.base import ToolError, clip
from . import link
from .cdp import CDP, CDPError, WebSocketException

if TYPE_CHECKING:
    from ..config import Config
    from ..loop import Run

VIEW = (1280, 860)
PAGE_JS = resources.files("aura.browser").joinpath("page.js").read_text(encoding="utf-8")


def find_chrome(given: str = "") -> str:
    env = os.environ.get
    if given:
        return given
    if sys.platform == "darwin":
        spots = [f"{root}/Applications/{a}" for root in ("", str(Path.home())) for a in (
            "Google Chrome.app/Contents/MacOS/Google Chrome", "Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
            "Chromium.app/Contents/MacOS/Chromium", "Brave Browser.app/Contents/MacOS/Brave Browser")]
    elif sys.platform == "win32":
        roots = [env("PROGRAMFILES", r"C:\Program Files"), env("PROGRAMFILES(X86)", r"C:\Program Files (x86)"), env("LOCALAPPDATA", "")]
        spots = [os.path.join(r, p) for p in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe",
                                              r"BraveSoftware\Brave-Browser\Application\brave.exe") for r in roots if r]
    else:
        spots = [p for n in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge") if (p := shutil.which(n))]
    for s in spots:
        if os.path.exists(s):
            return s
    raise ToolError("I found no Chrome, Edge, Brave or Chromium on this computer. Install one, or set browser.path in the settings")


_CONTROL = re.compile(r'\[(e\d+)\] ([\w ]+ "[^"]*")')


#: How long to wait for the person to press Allow in their Chrome.
ALLOW = 120
NOT_OPEN = ("Your Chrome isn't open for me yet. In Chrome, open chrome://inspect/#remote-debugging and tick \"Allow remote debugging for this browser instance\". "
            "It needs Chrome 144 or newer, and a company can have it switched off. Shall I try again?")
NO_EXTENSION = "I can't find your Chrome with the Aura extension in it. Is Chrome open, and is the extension switched on at chrome://extensions? Shall I try again?"
NOT_ALLOWED = "Chrome didn't let me in. When it asks whether to allow remote debugging, press Allow. Shall I try again?"


def _port_of(profile: str = "") -> str:
    """Where the person's running Chrome listens, once they switched that on. Chrome writes it in its own folder."""
    home = Path.home()
    for p in [Path(profile).expanduser()] if profile else [home / "Library/Application Support/Google/Chrome", Path(os.environ.get("LOCALAPPDATA", home)) / "Google/Chrome/User Data", home / ".config/google-chrome"]:
        try:
            port, path = (p / "DevToolsActivePort").read_text().split()[:2]
            with socket.create_connection(("127.0.0.1", int(port)), timeout=2):      # the file stays behind when Chrome has closed
                return f"ws://127.0.0.1:{int(port)}{path}"
        except (OSError, ValueError):
            pass
    return ""


class Browser:
    def __init__(self, cfg: "Config") -> None:
        self.cfg = cfg
        self.set = cfg.browser
        self.show: Any = None                        # the bubble, which shows where a press is going to land
        self._lock = threading.RLock()
        self._cdp: CDP | None = None
        self._proc: subprocess.Popen | None = None
        self.pages: dict[str, list[Page]] = {}       # run id -> its tabs, the current one last
        self.crashes: dict[tuple[str, str], int] = {}     # how often a page of each site crashed in one job
        self.version = ""
        self.pid = 0                                 # the browser's own program, to find its window
        self.own = False                             # whether that is the person's own Chrome, which Aura is only a guest in
        self.linked = False                          # and whether it came in through Aura's extension there, into one group of tabs
        self.given: list[str] = []                   # tabs the person put into that group for Aura
        self.instead = False                         # they said to use Aura's window after all, until Aura starts again
        self.kept: set[str] = set()                  # jobs that have ended and whose page is still open
        self.rough: dict[str, int] = {}              # and in all of them, which says how much Aura leaves off there
        self.fell: dict[str, tuple[float, str]] = {}  # when one last did, and in which tab
        self.went: dict[str, str] = {}               # why the last tab of a job went
        self.waited = 0.0                            # seconds until the person's Chrome was there

    # -- starting and stopping ---------------------------------------------------------

    @property
    def cdp(self) -> CDP:
        with self._lock:
            if self._cdp is None or self._cdp.closed:
                self.pages.clear()
                self.own = self.linked = False
                self._cdp = CDP(self._attach(self.set["attach"]) if self.set.get("attach") else self._start())
                self._ready()
            return self._cdp

    def _ready(self) -> None:
        assert self._cdp is not None
        self._cdp.listen(self._event)
        self._cdp.call("Target.setDiscoverTargets", {"discover": True})
        self.version = str(self._cdp.call("Browser.getVersion").get("product", ""))
        try:
            self.pid = next((int(p["id"]) for p in self._cdp.call("SystemInfo.getProcessInfo", timeout=5)["processInfo"] if p["type"] == "browser"), 0)
        except (CDPError, KeyError):
            self.pid = self._proc.pid if self._proc else 0

    # -- the person's own Chrome --------------------------------------------------------------

    def _be_guest(self, run: "Run") -> None:
        """With that setting on: come into the Chrome the person already uses. They let Aura in themselves, each time Aura starts; there is no way round that, and Aura looks for none."""
        want = self.cfg.own_chrome and not self.instead and not self.set.get("attach") and not self.set.get("headless")
        if self._cdp is not None and not self._cdp.closed and (self.own == want or any(not p.gone for r, t in self.pages.items() for p in t if r not in self.kept)):
            return
        if self._cdp is not None and not self._cdp.closed:
            self.close()                             # the setting was changed, and nothing of Aura's is open any more
        start, asked = time.monotonic(), False
        while want:
            if self._through_extension(run, 65 if asked else 5):      # it looks for Aura again by itself, at least once a minute
                self.waited = time.monotonic() - start
                return
            url = _port_of(self.set.get("profile", ""))
            why = NO_EXTENSION if link.installed(self.cfg.home) else NOT_OPEN
            if url:
                run.trace.add("note", text="waiting for the person to press Allow in their Chrome")
                try:
                    cdp = CDP(url, ALLOW)            # Chrome asks them now, and answers when they do
                    self.pages.clear()
                    self._cdp, self._proc, self.own, self.linked = cdp, None, True, False
                    self._ready()
                    self.waited = time.monotonic() - start
                    return
                except (OSError, TimeoutError, WebSocketException, CDPError):
                    why = NOT_ALLOWED
                    self._cdp = None
            run.trace.add("note", text=f"asked the person about their Chrome: {'the extension is not there' if why == NO_EXTENSION else 'it did not let me in' if why == NOT_ALLOWED else 'it is not open for me'}")
            said, asked = run.gate.ask(run.id, why, ["Try again", "Use Aura's own window"]), True
            if said.lower().startswith("use"):
                self.instead = True
                return
            if not said.lower().startswith("try"):
                raise ToolError("I couldn't get into the person's own Chrome, and they didn't say to use Aura's own window instead. Do what you can without a browser, and tell them.")

    def _through_extension(self, run: "Run | None" = None, wait: float = 0) -> bool:
        """Into the group of tabs that Aura's extension keeps for it. The person added that extension, so Chrome doesn't ask again."""
        home = self.cfg.home
        if link.installed(home) and not link.places(home) and wait:
            if run is not None:
                run.trace.add("note", text="waiting for the extension in the person's Chrome")
            end = time.monotonic() + wait
            while not link.places(home) and time.monotonic() < end and not (run is not None and run.stop_event.is_set()):
                time.sleep(0.1)
        if link.refresh(home):                       # Aura was updated: the extension in Chrome starts again from its new files
            old = link.places(home)
            for url in old:
                try:
                    cdp = CDP(url, 5)
                    cdp.tell("Aura.renew")
                    end = time.monotonic() + 10
                    while not set(link.places(home)) - set(old) and time.monotonic() < end:
                        time.sleep(0.05)
                    cdp.close()
                except (OSError, TimeoutError, WebSocketException, CDPError):
                    pass
        for url in link.places(home):
            try:
                cdp = CDP(url, 2)
                try:
                    cdp.call("Browser.getVersion", timeout=4)      # at once, or something is stuck there; the next one may do
                except CDPError as e:
                    if run is not None:
                        run.trace.add("note", text=f"the extension in the person's Chrome gave no answer: {clip(str(e), 200)}")
                    cdp.close()
                    raise
                self.pages.clear()
                self.given.clear()
                self._cdp, self._proc, self.own, self.linked = cdp, None, True, True
                self._ready()
                for info in cdp.call("Target.getTargets")["targetInfos"]:      # what the person gave before Aura came
                    self._follow(info)
                return True
            except (OSError, TimeoutError, WebSocketException, CDPError):
                self._cdp, self.own, self.linked = None, False, False      # a file left behind, or a Chrome another Aura is in
        return False

    @staticmethod
    def _attach(url: str) -> str:
        if url.startswith("ws"):
            return url
        try:
            return httpx2.get(url.rstrip("/") + "/json/version", timeout=10, trust_env=False).json()["webSocketDebuggerUrl"]
        except (httpx2.HTTPError, KeyError, ValueError):
            raise ToolError(f"no Chrome answers at {url}. Start it with --remote-debugging-port, or take browser.attach out of the settings") from None

    def _start(self) -> str:
        profile = self.cfg.home / "browser"
        profile.mkdir(parents=True, exist_ok=True)
        port_file = profile / "DevToolsActivePort"
        port_file.unlink(missing_ok=True)
        args = [find_chrome(self.set.get("path", "")), "--remote-debugging-port=0", f"--user-data-dir={profile}", "--no-first-run",
                "--no-default-browser-check", "--disable-features=Translate,MediaRouter", f"--window-size={VIEW[0]},{VIEW[1] + 90}", "--disable-session-crashed-bubble",
                *self.set.get("args", [])]
        if self.set.get("headless"):
            args += ["--headless=new", "--hide-scrollbars", "--disable-gpu"]
        if self.set.get("throwaway") and sys.platform == "darwin":
            args.append("--use-mock-keychain")       # nothing to keep, so no reason to ask for the keychain
        if sys.platform.startswith("linux") and os.geteuid() == 0:
            args.append("--no-sandbox")              # Chrome refuses to start as root otherwise
        self._proc = subprocess.Popen([*args, "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name == "posix")
        end = time.monotonic() + 60                  # the first start after an update can be slow
        while time.monotonic() < end:
            try:
                lines = port_file.read_text().splitlines()
            except OSError:                          # not there yet, or Windows still holds it for Chrome
                lines = []
            if len(lines) >= 2:
                return f"ws://127.0.0.1:{lines[0]}{lines[1]}"
            if self._proc.poll() is not None:
                raise ToolError("Chrome closed as soon as it started. Is Aura's Chrome window already open from another Aura?")
            time.sleep(0.05)
        raise ToolError("Chrome didn't start within a minute")

    def close(self) -> None:
        with self._lock:
            if self._cdp is not None and not self._cdp.closed:
                try:
                    if self._proc is not None:
                        self._cdp.call("Browser.close", timeout=5)
                    elif not self.own:               # in the person's Chrome what Aura opened stays: they may still need it
                        for run in list(self.pages):
                            self.close_tabs(run)
                except CDPError:
                    pass
                self._cdp.close()
            if self._proc is not None:
                try:
                    self._proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
            self._cdp = self._proc = None
            self.pid = 0

    # -- tabs ----------------------------------------------------------------------------

    def page(self, run: "Run") -> "Page":
        """The run's current tab, opened if it has none."""
        with self._lock:
            self.kept.discard(run.id)
            tabs = [p for p in self.pages.get(run.id, []) if not p.gone]
            self.pages[run.id] = tabs
            if not tabs and not (run.depth or run.background):
                self._be_guest(run)
                tabs = [*self.pages.get(run.id, []), *self._take(run)]
            went = self.went.pop(run.id, "")
            return tabs[-1] if tabs else self.open_tab(run, f"the one before is gone: {went}" if went else "it had none")

    def rest(self, run: "Run") -> None:
        """Hands off while the person does something in that tab themselves. It comes to the front, and the next step takes it up again."""
        with self._lock:
            p = next((p for p in reversed(self.pages.get(run.id, [])) if not p.gone), None)
            if p is not None:
                p.rest(show=True)

    def adopt(self, run: "Run", site: str) -> "Page | None":
        """A tab an earlier job left open on the same site, with nothing typed in it: the next job goes on in that one."""
        with self._lock:
            for old in [r for r in reversed(list(self.pages)) if r in self.kept]:
                for p in reversed(self.pages[old]):
                    if p.site == site and not (p.gone or p.given or p.typed or p.left or p.crashed):
                        self.pages[old].remove(p)
                        p.run, p.news, p.lines = run, [], []
                        self.pages.setdefault(run.id, []).append(p)
                        run.trace.add("note", text="went on in a tab that an earlier job left open")
                        return p
        return None

    def _take(self, run: "Run") -> list["Page"]:
        """The tabs the person gave Aura, for the job that has the browser now. One that was given to a job that has ended goes to the next."""
        out = []
        for old in [r for r in self.pages if r in self.kept and self.linked]:
            for p in [p for p in self.pages[old] if p.given and not p.gone]:
                self.pages[old].remove(p)
                self.given.append(p.target)
        while self.given:
            try:
                p = Page(self, self.given.pop(0), run)
                p.url = p.where() if p.cut else str(p.cmd("Runtime.evaluate", {"expression": "location.href", "returnByValue": True}, timeout=5)["result"].get("value", ""))
            except CDPError:
                continue                             # taken back meanwhile, or one of Chrome's own pages
            p.given = True
            p.news.append("This is a tab the person gave you.")
            self.pages.setdefault(run.id, []).append(p)
            out.append(p)
        return out

    def open_tab(self, run: "Run", why: str = "the model asked for one") -> "Page":
        self._be_guest(run)
        with self._lock:
            quiet = bool(run.depth or run.background)       # a helper's tab never comes to the front
            mine = next((p for p in reversed(self.pages.get(run.id, [])) if not p.gone), None)
            if self.own and not self.linked and mine is not None and not quiet:
                mine.cmd("Page.bringToFront")        # a new tab opens in the window used last: that has to be Aura's, not theirs
            t = self.cdp.call("Target.createTarget", {"url": "about:blank", "background": quiet, **({"newWindow": True} if self.own and not self.linked and (mine is None or quiet) else {})}, late=self._close_late)["targetId"]
            try:
                page = Page(self, t, run)
            except Exception:                        # a tab Aura can't work in must not stay behind: the next try opens another
                self._close_late({"targetId": t})
                run.trace.add("note", text="closed a tab it couldn't take hold of")
                raise
            if run.id not in self.pages:
                run.trace.add("browser", browser=self.version, own_window=not self.own, group=self.linked, waited=round(self.waited, 1), off=sorted(page.off))
            self.pages.setdefault(run.id, []).append(page)
            run.trace.add("note", text=f"opened a tab: {why}")      # how many there are, and why, is the first thing to know when there are too many
            return page

    def _close_late(self, got: dict[str, Any]) -> None:
        """A tab that came after Aura had stopped waiting for it, or that it can't take hold of."""
        try:
            self.cdp.call("Target.closeTarget", {"targetId": got.get("targetId", "")}, timeout=5)
        except CDPError:
            pass

    def tabs(self, run: "Run") -> list["Page"]:
        with self._lock:
            return [p for p in self.pages.get(run.id, []) if not p.gone]

    def use(self, run: "Run", n: int) -> "Page":
        with self._lock:
            tabs = sorted(self.tabs(run), key=lambda p: p.born)
            if not 1 <= n <= len(tabs):
                raise ToolError(f"there is no tab {n}; you have {len(tabs)}")
            page = tabs[n - 1]
            self.pages[run.id] = [p for p in self.pages[run.id] if p is not page] + [page]
            return page

    def close_tabs(self, run_id: str) -> None:
        with self._lock:
            for p in self.pages.pop(run_id, []):
                p.close()

    def leave_tabs(self, run_id: str) -> None:
        """A job has ended. Its page stays open where someone can see it: a form may be half filled in, and the job may go on."""
        with self._lock:
            if self.set.get("headless") or not (keep := [p for p in self.pages.get(run_id, []) if not p.gone and p.url not in ("", "about:blank")]):
                return self.close_tabs(run_id)
            for p in self.pages[run_id]:
                if p not in keep:
                    p.close()
            wanted = bool(WANTS_TABS.search(keep[-1].run.goal))
            for p in [p for p in keep[:-1] if not (p.given or p.typed or p.asked and wanted)]:
                p.close()                            # one it only came through on its way
                keep.remove(p)
            for p in keep:
                p.rest()                             # nothing of Aura's holds a page once its job is over
            self.pages[run_id] = keep
            self.kept.add(run_id)
            if not self.own:                         # its own window doesn't fill up: only the last few jobs keep theirs
                for old in [r for r in self.pages if r in self.kept and r != run_id][:-2]:
                    self.close_tabs(old)

    def _follow(self, info: dict[str, Any]) -> None:
        """A link opened a new tab: go there. Or the person gave Aura one."""
        if info.get("given") and self.linked:
            with self._lock:
                if info["targetId"] in self.given or any(t.target == info["targetId"] for tabs in self.pages.values() for t in tabs):
                    return
                self.given.append(info["targetId"])
                at = next((t for tabs in reversed(list(self.pages.values())) for t in reversed(tabs) if not t.gone and not (t.run.depth or t.run.background) and t.run.id not in self.kept), None)
                if at is not None:
                    new = self._take(at.run)
                    if new:                          # it goes on where it was, and hears of it
                        tabs = self.pages[at.run.id]
                        self.pages[at.run.id] = [*new, *[t for t in tabs if t not in new]]
                        at.news.append(f"The person gave you {'a tab' if len(new) == 1 else f'{len(new)} tabs'} of theirs. browser_tabs shows {'it' if len(new) == 1 else 'them'}.")
            return
        if not info.get("openerId") or info["type"] != "page":
            return
        with self._lock:
            for tabs in self.pages.values():
                opener = next((t for t in tabs if t.target == info["openerId"]), None)
                if opener is not None and all(t.target != info["targetId"] for t in tabs):
                    page = Page(self, info["targetId"], opener.run, rest=opener.cut == RESTING)
                    page.fresh = True
                    opener.run.trace.add("note", text="a tab came up by itself: the page opened it")
                    tabs.append(page)
                    opener.news.append("A new tab opened, and you are in it now.")
                    return

    def _event(self, method: str, p: dict[str, Any], session: str) -> None:
        if method == "Target.targetCreated":
            self._follow(p["targetInfo"])
        elif method == "Aura.lost":
            for t in [t for tabs in list(self.pages.values()) for t in tabs if t.target == p["targetId"] and not t.left and not t.gone]:
                t.cut = str(p.get("why") or "no reason given")
                t.run.trace.add("note", text=f"Chrome let go of the tab: {t.cut.replace('_', ' ')}")
        elif method in ("Target.targetDestroyed", "Target.targetCrashed"):
            if p["targetId"] in self.given:
                self.given.remove(p["targetId"])
            for tabs in list(self.pages.values()):
                for t in tabs:
                    if t.target == p["targetId"]:
                        if method == "Target.targetCrashed":      # its tab is still there and can be loaded again, by Aura or by the person
                            t.crash()
                            t.run.trace.add("crash", count=t.crashes, status=str(p.get("status", "")), code=p.get("errorCode"), off=t.had)
                        else:
                            t.gone = True
                            self.went[t.run.id] = str(p.get("why") or "it was closed").replace("_", " ")
        elif session:
            for tabs in list(self.pages.values()):
                for t in tabs:
                    if t.session == session:
                        t.event(method, p)


#: What Aura leaves off on a site after its first and its second crash, in case one of these is the cause. The settings can leave them off everywhere: browser.off.
GENTLER = ({"hear", "focus"}, {"hear", "focus", "network", "runtime"})
ONCE = 2.0                                           # seconds: tabs of one site often share one program, so what ends it ends them all
CRASHES = 3                                          # after so many in one job Aura lets go of the tab


#: Said about a site's check that a person is there. It is never Aura's to pass.
ROBOT = {"page": "This site first wants to see that a person is there. That is theirs to do: use hand_over, and then look at this same tab again. Don't load it again, don't open it in another tab, and don't look for a way round it.",
         "box": "On this page is a check that a person is there, which isn't done yet. It is theirs: when everything else is ready, use hand_over for it."}
#: Words of a request that is about the tabs themselves, so that they stay after the job.
WANTS_TABS = re.compile(r"\b(tabs?|open|opened|leave|keep|show me|m\u1edf)\b", re.I)
RESTING = "the person is working in it"
#: The page, and the parts of it that are closed off in their own root.
ROOTS = "(()=>{const out=[document],go=r=>{for(const e of r.querySelectorAll('*'))if(e.shadowRoot){out.push(e.shadowRoot);go(e.shadowRoot)}};go(document);return out})()"
#: Asks a code editor for its text, or gives it another one, through the editor's own functions: typed in, a text gets indentation and brackets the editor adds.
CODE = """function(text, add) {
  // an argument that is null doesn't get through an extension at all, hence == and !=
  const put = (was) => add ? was + text : text;
  const mon = this.closest('.monaco-editor'), cm5 = this.closest('.CodeMirror'), cm6 = this.closest('.cm-editor'), ace = this.closest('.ace_editor'), win = this.ownerDocument.defaultView;
  if (mon && win.monaco && win.monaco.editor) {
    const all = win.monaco.editor.getEditors ? win.monaco.editor.getEditors() : [], ed = all.find((e) => e.getDomNode && mon.contains(e.getDomNode()) || e.getDomNode && e.getDomNode() && e.getDomNode().contains(mon));
    const models = win.monaco.editor.getModels ? win.monaco.editor.getModels() : [], m = ed ? ed.getModel() : models.length === 1 ? models[0] : null;
    if (!m) return null;
    if (text == null) return [m.getValue(), ''];
    const want = put(m.getValue());
    if (ed) {
      if (ed.getRawOptions && ed.getRawOptions().readOnly) return [m.getValue(), 'it is read-only'];
      ed.focus(); ed.pushUndoStop(); ed.executeEdits('aura', [{range: m.getFullModelRange(), text: want}]); ed.pushUndoStop();
    } else m.setValue(want);
    return [m.getValue(), ''];
  }
  if (cm5 && cm5.CodeMirror) {
    const e = cm5.CodeMirror;
    if (text != null && e.getOption('readOnly')) return [e.getValue(), 'it is read-only'];
    if (text != null) { e.focus(); e.setValue(put(e.getValue())); }
    return [e.getValue(), ''];
  }
  if (cm6) {
    const c = cm6.querySelector('.cm-content'), v = c && (c.cmView && c.cmView.view || c.cmTile && c.cmTile.view);
    if (!v) return null;
    if (text != null && v.state.readOnly) return [v.state.doc.toString(), 'it is read-only'];
    if (text != null) { v.focus(); v.dispatch({changes: {from: 0, to: v.state.doc.length, insert: put(v.state.doc.toString())}}); }
    return [v.state.doc.toString(), ''];
  }
  if (ace && ace.env && ace.env.editor) {
    const e = ace.env.editor;
    if (text != null && e.getReadOnly()) return [e.getValue(), 'it is read-only'];
    if (text != null) { e.focus(); e.setValue(put(e.getValue()), 1); }
    return [e.getValue(), ''];
  }
  return null;
}"""
OTHERS = "URL of different extension"                # Chrome's own words, when another extension has a page of its own in the tab
LET_GO = (OTHERS, "Detached while", "Debugger is not attached", "Chrome let go of that tab")
NOT_MINE = "isn’t in the Aura group"                 # the extension's
TAKEN = "that tab was closed, or taken out of the Aura group. browser_tabs shows what you have"


class TakenBack(CDPError, ToolError):
    """A tab that isn't Aura's any more."""


def kept_out(run: "Run", url: str, others: bool) -> str:
    hands = run.aura.desktop is not None and not run.depth and not run.background and not run.aura.browser.set.get("headless")
    return (f"The tab is still open at {url or 'its page'}, but Chrome doesn't let me read or press anything in it now" +
            (", because another extension, most likely a password manager, has something of its own on this page" if others else "") +
            ". Stay with this tab: don't open the page again, in this tab or a new one. If this is where someone signs in, use hand_over and let the person do that; after it, browser_look works again once the page has moved on. "
            + ("For anything else here, use desktop_look on the browser's window, and desktop_click and desktop_type there. " if hands else "") + "To leave the page, open another address with browser_open.")


def too_many(run: "Run", site: str, n: int) -> str:
    hands = run.aura.desktop is not None and not run.depth and not run.background and not run.aura.browser.set.get("headless")
    return (f"Pages of {site} have crashed {n} times in Aura's browser, so the browser tools let go of this tab and won't open that site again in this job. What wasn't saved is gone. " +
            ("The page may hold when it is worked from outside: use desktop_look on the browser's window and desktop_click and desktop_type there, and check what arrived before you send anything again. If it crashes there too, "
             if hands else "") + "tell the person what is done and what isn't, and use hand_over so they do this part in their own browser.")


class Page:
    def __init__(self, browser: Browser, target: str, run: "Run", rest: bool = False) -> None:
        self.browser, self.target, self.run = browser, target, run
        self.born = time.monotonic()
        self.gone = False
        self.crashed = False                         # Chrome's "Aw, Snap": the tab is there, its page isn't
        self.back = False                            # it was loaded again after that, and the model doesn't know yet
        self.posted = False                          # this page is the answer to a form that was sent
        self.left = False                            # it crashed too often, so Aura let go of the tab
        self.had: list[str] = []                     # what was left off when it crashed
        self.slow = False                            # something got no answer from it, and nothing has since
        self.check = ""                              # the site wants to see that a person is there: "page" when nothing else is on it, "box" when it is one part of a form
        self.cut = ""                                # Chrome took the tab out of Aura's hands, and why; it is still open
        self.asked = False                           # a tab the model wanted beside the others, not one a link opened
        self.given = False                           # the person's own tab, which they put into Aura's group
        self.fresh = False                           # opened by a link and not looked at yet
        self.news: list[str] = []                    # things that happened since the model last looked
        self.dialog: dict[str, Any] | None = None    # an alert/confirm/prompt that is open now
        self.lines: list[str] = []                   # the page as the model last saw it
        self.controls: dict[str, str] = {}           # its refs, and what each one is
        self.moved: dict[str, str] = {}              # a ref that went, and the one the same control has now
        self.title = ""
        self.loaded: float | None = None             # when this page was loaded: a page that is sent again has the same address and another time
        self.url = ""
        self.shot: tuple[float, float, float] | None = None      # where the last picture was taken from, to find a spot in it again
        self.typed = False
        self.sent = False                            # a form was sent since the model last looked
        self.answers: set[str] = set()               # what came back each time one was
        self._world = 0
        self._heard: tuple[int, set[int]] = (0, set())
        self._places: dict[int, str] = {}            # the worlds the page's own code runs in, and the frame of each
        self._loading: dict[str, float] = {}         # what is being fetched, and since when
        self._leaving = 0.0                          # since when this page is on its way to another
        c = browser._cdp
        assert c is not None
        self.c = c
        if rest:
            self.session, self.cut = "", RESTING
            return
        try:
            self.session = c.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        except CDPError as e:
            if not (browser.linked and OTHERS in str(e)):
                raise
            self.session, self.cut = "", str(e)
            return
        self._begin()
        down = run.folder / "downloads"
        try:
            if not browser.own:                      # there it would move the person's own downloads too
                c.call("Browser.setDownloadBehavior", {"behavior": "allow", "downloadPath": str(down), "eventsEnabled": True})
        except CDPError:
            pass

    def _begin(self) -> None:
        self.cmd("Page.enable")
        self.cmd("Inspector.enable")
        self._features()
        if self.browser.set.get("headless"):
            self.cmd("Emulation.setDeviceMetricsOverride", {"width": VIEW[0], "height": VIEW[1], "deviceScaleFactor": 1, "mobile": False})
        elif "awake" not in self.off:                # Chrome draws nothing in a tab nobody looks at, and a picture of it takes half a minute or never comes. Who watches it, if only as a stamp, keeps it drawn
            try:
                self.cmd("Page.startScreencast", {"format": "jpeg", "quality": 1, "maxWidth": 16, "maxHeight": 16, "everyNthFrame": 1000})
            except CDPError:
                if self.cut:
                    raise

    def where(self) -> str:
        """The address of a tab Aura can't ask itself."""
        return next((str(t.get("url", "")) for t in self.c.call("Target.getTargets")["targetInfos"] if t["targetId"] == self.target), "")

    def rest(self, show: bool = False) -> None:
        """Let go of the tab until it is needed again."""
        if self.gone or self.left or self.crashed or self.dialog or self.cut:
            return
        try:
            if show:
                self.c.call("Aura.front", {"targetId": self.target}, timeout=5) if self.browser.linked else self.cmd("Page.bringToFront", timeout=5)
            self.cut = RESTING
            self.c.call("Target.detachFromTarget", {"sessionId": self.session}, timeout=5)
        except CDPError:
            pass

    def rejoin(self, wait: float = 4.0) -> None:
        """Chrome let go of this tab while it stayed open. Take it up again, in the same tab, as soon as Chrome lets Aura."""
        end, why, was = time.monotonic() + wait, "", self.cut
        while self.cut and not self.gone:
            try:
                self.session = self.c.call("Target.attachToTarget", {"targetId": self.target, "flatten": True})["sessionId"]
                self.cut, self._world, self.dialog, self._leaving = "", 0, None, 0.0
                self._loading.clear()
                self._begin()
                if self.cut:                         # and it is gone again already
                    continue
                if was != RESTING:
                    self.run.trace.add("note", text="took the tab up again")
                return
            except CDPError as e:
                why = str(e)
                self.cut = self.cut or why
                if NOT_MINE in why:
                    self.gone = True
            if time.monotonic() > end:
                break
            time.sleep(0.2)
        if self.gone:
            raise ToolError(TAKEN)
        try:
            self.url = self.where() or self.url
            if not (self.run.depth or self.run.background):
                self.c.call("Aura.front", {"targetId": self.target}, timeout=5)
        except CDPError:
            pass
        self.run.trace.add("note", text=f"Chrome keeps the tab closed to me: {'another extension has something on the page' if OTHERS in why else clip(why, 200)}")
        raise ToolError(kept_out(self.run, self.url, OTHERS in why))

    def _features(self) -> None:
        for what, m, a in (("runtime", "Runtime.", {}), ("network", "Network.", {})):
            self.c.call(m + ("disable" if what in self.off else "enable"), a, self.session)
        self.c.call("Emulation.setFocusEmulationEnabled", {"enabled": "focus" not in self.off}, self.session)

    def cmd(self, method: str, params: dict[str, Any] | None = None, timeout: float = 30) -> dict[str, Any]:
        got = self._ask(method, params, timeout, lambda: self.crashed or self.cut)
        if self.crashed:                             # nothing answers from a page that isn't there: don't wait for it
            raise CDPError("the page crashed")
        if self.cut and not got:
            raise CDPError("Detached while it was under way")
        return got

    def _ask(self, method: str, params: dict[str, Any] | None, timeout: float, until: Any) -> dict[str, Any]:
        try:
            return self.c.call(method, params, self.session, timeout, until=until)
        except CDPError as e:
            self.slow = self.slow or "didn't answer" in str(e)
            if self.browser.linked and NOT_MINE in str(e):       # the person took it back this very moment
                self.gone = True
                raise TakenBack(TAKEN) from None
            if self.browser.linked and not self.gone and any(x in str(e) for x in LET_GO):
                self.cut = self.cut or str(e)        # the answer can be here before the word that Chrome let go, or come without one
            raise

    # -- a page that crashes ------------------------------------------------------------------

    @property
    def site(self) -> str:
        return (re.match(r"\w+://([^/]*)", self.url) or ["", ""])[1]

    @property
    def off(self) -> set[str]:
        """What Aura leaves off on this site."""
        rough = self.browser.rough.get(self.site, 0)
        return set(self.browser.set.get("off", [])) | (GENTLER[min(rough, len(GENTLER)) - 1] if rough else set())

    @property
    def crashes(self) -> int:
        return self.browser.crashes.get((self.run.root.id, self.site), 0)

    def crash(self) -> None:
        """Only noted here: this runs where Chrome's messages come in."""
        if self.crashed or self.left:
            return
        b, now = self.browser, time.monotonic()
        when, tab = b.fell.get(self.site, (-ONCE, ""))
        same = now - when < ONCE and tab != self.target
        self.crashed, self.back, self._world, self.dialog = True, False, 0, None
        if not same:                                 # the first tab of it that says so; the others went with it
            b.fell[self.site] = now, self.target
            self.had = sorted(self.off)
            b.crashes[self.run.root.id, self.site] = self.crashes + 1
            b.rough[self.site] = b.rough.get(self.site, 0) + 1

    def _loaded_again(self) -> None:
        if self.crashed:
            self.crashed, self.back = False, True

    def _was_sent(self) -> bool:
        """Whether this page is the answer to a form. Asked of Chrome's own history where Aura doesn't hear what goes over the network."""
        if self.posted or "network" not in self.had:
            return self.posted
        try:
            h = self.c.call("Page.getNavigationHistory", {}, self.session, 5)
            return h["entries"][h["currentIndex"]].get("transitionType") == "form_submit"
        except (CDPError, KeyError, IndexError):
            return True

    def revive(self) -> None:
        """Load a crashed page again in its own tab, and tell the model. Never a form a second time, and not for ever."""
        if self.crashed and self._was_sent():
            raise ToolError("The page crashed. It was the answer to a form that was sent, and loading it again could send that twice, so I left it. "
                            "Go to the site's own page with browser_open, and see there whether the form arrived before you send anything.")
        if self.crashed:
            self.c.call("Page.reload", {}, self.session)
            if self.crashes >= CRASHES:
                self.leave()
            end = time.monotonic() + 20
            while self.crashed and time.monotonic() < end:
                time.sleep(0.05)
            if self.crashed:
                raise ToolError("The page crashed and couldn't be loaded again. Open it once more with browser_open.")
        if self.left:
            raise ToolError(too_many(self.run, self.site, self.crashes))
        self.back, self.lines = False, []
        self._features()
        raise ToolError("The page crashed and was loaded again in the same tab. What was filled in and not saved is gone, and all refs are new. If you had just pressed something, "
                        f"check whether it arrived before you press it again. This is the page now:\n{self.look()}")

    def leave(self) -> None:
        """Let go of a page that keeps crashing. It may hold when nothing but the person's kind of input reaches it."""
        self.left, self.crashed, self.back = True, False, False
        try:
            self.browser.cdp.call("Target.detachFromTarget", {"sessionId": self.session}, timeout=5)
        except CDPError:
            pass

    def input(self, method: str, params: dict[str, Any]) -> None:
        if not self.dialog and not self.gone and not self.crashed and not self.cut:
            try:
                self._ask(method, params, 30, lambda: self.dialog or self.gone or self.crashed or self.cut)
            except CDPError as e:
                if not self.gone and not self.cut:   # a click can close its own tab, or bring up something Chrome keeps Aura away from
                    if self.slow:
                        raise ToolError("The page hasn't answered for half a minute. It is still open in the same tab: look at it again with browser_look before you do anything else, and don't open it a second time.") from e
                    raise

    def close(self) -> None:
        if self.given and not self.gone:             # the person's own tab stays open; Aura only lets go of it
            self.gone = True
            self.leave()
        if not self.gone:
            self.gone = True
            try:
                self.c.call("Target.closeTarget", {"targetId": self.target}, timeout=5)
            except CDPError:
                pass

    def event(self, method: str, p: dict[str, Any]) -> None:
        if method == "Page.javascriptDialogOpening":
            if p["type"] == "alert":
                self.news.append(f'The page showed a message: "{clip(p["message"], 500)}"')
                self.cmd("Page.handleJavaScriptDialog", {"accept": True})
            elif p["type"] == "beforeunload":
                self.cmd("Page.handleJavaScriptDialog", {"accept": True})
            else:
                self.dialog = p
        elif method == "Page.javascriptDialogClosed":
            self.dialog = None
        elif method == "Runtime.executionContextCreated":
            about = p["context"].get("auxData") or {}
            if about.get("isDefault"):               # the page's own world, in each of its frames
                self._places[p["context"]["id"]] = about.get("frameId", "")
        elif method == "Runtime.executionContextDestroyed":
            self._places.pop(p["executionContextId"], None)
        elif method == "Runtime.executionContextsCleared":
            self._world = 0
            self._places.clear()
        elif method == "Inspector.targetCrashed":
            self.crash()
        elif method == "Inspector.targetReloadedAfterCrash":
            self._loaded_again()
        if method in ("Page.frameRequestedNavigation", "Page.frameScheduledNavigation") and p["frameId"] == self.target and p.get("disposition", "currentTab") == "currentTab":
            self._leaving = time.monotonic()         # said before anything is fetched, which can take a while on a busy computer
        elif method in ("Page.frameStoppedLoading", "Page.navigatedWithinDocument") and p["frameId"] == self.target or method == "Page.frameNavigated" and p["frame"]["id"] == self.target:
            self._leaving = 0.0
        if method == "Network.requestWillBeSent" and p.get("type") == "Document" and p.get("frameId") == self.target:
            self.posted = p["request"]["method"] == "POST"
            self.sent = self.sent or self.posted
        if method == "Network.requestWillBeSent" and p.get("type") in ("Document", "XHR", "Fetch", "Script"):
            self._loading[p["requestId"]] = time.monotonic()
        elif method in ("Network.loadingFinished", "Network.loadingFailed"):
            self._loading.pop(p["requestId"], None)
        elif method == "Page.downloadWillBegin":
            self.news.append(f"Downloading {p.get('suggestedFilename', 'a file')} into your downloads folder.")

    # -- talking to page.js ----------------------------------------------------------------

    def _ready(self) -> int:
        if not self._world:
            frame = self.cmd("Page.getFrameTree")["frameTree"]["frame"]["id"]
            self._world = self.cmd("Page.createIsolatedWorld", {"frameId": frame, "worldName": "aura"})["executionContextId"]
            self.cmd("Runtime.evaluate", {"expression": PAGE_JS, "contextId": self._world})
        return self._world

    def js(self, fn: str, *args: Any, raw: bool = False) -> Any:
        """Call one of page.js's functions. Tries again when the page changed under it."""
        if self.crashed or self.back or self.left:
            self.revive()
        if self.cut:
            self.rejoin()
        if self.dialog:
            raise ToolError(f'the page is waiting for an answer to: "{clip(self.dialog["message"], 300)}". Use browser_dialog')
        for attempt in range(4):
            try:
                world = self._ready()
                r = self.cmd("Runtime.evaluate", {"expression": f"__aura.{fn}({', '.join(json.dumps(self.moved.get(a, a) if k == 0 and isinstance(a, str) else a) for k, a in enumerate(args))})", "contextId": world,
                                                  "returnByValue": not raw})
                if "exceptionDetails" in r:
                    e = r["exceptionDetails"]
                    text = (e.get("exception") or {}).get("description") or e.get("text", "")
                    if "__aura is not defined" in text or "null" in text and attempt < 2:
                        self._world = 0
                        time.sleep(0.1)
                        continue
                    raise ToolError(f"the page couldn't do that: {clip(text, 300)}")
                return r["result"] if raw else r["result"].get("value")
            except CDPError as e:
                if self.crashed:
                    self.revive()
                if self.cut:
                    self.rejoin()
                if attempt == 3 or "closed" in str(e) and "navigated" not in str(e):
                    raise ToolError(f"the browser stopped answering: {e}") from None
                self._world = 0
                time.sleep(0.15)
        raise ToolError("the page kept reloading and couldn't be read")

    # -- waiting ------------------------------------------------------------------------------

    def settle(self, longest: float = 8.0) -> None:
        """Wait until the page has loaded and stopped changing, not a fixed time."""
        end, start = time.monotonic() + longest, time.monotonic()
        time.sleep(0.06)
        while time.monotonic() < end and not self.dialog and not self.gone:
            if self.cut:
                self.rejoin()
            s = self.js("state")
            now = time.monotonic()                   # a fetch that stays open is the page waiting for news, not loading
            busy = now - start < longest / 2 and any(now - t < 2.5 for t in list(self._loading.values()))
            busy = busy or bool(self._leaving) and now - self._leaving < longest
            blank = self.fresh and s["url"] == "about:blank" and now - start < 2.0      # its address is still to come
            if s["ready"] == "complete" and s["quiet"] > 180 and not busy and not blank:
                self.fresh = False
                return
            time.sleep(0.05)

    # -- looking --------------------------------------------------------------------------------

    def _tag(self) -> None:
        from urllib.parse import urlsplit
        host = urlsplit(self.url).netloc
        if host:
            self.run.tag(f"site:{host}")

    def _news(self) -> str:
        out, self.news = self.news, []
        if self.dialog:
            kind = "question" if self.dialog["type"] == "confirm" else "box to type in"
            out.append(f'The page shows a {kind} and waits: "{clip(self.dialog["message"], 500)}". Answer it with browser_dialog.')
        return "\n".join(out)

    def look(self, size: int = 14_000) -> str:
        """The page as text, with a ref for each control."""
        self.settle()
        if self.dialog:
            return self._news()
        end = time.monotonic() + 8
        while (check := str(self.js("check"))) == "page" and time.monotonic() < end and not self.run.stop_event.is_set():
            time.sleep(0.4)                          # most of these let a page through by themselves after a moment
        if check != self.check and check:
            self.run.trace.add("note", text="the page asks to show that a person is there")
        self.check, self.slow = check, False
        if check != "page":
            self.settle()
        v = self._view(size)
        self.lines, self.url = v["lines"], v["url"]
        self._tag()
        head = f"{v['title'] or '(no title)'}\n{v['url']}"
        if v["cut"]:
            head += f"\n(A long page: this is the part around where you are, {min(100, v.get('at', 0))}% down. Scroll for more, or browser_read for all its text.)"
        body = clip("\n".join(self.lines) or "(an empty page)", size + 4000)
        news = self._news()
        return (news + "\n" if news else "") + (ROBOT[check] + "\n" if check else "") + self.run.outside(v["url"], head + "\n\n" + body)

    def changed(self, did: str) -> str:
        """What is different after a step. Much shorter than the whole page again."""
        for wait in (True, False):
            page = self.browser.page(self.run)
            if page is not self:
                news = "\n".join(self.news)
                self.news = []
                self.run.moved = "another tab came to the front"
                return f"{did}\n{news}\n{page.look()}"
            if wait:
                self.settle()                        # on a busy computer, word of a new tab can take a while: ask
                for info in self.browser.cdp.call("Target.getTargets")["targetInfos"]:
                    self.browser._follow(info)
        if self.dialog:
            self.run.moved = "a message box opened"
            return f"{did}\n{self._news()}"
        before, old_url, loaded = self.lines, self.url, self.loaded
        v = self._view(14_000)
        if v.get("born") != loaded:
            did += self._same_answer(v)
        if v["url"].split("#")[0] != old_url.split("#")[0] or not before:
            self.run.moved = "the page changed"
            return f"{did} The page changed:\n{self.look()}"
        if v.get("born") != loaded:                      # the same address, sent again: a message on it can be the same as last time and still be the answer
            self.run.moved = "the page was loaded anew"
            return f"{did} The page was loaded anew, so what was filled in may be gone. This is all of it now:\n{self.look()}"
        self.lines, self.url = v["lines"], v["url"]
        news = self._news()
        strip = lambda x: x.replace(", focused", "").replace("(focused)", "").rstrip()               # noqa: E731
        diff = [d for d in difflib.unified_diff([strip(x) for x in before], [strip(x) for x in self.lines], lineterm="", n=0) if not d.startswith(("---", "+++", "@@"))]
        if len(diff) > 120 and len(diff) > len(self.lines) * 0.6:
            return f"{did}\n{news}\n{self.look()}"
        body = self.run.outside(v["url"], clip("\n".join(diff), 9000)) if diff else "Nothing on the page changed."
        return "\n".join(x for x in (did, news, body) if x)

    def _same_answer(self, v: dict[str, Any]) -> str:
        """Said when a form was sent and the page that came back is, to the letter, one that came back before."""
        sent, self.sent = self.sent, False
        if not sent:
            return ""
        key = v["url"] + "\n" + "\n".join(_CONTROL.sub(lambda m: m[2], x).replace(", focused", "").replace("(focused)", "").rstrip() for x in v["lines"])
        again, _ = key in self.answers, self.answers.add(key)
        if not again or "same-answer" in self.run.without:
            return ""
        return (" (This is word for word the page you got the last time you sent it with these values. If it was refused, the same values will be refused again: "
                "first find out what it wants, for example from its help, its rules or an example, or write a value another way.)")

    def about(self, ref: str) -> dict[str, Any]:
        a = self.js("about", ref)
        if a is None and (new := self._moved(ref)):
            self.moved[ref] = new
            a = self.js("about", ref)
        if a is None:
            raise self._stale(ref)
        return a

    def _moved(self, ref: str) -> str:
        """The same control under a new ref, where the page drew itself again: just one like it, on the same page. The gate judges it anew."""
        refs = self.run.refs
        if "stale-refs" in self.run.without or ref not in refs.alone or refs.where.get(ref) != self.title:
            return ""
        self.settle(3)
        self._view(14_000)
        same = [k for k, v in self.controls.items() if v == refs.seen[ref]]
        return same[0] if len(same) == 1 and refs.where[ref] == self.title else ""

    def _view(self, size: int) -> dict[str, Any]:
        refs = self.run.refs
        if "hear" not in self.off:
            self._hear()
        v = self.js("view", size, refs.next)
        refs.next = max(refs.next, v.get("next") or 1)
        self.controls = {}
        for line in v["lines"]:
            for m in _CONTROL.finditer(line):
                self.controls[m[1]] = refs.seen[m[1]] = m[2]
        if any(x.endswith(" (code editor)") for x in v["lines"]):
            v["lines"] = [y for x in v["lines"] for y in (self._with_code(x) if x.endswith(" (code editor)") else [x])]
        self.title, self.loaded = v["title"] or v["url"], v.get("born")
        for ref in self.controls:
            refs.where[ref] = self.title
        kinds = list(self.controls.values())
        refs.alone |= {k for k, x in self.controls.items() if kinds.count(x) == 1 and '"' in x and '""' not in x}
        return v

    def _with_code(self, line: str) -> list[str]:
        """A code editor's line, and the text in it."""
        ref = (_CONTROL.search(line) or [line, ""])[1]
        text, whole = self.code(ref), True
        if text is None:
            text, whole = str(self.js("drawn", ref) or ""), False
        rows = text.split("\n")
        few = clip("\n".join(rows[:150]), 6000).split("\n")
        more = "" if len(rows) <= 150 and len(text) <= 6000 else f" This is the start; it has {len(rows)} lines."
        return [line[:-1] + (")" if whole else "; only what is on the screen)") + (":" + more if text.strip() else ", empty"), *(["  | " + x for x in few] if text.strip() else [])]

    def code(self, ref: str, text: str | None = None, append: bool = False) -> str | None:
        """What is in a code editor, after putting a text in it if there is one. None where the editor can't be asked."""
        try:
            there = self.js("element", ref, raw=True).get("objectId")
            n = self.cmd("DOM.describeNode", {"objectId": there})["node"]["backendNodeId"]
            own = self.cmd("DOM.resolveNode", {"backendNodeId": n})["object"]["objectId"]      # the same box, as the page's own code has it
            r = self.cmd("Runtime.callFunctionOn", {"objectId": own, "functionDeclaration": CODE, "arguments": [{"value": text}, {"value": append}], "returnByValue": True, "userGesture": True})
        except (CDPError, KeyError):
            return None
        got = r["result"].get("value") if "exceptionDetails" not in r else None
        if got and got[1]:
            raise ToolError(f"that code editor didn't take the text: {got[1]}")
        return str(got[0]).replace("\r\n", "\n") if got else None

    def _hear(self) -> None:
        """Tell page.js what the page's code listens to for clicks. A + that is only a piece of text to anyone who reads the page is a button because of that.

        Asked frame by frame in the page's own world, and never with "pierce": that also hands out what other worlds listen to,
        and with Aura's or another extension's among them Chrome's page falls over a moment later (seen in Chrome 158 and 159)."""
        try:
            world = self._ready()
            if self._heard[0] != world:
                self._heard = (world, set())
            got: list[dict[str, Any]] = []
            for place in [{}, *({"contextId": n} for n, f in list(self._places.items()) if f != self.target)][:12]:
                try:
                    all_ = self.cmd("Runtime.evaluate", {"expression": ROOTS, **place})["result"]
                    for n in range(min(40, int(re.sub(r"\D", "", all_.get("description", "")) or 0))):
                        root = self.cmd("Runtime.callFunctionOn", {"functionDeclaration": "function(n){return this[n]}", "objectId": all_["objectId"], "arguments": [{"value": n}]})["result"]["objectId"]
                        got += self.cmd("DOMDebugger.getEventListeners", {"objectId": root, "depth": -1}, timeout=5)["listeners"]
                        self.cmd("Runtime.releaseObject", {"objectId": root})
                    self.cmd("Runtime.releaseObject", {"objectId": all_["objectId"]})
                except (CDPError, KeyError):
                    if self.crashed or self.cut:
                        raise
            new = list(dict.fromkeys(x["backendNodeId"] for x in got if x["type"] in ("click", "mousedown", "pointerdown", "dblclick") and x.get("backendNodeId") and x["backendNodeId"] not in self._heard[1]))[:400]
            ids = []
            for n in new:
                self._heard[1].add(n)
                try:
                    ids.append(self.cmd("DOM.resolveNode", {"backendNodeId": n, "executionContextId": world, "objectGroup": "aura"})["object"]["objectId"])
                except (CDPError, KeyError):
                    pass
            if ids:
                self.cmd("Runtime.callFunctionOn", {"functionDeclaration": "function(...els){__aura.hears(...els)}", "executionContextId": world, "arguments": [{"objectId": i} for i in ids]})
                self.cmd("Runtime.releaseObjectGroup", {"objectGroup": "aura"})
        except (CDPError, KeyError):
            pass                                     # it reads the page without

    def _stale(self, ref: str) -> ToolError:
        """Why a ref doesn't work, and what can be used instead, so the next step needn't be another look."""
        if "stale-refs" in self.run.without:
            return ToolError(f"{ref} isn't on the page any more. Look again with browser_look")
        refs = self.run.refs
        try:
            self.settle(2)
            self._view(14_000)
        except ToolError:
            return ToolError(f"{ref} isn't on the page any more. Look again with browser_look")
        what = refs.seen.get(ref)
        if what is None and not re.fullmatch(r"e\d+", ref):
            same = [f"[{k}] {v}" for k, v in self.controls.items() if f'"{ref.strip(chr(34)).lower()}"' in v.lower()]
            said = f"{clip(ref, 60)!r} isn't a ref. A ref is the short code in front of a control, like e12."
        else:
            same = [f"[{k}] {v}" for k, v in self.controls.items() if v == what]
            said = f"{ref} isn't on this page." + (f" It was {what}" + (f" on another page, {clip(refs.where[ref], 80)!r}" if refs.where.get(ref) not in (None, self.title) else "") + "." if what else "")
        there = same if len(same) == 1 else [f"[{k}] {v}" for k, v in list(self.controls.items())[:30]]
        lead = "Here it is now:" if len(same) == 1 else f"You are on {clip(self.title, 80)!r}, where you can use:"
        return ToolError(f"{said} {lead}\n" + self.run.outside(self.url, "\n".join(there) or "(no controls)"))

    def find_again(self, target: dict[str, Any]) -> str:
        """The ref of a control described by an earlier run. Waits a little for slow pages."""
        end = time.monotonic() + 5
        while True:
            self.settle(3)
            r = self.js("find", target)
            if r["n"] == 1:
                return r["id"]
            if time.monotonic() > end:
                raise ToolError("it isn't on the page" if not r["n"] else f"there are {r['n']} like it")
            time.sleep(0.25)

    # -- acting -----------------------------------------------------------------------------------

    def goto(self, url: str) -> None:
        if self.cut == RESTING:
            self.rejoin()
        if self.cut:                                 # Chrome still lets another page be opened in that tab, and mostly lets Aura in again with it
            try:
                self.c.call("Aura.open", {"targetId": self.target, "url": url}, timeout=10)
            except CDPError as e:
                raise ToolError(f"couldn't open {url}: {e}") from None
            time.sleep(0.3)
            self.lines = []
            self.rejoin(10)
            self.settle(20)
            return self.shown()
        self.dialog = None
        self._world = 0
        self.typed = False
        old_off = self.off
        was, self.crashed, self.back, self.posted, went = self.crashed, False, False, False, False        # a crashed tab gets a page of its own again
        doc = lambda: self.cmd("Page.getFrameTree")["frameTree"]["frame"]["loaderId"]               # noqa: E731
        try:
            old = "" if was else doc()               # a page that crashed can't say
            r = self.cmd("Page.navigate", {"url": url}, timeout=45)
            went = True
            end = time.monotonic() + 10              # the answer can come just before the new page takes the old one's place
            while r.get("loaderId") and not r.get("errorText") and not self.dialog and doc() == old and time.monotonic() < end:
                time.sleep(0.02)
            self._world = 0
            if was or self.off != old_off:
                self._features()
        except CDPError as e:
            if self.cut and not went and "Detached while" not in str(e):
                return self.goto(url)
            if self.cut:                             # the page opened, and something on it isn't Aura's to see
                self.lines = []
                self.rejoin()
                self.settle(20)
                return self.shown()
            raise ToolError(f"couldn't open {url}: {e}") from None
        if r.get("errorText") and "ERR_ABORTED" not in r["errorText"]:
            raise ToolError(f"couldn't open {url}: {r['errorText'].replace('net::', '')}")
        self.lines = []
        self.settle(20)
        self.shown()

    def shown(self) -> None:
        """Have the bubble put its outline round this window."""
        if self.browser.show:
            self.browser.show(self)

    def _mouse(self, kind: str, x: float, y: float, **kw: Any) -> None:
        self.input("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y, **kw})

    def click(self, ref: str, button: str = "left", times: int = 1) -> None:
        s: dict[str, Any] = {}
        for _ in range(3):
            s = self.js("spot", ref)
            if s.get("gone"):
                raise self._stale(ref)
            if "x" in s:
                break
            time.sleep(0.2)                          # something may still be moving out of the way
        if "x" not in s:
            raise ToolError(f"{ref} can't be clicked: {s['why']}")
        if "focus" in self.off and not self.run.depth and not self.run.background:
            self.cmd("Page.bringToFront")            # it isn't told that it has the keyboard, so it has to have it
        if self.browser.show:
            self.browser.show(self, s["x"], s["y"])
        self._mouse("mouseMoved", s["x"], s["y"])
        for n in range(1, times + 1):
            self._mouse("mousePressed", s["x"], s["y"], button=button, clickCount=n)
            self._mouse("mouseReleased", s["x"], s["y"], button=button, clickCount=n)

    def type(self, ref: str, text: str, append: bool = False) -> str:
        a = self.about(ref)
        if a["secret"]:
            raise ToolError("that box takes a password, code or card number, which I never type. Use hand_over so the person fills it in")
        self.typed = True
        if a["role"] == "combobox" and a["type"].startswith("select") or a["type"] in ("date", "time", "datetime-local", "month", "week", "color", "range"):
            wrong, now = self.js("set", ref, text)   # told at once: the choice can send the page away
            if wrong:
                hint = " Dates go in as YYYY-MM-DD, times as HH:MM." if a["type"] in ("date", "time", "datetime-local") else ""
                raise ToolError(f"{a['name']!r} didn't take {text!r}: {wrong}.{hint}")
            return str(now)
        if a["type"] == "file":
            raise ToolError("that is a file picker. Use browser_upload")
        if a["role"] in ("button", "link", "checkbox", "radio"):
            raise ToolError(f"{ref} is a {a['role']}, not a box to type in")
        if a.get("code"):
            return self._type_code(ref, text, append)
        self.click(ref)
        self.js("end" if append else "focus", ref)
        if not append and not text:
            self.press("Backspace")
        elif text:
            self.input("Input.insertText", {"text": text})
        time.sleep(0.05)
        now = self.js("value", ref)
        return "" if now is None else str(now)

    def _type_code(self, ref: str, text: str, append: bool) -> str:
        if (now := self.code(ref, text, append)) is not None:
            return now
        if append:
            raise ToolError("I can't ask that code editor what it holds, so I can't add to it. Give the whole text")
        self.click(ref)
        self.press("Control+a")
        if not text:
            self.press("Backspace")
        elif not self.js("paste", ref, text):        # an editor that takes a paste leaves its indentation alone
            self.input("Input.insertText", {"text": text})
        time.sleep(0.2)
        return str(self.js("drawn", ref) or "")

    KEYS = {"enter": ("Enter", "Enter", 13, "\r"), "tab": ("Tab", "Tab", 9, ""), "escape": ("Escape", "Escape", 27, ""), "esc": ("Escape", "Escape", 27, ""),
            "backspace": ("Backspace", "Backspace", 8, ""), "delete": ("Delete", "Delete", 46, ""), "space": (" ", "Space", 32, " "),
            "up": ("ArrowUp", "ArrowUp", 38, ""), "down": ("ArrowDown", "ArrowDown", 40, ""), "left": ("ArrowLeft", "ArrowLeft", 37, ""), "right": ("ArrowRight", "ArrowRight", 39, ""),
            "home": ("Home", "Home", 36, ""), "end": ("End", "End", 35, ""), "pageup": ("PageUp", "PageUp", 33, ""), "pagedown": ("PageDown", "PageDown", 34, "")}

    def press(self, keys: str) -> None:
        *mods, key = [k.strip() for k in keys.replace("Arrow", "").split("+")] if keys != "+" else ["+"]
        flags = 0
        for m in mods:
            bit = {"alt": 1, "option": 1, "ctrl": 2, "control": 2, "cmd": 4, "meta": 4, "command": 4, "shift": 8}.get(m.lower())
            if bit is None:
                raise ToolError(f"I don't know the key {m!r}")
            flags |= bit
        k = self.KEYS.get(key.lower())
        if k is None and key[:1].upper() == "F" and key[1:].isdigit():
            k = (key.upper(), key.upper(), 111 + int(key[1:]), "")
        if k is None and len(key) == 1:
            k = (key, f"Key{key.upper()}" if key.isalpha() else "", ord(key.upper()), key)
        if k is None:
            raise ToolError(f"I don't know the key {key!r}. Try Enter, Tab, Escape, Down, or a letter with Ctrl+")
        name, code, num, text = k
        p: dict[str, Any] = {"key": name, "code": code, "windowsVirtualKeyCode": num, "modifiers": flags}
        if text and not flags & 7:
            p["text"] = text
        if flags & 6 and key.lower() == "a":
            p["commands"] = ["selectAll"]
        self.input("Input.dispatchKeyEvent", {"type": "keyDown" if "text" in p else "rawKeyDown", **p})
        self.input("Input.dispatchKeyEvent", {"type": "keyUp", **{x: y for x, y in p.items() if x not in ("text", "commands")}})

    def picture(self, ref: str = "") -> Image:
        p: dict[str, Any] = {"format": "jpeg", "quality": 80}
        m = self.cmd("Page.getLayoutMetrics")["cssVisualViewport"]
        if ref:
            r = self.js("rect", ref)
            if r is None:
                raise ToolError(f"{ref} isn't on the page any more")
            m = self.cmd("Page.getLayoutMetrics")["cssVisualViewport"]      # it may have scrolled to it
            p["clip"] = {"x": max(0, r["x"] + m["pageX"] - 8), "y": max(0, r["y"] + m["pageY"] - 8), "width": min(r["width"] + 16, 1400), "height": min(r["height"] + 16, 1400),
                         "scale": 2 if max(r["width"], r["height"]) < 600 else 1}
        try:
            data = base64.b64decode(self.cmd("Page.captureScreenshot", p)["data"])
            wide = PIL.Image.open(io.BytesIO(data)).width
            c = p.get("clip") or {"x": m["pageX"], "y": m["pageY"], "width": m["clientWidth"]}
            self.shot = (c["x"], c["y"], wide / c["width"])       # where its corner is on the page, and how many of its dots make one of the page's
            return Image(data, "image/jpeg")
        except CDPError as e:
            raise ToolError(f"couldn't take the picture: {e}") from None

    def place(self, at: Any, *, near: bool = False) -> tuple[float, float]:
        """A ref, or [x, y] in the last picture of the page, as a spot in the window."""
        if isinstance(at, str):
            s = self.js("spot", at)
            if s.get("gone"):
                raise self._stale(at)
            if "x" not in s:
                raise ToolError(f"{at} can't be reached: {s['why']}")
            return s["x"], s["y"]
        if not self.shot:
            raise ToolError("take a browser_picture first: x and y are places in it")
        x0, y0, k = self.shot
        m = self.cmd("Page.getLayoutMetrics")["cssVisualViewport"]
        x, y = x0 + at[0] / k - m["pageX"], y0 + at[1] / k - m["pageY"]
        if not (0 <= x < m["clientWidth"] and 0 <= y < m["clientHeight"]):
            raise ToolError("that spot isn't in the visible part of the page. Take a new picture")
        return x, y

    def under(self, at: Any) -> dict[str, Any]:
        """What is at a place: its name, and what is round it."""
        return self.about(at) if isinstance(at, str) else self.js("under", *self.place(at)) or {"role": "text", "name": "", "around": "", "modal": False, "secret": False}

    def hover(self, at: Any) -> None:
        x, y = self.place(at)
        self._mouse("mouseMoved", x - 3, y - 3)
        self._mouse("mouseMoved", x, y)

    def click_at(self, at: Any, times: int = 1) -> None:
        x, y = self.place(at)
        if self.browser.show:
            self.browser.show(self, x, y)
        self._mouse("mouseMoved", x, y)
        for n in range(1, times + 1):
            self._mouse("mousePressed", x, y, button="left", clickCount=n)
            self._mouse("mouseReleased", x, y, button="left", clickCount=n)

    def drag(self, a: Any, b: Any) -> None:
        """Down at one place, over to the other, and up. Pages that use the browser's own drag and drop get that too."""
        self.hover(a)                                # what was open under the mouse closes now, and things move
        time.sleep(0.05)
        self.place(b)
        x, y = self.place(a)                         # bringing the second into view can have scrolled the first
        tx, ty = self.js("where", b) if isinstance(b, str) else self.place(b)
        if not 0 <= ty < self.cmd("Page.getLayoutMetrics")["cssVisualViewport"]["clientHeight"]:
            raise ToolError("the two places are too far apart to be seen at once. Move it in steps, or look for another way")
        if self.browser.show:
            self.browser.show(self, x, y)
        self._mouse("mouseMoved", x, y)
        self._mouse("mousePressed", x, y, button="left", buttons=1, clickCount=1)
        for n in range(1, 13):
            self._mouse("mouseMoved", x + (tx - x) * n / 12, y + (ty - y) * n / 12, button="left", buttons=1)
            time.sleep(0.015)
        time.sleep(0.05)
        self._mouse("mouseReleased", tx, ty, button="left", clickCount=1)

    def upload(self, ref: str, files: list[Path]) -> None:
        r = self.js("element", ref, raw=True)
        if not r.get("objectId"):
            raise ToolError(f"{ref} isn't on the page any more")
        try:
            self.cmd("DOM.setFileInputFiles", {"files": [str(f) for f in files], "objectId": r["objectId"]})
        except CDPError as e:
            raise ToolError(f"{ref} doesn't take files ({e}). Look for the control marked file") from None

    def answer(self, accept: bool, text: str) -> None:
        if not self.dialog:
            raise ToolError("the page isn't asking anything now")
        self.dialog = None
        self.cmd("Page.handleJavaScriptDialog", {"accept": accept, **({"promptText": text} if text else {})})

    def run_code(self, code: str) -> str:
        """The model's own code, in the page itself. An expression gives its value, as in a browser's console; anything longer needs a return."""
        try:
            return self._run_code(code)
        except CDPError as e:
            if self.crashed:
                self.revive()
            raise ToolError(f"the code didn't come back with anything: {e}. Look at the page before you run it again, because a part of it may have run") from None

    def _run_code(self, code: str) -> str:
        run = lambda x: self.cmd("Runtime.evaluate", {"expression": x, "awaitPromise": True, "returnByValue": True, "userGesture": True}, timeout=30)               # noqa: E731
        r = run(f"(async () => {{ return (\n{code.strip().rstrip(';')}\n) }})()")
        bad = r.get("exceptionDetails", {})          # code that doesn't parse that way hasn't run at all; what goes wrong while it runs is said "in promise"
        single = not ((bad.get("exception") or {}).get("className") == "SyntaxError" and "in promise" not in bad.get("text", ""))
        if not single:
            r = run(f"(async () => {{ {code}\n }})()")
        if "exceptionDetails" in r:
            e = r["exceptionDetails"]
            raise ToolError(f"the code failed: {clip((e.get('exception') or {}).get('description') or e.get('text', ''), 1000)}")
        v = r["result"].get("value")
        if r["result"].get("type") == "undefined":
            return "(It ran, and gave nothing back.)" if single or re.search(r"\breturn\b", code) else "(It ran, and gave nothing back. To see a value, end with: return VALUE)"
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
