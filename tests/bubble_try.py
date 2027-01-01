"""The bubble on a real screen, with a person played by the real mouse and keyboard. Writes what it found, and pictures, to the folder it is given.

    python tests/bubble_try.py FOLDER
"""

import base64
import http.server
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from helpers import FakeModel, call, last_results
from PIL import Image

from aura.app.server import App
from aura.bubble import shell
from aura.config import Config
from aura.desktop.hands import open_desktop

MAC = sys.platform == "darwin"
OUT = Path(sys.argv[1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
found: dict[str, object] = {}
stage = None


def slow(step, s=1.2):
    def f(turns):
        time.sleep(s)
        return step(turns) if callable(step) else step
    return f


def box(turns):
    page = "\n".join(r.text for r in last_results(turns))
    m = re.search(r"\[(d\d+)\] (?:document|text_field)", page)
    if not m:
        raise LookupError(page[:3000])
    return m[1]


def new(turns):                                      # TextEdit may start with a list of files instead of an empty page
    page = "\n".join(r.text for r in last_results(turns))
    return call("desktop_look") if re.search(r"\] (text_field|document) ", page) else call("desktop_press", keys="cmd+n" if MAC else "ctrl+n")


hold = threading.Event()


def held(step):
    def f(turns):
        hold.wait(60)
        return step(turns) if callable(step) else step
    return f


STEPS = [slow([call("add_tasks", titles=["Open the text editor", "Write the note", "Throw the old note away"])]), slow([call("set_task", id=1, status="doing"), call("desktop_open", what="TextEdit" if MAC else "Notepad")]), slow(new, .5),
         held(lambda t: call("desktop_type", ref=box(t), text="Hello from Aura")), slow([call("set_task", id=1, status="done"), call("set_task", id=2, status="done", note="in the text editor"), call("set_task", id=3, status="doing")]),
         slow(call("desktop_picture", whole_screen=True)), slow(call("delete_file", path="old.txt")), slow(call("set_task", id=3, status="done")), slow("The note is written, and the old one is in the trash."),
         slow(call("browser_open", url="http://127.0.0.1:PORT/")), slow(lambda t: call("browser_click", ref=re.search(r"\[(e\d+)\] button", last_results(t)[-1].text)[1])), slow("I pressed it.", 9),
         *[slow(call("find_text", pattern=f"word{n}"), 1) for n in range(60)]]


def picture(name):
    """What a person's own screen shows."""
    f = OUT / f"{name}.png"
    if MAC:
        subprocess.run(["screencapture", "-x", str(f)], check=True, timeout=30)
    else:
        from PIL import ImageGrab
        stage.hide_from_pictures(False)
        time.sleep(0.3)
        ImageGrab.grab(all_screens=True).save(f)
        stage.hide_from_pictures(True)
        time.sleep(0.2)
    return f


def state():
    return json.loads(stage.value("JSON.stringify(aura.state())") or "{}")


def until(what, wait=20, why=""):
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if (r := what()):
            return r
        time.sleep(0.1)
    raise TimeoutError(why or str(state()))


def spot(css):
    """Where something in the bubble is on the screen."""
    x, y = json.loads(stage.value(f"(()=>{{const r=document.querySelector({json.dumps(css)}).getBoundingClientRect();return JSON.stringify([r.left+r.width/2,r.top+r.height/2])}})()"))
    ox, oy, k = stage.origin()
    return ox + x * k, oy + y * k


def green(im):
    """How much of a picture has the colour of the outline round the window in use."""
    im = im.convert("RGB")
    im.thumbnail((1600, 1600))
    return sum(n for n, (r, g, b) in im.getcolors(1 << 24) if abs(r - 18) < 22 and abs(g - 184) < 22 and abs(b - 134) < 26)


def check(name, ok, more=""):
    found[name] = {"ok": bool(ok), "more": str(more)[:1500]}
    print(("ok   " if ok else "WRONG") + f" {name} {more}"[:400], flush=True)


class Slower:
    """The mouse as a person moves it: there for a moment before it presses. Sooner than that, a busy test Mac hasn't heard yet that it is over the bubble."""

    def __init__(self, hands):
        self._hands = hands

    def __getattr__(self, name):
        return getattr(self._hands, name)

    def click(self, x, y, *more):
        if MAC:
            self._hands.ax.hover(x, y)
            time.sleep(0.25)
        self._hands.click(x, y, *more)


def person(app, hands):
    """Everything here goes through the plain mouse and keyboard, as a person's would, except where it says Aura."""
    aura = app.aura.desktop.sys                      # Aura's own hands, which know of the bubble
    stage.ready.wait(30)
    time.sleep(1.5)
    picture("1-resting")
    hands.press(["alt"] if MAC else ["ctrl", "alt"], "space")
    try:
        until(lambda: state()["open"], 3)
        check("the keyboard shortcut opens it", True)
        hands.press(["alt"] if MAC else ["ctrl", "alt"], "space")
        until(lambda: not state()["open"], 3)
    except TimeoutError as e:
        check("the keyboard shortcut opens it", False, e)
    at = spot("#grab")
    aura.click(*at)
    time.sleep(0.6)
    check("Aura's own click goes through the bubble", not state()["open"])
    hands.click(*at)
    until(lambda: state()["open"], 5, "a person's click didn't open it")
    check("a person's click opens it", True)
    time.sleep(0.5)
    hands.type("Write a note and throw the old one away")
    time.sleep(0.6)
    check("a person can type in it", stage.value("document.getElementById('say1').value") == "Write a note and throw the old one away", stage.value("document.getElementById('say1').value"))
    picture("2-typing")
    hands.press([], "enter")
    run = until(lambda: list(app.live.values()), 10, "no job started")[0]
    until(lambda: len(app.aura.store.tasks(run.id)) == 3)
    time.sleep(0.8)
    picture("3-checklist")
    until(lambda: state().get("work"), 40, "no outline came")
    s = state()
    b = next((w.bounds for w in hands.windows() if w.focused), None)
    ox, oy, k = stage.origin()
    check("the outline is round the window in use", b and all(abs(p - q) < (8 if MAC else 17) for p, q in zip((s["work"]["x"], s["work"]["y"], s["work"]["w"], s["work"]["h"]), ((b.x - ox) / k, (b.y - oy) / k, b.width / k, b.height / k))), (s["work"], b))
    # the person has the card's box open while Aura types in the editor
    if not state()["open"]:
        hands.click(*spot("#grab"))
        until(lambda: state()["open"], 5)
    hands.click(*spot("#say1"))
    time.sleep(0.5)
    hands.click(*spot("#say1"))
    time.sleep(0.3)
    had = stage.has_keys()
    hold.set()
    until(lambda: app.aura.store.tasks(run.id)[1]["status"] == "done", 60)
    said = next(r for r in run.trace.rows() if r["kind"] == "tool" and r["tool"] == "desktop_type")
    check("Aura's typing goes to the editor and not into the bubble", said["ok"] and "Hello from Aura" in said["result"] and "Hello" not in (stage.value("document.getElementById('say1').value") or ""), (had, said["result"][:300]))
    if state()["open"]:
        hands.click(*spot('[data-do=shut]'))
    time.sleep(0.4)
    picture("4-working")
    until(lambda: app.window.cards, 60, "no question came")
    time.sleep(0.8)
    f = picture("5-question")
    shot = next(r for r in run.trace.rows() if r["kind"] == "tool" and r["tool"] == "desktop_picture")
    own = next((app.aura.cfg.home / "runs" / run.id).glob("shot-*"), None)
    if own:
        im = Image.open(own)
        im.save(OUT / "6-what-Aura-sees.png")
        check("the bubble isn't in what Aura sees", green(Image.open(f)) > 300 and green(im) < 60, (green(Image.open(f)), green(im)))
    else:
        check("the bubble isn't in what Aura sees", False, shot)
    check("the bubble isn't in Aura's list of windows", not [w for w in aura.windows() if "Aura" in w.title], [w.title for w in aura.windows()])
    if not state()["open"]:
        hands.click(*spot("#grab"))
        time.sleep(0.6)
    yes = spot('#card [data-do=yes]')
    aura.click(*yes)
    time.sleep(0.8)
    check("Aura can't press its own yes", bool(app.window.cards))
    if not stage.value("!!document.querySelector('[data-do=yes]')?.offsetWidth") or not state()["open"]:
        time.sleep(0.4)
        for _ in range(3):                           # the card stepped aside for Aura's press, which fell on the wallpaper: macOS slides all windows away then, and a click meanwhile gets lost
            hands.click(*spot("#grab"))              # so the person opens it again, and tries once more if that did nothing
            try:
                until(lambda: state()["open"], 3)
                break
            except TimeoutError:
                continue
        time.sleep(0.5)
    hands.click(*spot('#card [data-do=yes]'))
    until(lambda: not app.window.cards, 5, "a person's yes didn't arrive")
    check("a person can press yes", True)
    until(lambda: not app.live, 60)
    time.sleep(0.8)
    picture("7-done")
    check("the outline goes when the job is done", not state().get("work"), state())
    # a job in Aura's own browser: does its pointer land on what it presses?
    app.do("run", {"goal": "Press the button on the page"})
    until(lambda: state().get("work") and state().get("ptr"), 60, "no pointer over the browser")
    time.sleep(1)
    s, (ox, oy, k) = state(), stage.origin()
    im, area = hands.grab(None)
    q = im.width / area.width
    px = im.convert("RGB").getpixel((int((ox + s["ptr"]["x"] * k - area.x) * q), int((oy + s["ptr"]["y"] * k - area.y) * q)))
    picture("7b-browser")
    # to where the editor's window isn't, or that one would cover its middle. A window that fills the screen first only goes back to its own size on a Mac
    page = next(t for ts in app.aura.browser.pages.values() for t in ts if not t.gone)
    wid = page.cmd("Browser.getWindowForTarget")["windowId"]
    first = state().get("work")
    page.c.call("Browser.setWindowBounds", {"windowId": wid, "bounds": {"windowState": "normal"}})
    time.sleep(0.7)
    page.c.call("Browser.setWindowBounds", {"windowId": wid, "bounds": {"left": 490, "top": 90, "width": 520, "height": 500}})
    time.sleep(0.7)
    at = page.cmd("Browser.getWindowForTarget")["bounds"]
    near = lambda w: w and abs(w["w"] - at["width"]) < 20 and abs(w["y"] + oy / k - at["top"]) < 20          # noqa: E731
    end = time.monotonic() + 5
    while not near(state().get("work")) and time.monotonic() < end:
        time.sleep(0.1)
    now = state().get("work")
    check("the outline goes with the browser when it is moved", near(now) and now != first, (now, at, first))
    check("in the browser its pointer is on what it presses", px[0] > 200 and px[1] < 60 and px[2] > 200 or px[1] > 200 and px[0] < 60, (px, s["ptr"], s["work"]))
    until(lambda: not app.live, 60)
    stage.value("document.querySelector('[data-do=shut]')?.click()")
    time.sleep(0.5)
    full_window(hands, aura)
    macos_asks(hands)
    files_dropped()
    # another job, stopped with Escape twice
    if state()["open"]:
        hands.click(*spot('[data-do=shut]'))
        time.sleep(0.5)
    hands.click(*spot("#grab"))
    time.sleep(0.6)
    if stage.value("!!document.querySelector('[data-do=new]')"):
        hands.click(*spot('[data-do=new]'))
    time.sleep(0.6)
    if macos_asks(hands):
        hands.click(*spot("#say1"))
        time.sleep(0.3)
    keys = stage.has_keys()
    hands.type("Look around")
    time.sleep(0.3)
    wrote = stage.value("(document.getElementById('say1')||{}).value||''")
    check("typing goes to the bubble again after the full window closed", wrote == "Look around", (keys, stage.has_keys(), wrote, state()))
    hands.press([], "enter")
    until(lambda: app.live, 10, "no second job")
    time.sleep(2)
    hands.click(*spot("#say1"))
    time.sleep(0.4)
    for _ in range(2):
        stage.on_main(lambda: time.sleep(0.3), wait=False)           # the bubble is busy for longer than the key is held
        time.sleep(0.05)
        press_escape(hands)
    try:
        until(lambda: not app.live, 8)
        check("Escape twice stops it", app.aura.store.get_run(app.session[-1])["status"] == "stopped", app.aura.store.get_run(app.session[-1])["status"])
    except TimeoutError as e:
        check("Escape twice stops it", False, e)
        next(iter(app.live.values())).stop()
    time.sleep(0.8)
    picture("8-stopped")
    x, y = spot("#grab")
    hands.click(x, y - 120)                          # a person's mouse is there a moment before it presses
    hands.scroll(x, y, 0)
    if MAC:
        hands.ax._mouse(5, x, y)
    else:
        hands.input.u.SetCursorPos(int(x), int(y))
    time.sleep(0.3)
    hands.drag(x, y, x - 500 * stage.origin()[2], y - 150 * stage.origin()[2])
    time.sleep(1)
    s = state()
    check("it can be dragged, and goes to the nearest edge", abs(s["pos"]["y"] - (y - stage.origin()[1]) / stage.origin()[2]) > 100, s["pos"])


def files_dropped():
    """A file dropped on the bubble opens its card, with the file above the box."""
    f = OUT / "a bill.txt"
    f.write_text("61")
    if MAC:
        import AppKit
        from Foundation import NSURL, NSObject

        class Drag(NSObject):
            def draggingPasteboard(self):
                return board
        board = AppKit.NSPasteboard.pasteboardWithName_("aura-try-drop")
        board.clearContents()
        board.writeObjects_([NSURL.fileURLWithPath_(str(f))])
        took = []
        stage.on_main(lambda: took.append((stage.web.draggingEntered_(Drag.alloc().init()), stage.web.performDragOperation_(Drag.alloc().init()))))
        check("a file can be dropped on the bubble", took == [(1, True)], took)
    else:
        from webview.dom import _dnd_state
        _dnd_state["paths"].append((f.name, str(f)))
        stage.heard({"do": "dropped", "names": [f.name]})
    try:
        until(lambda: "a bill.txt" in (stage.value("document.querySelector('.given')?.innerText||''") or ""), 6)
        time.sleep(0.6)
        picture("8d-file-dropped")
        check("a dropped file shows above the box", state()["open"], state())
    except TimeoutError as e:
        check("a dropped file shows above the box", False, e)
    stage.value("document.querySelector('[data-do=ungive]')?.click()")
    time.sleep(0.3)


def full_spot(hands, css):
    """Where something in the full window is on the screen."""
    x, y, w, h = json.loads(stage.value(f"(()=>{{const r=document.querySelector({json.dumps(css)}).getBoundingClientRect();return JSON.stringify([r.left+r.width/2,r.top+r.height/2,innerWidth,innerHeight])}})()", True))
    if MAC:
        b = next(w.bounds for w in hands.windows() if w.title == "Aura · window")
        return b.x + x, b.y + b.height - h + y
    import ctypes
    from ctypes import wintypes
    p = wintypes.POINT(0, 0)
    stage.u.ClientToScreen(wintypes.HWND(stage.full_hwnd), ctypes.byref(p))
    k = stage.u.GetDpiForWindow(wintypes.HWND(stage.full_hwnd)) / 96
    return p.x + x * k, p.y + y * k


def macos_asks(hands):
    """macOS sometimes puts a question of its own on the screen (devices on the local network), and takes the keyboard with it. The person says no, and it is gone."""
    if not MAC:
        return False
    import Quartz
    on = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []
    for w in on:
        b = w.get("kCGWindowBounds") or {}
        if str(w.get("kCGWindowOwnerName")) in ("UserNotificationCenter", "CoreServicesUIAgent") and 200 < b.get("Width", 0) < 500:
            hands.click(b["X"] + b["Width"] * 0.27, b["Y"] + b["Height"] - 30)
            time.sleep(0.8)
            return True
    return False


def full_window(hands, aura):
    """The full window opens from the bubble, takes a job, and stays out of the way of Aura's own hands and eyes."""
    if not state()["open"]:
        hands.click(*spot("#grab"))
        until(lambda: state()["open"], 5)
        time.sleep(0.6)
    hands.click(*spot("[data-do=full]"))
    until(lambda: stage.full is not None and (MAC or stage.full_hwnd), 15, "no full window came")
    until(lambda: stage.value("typeof S!='undefined'&&!!S&&!!document.querySelector('#text')", True), 20, "the full window's page didn't load")
    time.sleep(1.2)
    f = picture("8a-full-window")
    asks = macos_asks(hands)
    if asks and not stage.has_keys():                # and then clicks into the window again
        hands.click(*full_spot(hands, "#text"))
        time.sleep(0.5)
    check("the full window opens, and can be typed in", stage.has_keys(), [asks, [w.title for w in hands.windows()]])
    if state()["open"]:
        stage.value("document.querySelector('[data-do=shut]')?.click()")
        time.sleep(0.5)
    check("the full window isn't in Aura's list of windows", not [w for w in aura.windows() if "Aura" in w.title], [w.title for w in aura.windows()])
    seen, _ = aura.grab(None)
    shown = Image.open(f)
    paper = lambda im: sum(n for n, c in im.convert("RGB").resize((700, 440)).getcolors(1 << 24) if any(all(abs(p - q) < 5 for p, q in zip(c, tone)) for tone in ((246, 248, 247), (12, 23, 22))))      # noqa: E731
    seen.convert("RGB").save(OUT / "8b-what-Aura-sees.png")
    check("the full window isn't in what Aura sees", paper(shown) > 20_000 and paper(seen) < paper(shown) / 4, (paper(shown), paper(seen)))
    at = full_spot(hands, "[data-do=settings]")
    aura.click(*at)
    time.sleep(0.8)
    check("Aura's own click goes through the full window", stage.value("tab", True) == "job", stage.value("tab", True))
    stage.open_full()                                # Aura's click brought the program below to the front, as any click does
    time.sleep(1)
    at = full_spot(hands, "[data-do=settings]")
    hands.click(*at)
    try:
        until(lambda: stage.value("tab", True) == "settings", 4)
        check("a person's click works in the full window", True)
    except TimeoutError:
        hands.click(*at)                              # the first one may only have brought it to the front
        time.sleep(1)
        check("a person's click works in the full window", stage.value("tab", True) == "settings", stage.value("tab", True))
    time.sleep(0.6)
    picture("8c-settings")
    hands.click(*full_spot(hands, "[data-do=new]"))
    time.sleep(0.6)
    hands.type("Look here")
    time.sleep(0.5)
    check("a person can write a job in the full window", stage.value("document.getElementById('text').value", True) == "Look here", stage.value("document.getElementById('text').value", True))
    stage.value("document.getElementById('text').value=''", True)
    if MAC:
        hands.press(["cmd"], "w")
    else:
        hands.press(["alt"], "f4")
    until(lambda: stage.full is None, 8, "the full window didn't close")
    time.sleep(0.8)
    check("the bubble stays when the full window closes", bool(state()), state())


def press_escape(hands):
    """A person holds a key for a moment."""
    if MAC:
        Q = hands.ax.Q
        for down in (True, False):
            Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateKeyboardEvent(None, 53, down))
            time.sleep(0.09)
    else:
        i = hands.input
        for flags in (0, 2):
            i._keys([(0x1B, 0, flags)])
            time.sleep(0.09)
    time.sleep(0.15)


def main():
    global stage
    class Page(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<body style='background:#eee'><p>Try it.</p><button style='margin:120px 0 0 260px;width:90px;height:60px;border:0;background:#f0f;color:#f0f' "
                             b"onclick=\"this.style.background=this.style.color='#0f0'\">Go</button>")

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Page)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    n = next(k for k, f in enumerate(STEPS) if callable(f) and f.__closure__ and any(c.cell_contents == ("browser_open", {"url": "http://127.0.0.1:PORT/"}) for c in f.__closure__))
    STEPS[n] = slow(call("browser_open", url=f"http://127.0.0.1:{srv.server_port}/"))
    if MAC:
        subprocess.run(["screencapture", "-x", str(OUT / "0-before.png")], check=True, timeout=30)
    home = Path(tempfile.mkdtemp())
    (home / "w").mkdir()
    (home / "w" / "old.txt").write_text("old")
    d = open_desktop(strict=True)
    hands = d.sys
    if hands.problem():
        print(hands.problem())
        return 3
    app = App(Config(home=home / "h", workspace=home / "w", browser={"allow_local": True, "throwaway": True}, check=False, learn=False), models={"main": FakeModel(*STEPS)}, desktop=d)

    def go():
        try:
            person(app, Slower(hands))
        except Exception:  # noqa: BLE001
            check("got to the end", False, traceback.format_exc())
            try:
                picture("9-where-it-broke")
            except Exception:  # noqa: BLE001
                pass
        else:
            check("got to the end", True)
        (OUT / "found.json").write_text(json.dumps(found, indent=1))
        if os.environ.get("AURA_TRY_PRINT"):         # so they can be looked at where only the log can be read
            for f in sorted(OUT.glob("*.png")):
                im, buf = Image.open(f).convert("RGB"), io.BytesIO()
                im.thumbnail((1400, 1400))
                im.save(buf, "JPEG", quality=70)
                print(f"PICTURE {f.stem} {base64.b64encode(buf.getvalue()).decode()}", flush=True)
        stage.close()

    real = shell.watch

    def watch(a, s):
        global stage
        stage = s
        real(a, s)
        threading.Thread(target=go, daemon=True).start()
    shell.watch = watch
    shell.open_bubble(app.aura.cfg, app)
    return 0 if found and all(x["ok"] for x in found.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
