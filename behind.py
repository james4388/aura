"""What still works in a page that isn't in front: behind another tab, covered by another program's window, minimized, hidden."""
import http.server, os, subprocess, sys, tempfile, threading, time
from pathlib import Path
from types import SimpleNamespace as N
from aura.config import Config
from aura.browser import chrome as C
from aura.browser.cdp import CDPError
from aura.loop import Refs
from aura.tools.base import ToolError
PAGE = b"""<!doctype html><title>Work</title><h1>Work</h1><input aria-label=Name><button id=b>Press</button><p id=o>-</p><div style="height:3000px"></div><p>end</p>
<script>let n=0,f=0,t=0;b.onclick=()=>o.textContent='pressed '+(++n);(function r(){f++;requestAnimationFrame(r)})();setInterval(()=>t++,50)</script>"""
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(s): s.send_response(200); s.send_header("Content-Type","text/html"); s.end_headers(); s.wfile.write(PAGE)
    def log_message(s,*a): pass
S = http.server.ThreadingHTTPServer(("127.0.0.1",0),H); threading.Thread(target=S.serve_forever,daemon=True).start()
url = f"http://127.0.0.1:{S.server_port}/"
home = Path(tempfile.mkdtemp())
cfg = Config(home=home, workspace=home); cfg.browser.update(allow_local=True, throwaway=True, path=os.environ.get("CHROME_PATH",""))
b = C.Browser(cfg)
class T:
    def add(self,*a,**k): pass
    tell = add
run = N(id="r",depth=0,background=False,folder=home,trace=T(),without=set(),refs=Refs(),tag=lambda *_:None,outside=lambda u,t:t,moved="",aura=N(desktop=None,browser=b),stop_event=threading.Event()); run.root = run
p = b.open_tab(run); p.goto(url); first = p.look(); print(b.version)
import re
name, press = re.search(r"\[(e\d+)\] textbox", first)[1], re.search(r"\[(e\d+)\] button", first)[1]
def val(x, t=5): return p.cmd("Runtime.evaluate", {"expression": x, "returnByValue": True}, timeout=t)["result"].get("value")
def timed(what, f):
    t0 = time.monotonic()
    try: r = f(); ok = "ok"
    except (ToolError, CDPError) as e: r, ok = str(e)[:90], "FAILED"
    print(f"    {what:9} {ok:6} {time.monotonic()-t0:5.1f} s  {str(r)[:110]!r}", flush=True)
def round_(title):
    print(f"== {title}", flush=True)
    try: print("    ", val("document.visibilityState+' focus '+document.hasFocus()"))
    except CDPError as e: print("    ", e)
    f0, t0 = val("f"), val("t"); time.sleep(2); print("     frames in 2 s:", val("f") - f0, " 50 ms ticks:", val("t") - t0, flush=True)
    timed("click", lambda: (p.click(press), p.changed("Clicked."))[1].replace("\n", " "))
    timed("type", lambda: p.type(name, "Ann " + title[:3]))
    timed("press", lambda: p.press("Tab"))
    timed("hover", lambda: p.hover(press))
    timed("picture", lambda: len(p.picture().data))
    timed("goto", lambda: p.goto(url + "?" + title[:3].strip()))
    global name, press
    v = p.look(); name, press = re.search(r"\[(e\d+)\] textbox", v)[1], re.search(r"\[(e\d+)\] button", v)[1]
def alltests(tag):
    c = b.cdp
    win = c.call("Browser.getWindowForTarget", {"targetId": p.target})["windowId"]
    round_("front" + tag)
    other = c.call("Target.createTarget", {"url": "about:blank"})["targetId"]; time.sleep(1.5)
    round_("tab behind" + tag)
    c.call("Target.closeTarget", {"targetId": other}); c.call("Target.activateTarget", {"targetId": p.target}); time.sleep(1)
    if os.environ.get("COVER") == "mac":
        subprocess.run(["osascript", "-e", 'tell application "TextEdit" to activate', "-e", 'tell application "TextEdit" to make new document', "-e", 'delay 1', "-e", 'tell application "TextEdit" to set bounds of window 1 to {0, 0, 3000, 2000}'], timeout=60)
    elif os.environ.get("COVER") == "win":
        subprocess.Popen(["powershell", "-c", "Start-Process notepad -WindowStyle Maximized"]).wait()
    if os.environ.get("COVER"):
        time.sleep(6); round_("covered" + tag)
        subprocess.run(["osascript", "-e", 'tell application "TextEdit" to quit saving no'] if os.environ["COVER"] == "mac" else ["taskkill", "/f", "/im", "notepad.exe"], timeout=60); time.sleep(3)
    try:
        c.call("Browser.setWindowBounds", {"windowId": win, "bounds": {"windowState": "minimized"}}); time.sleep(3)
        round_("minimized" + tag)
        c.call("Browser.setWindowBounds", {"windowId": win, "bounds": {"windowState": "normal"}}); time.sleep(2)
    except CDPError as e: print("no minimize:", e)
alltests("")
p.cmd("Page.startScreencast", {"format": "jpeg", "quality": 1, "maxWidth": 16, "maxHeight": 16, "everyNthFrame": 1000})
alltests(", kept awake")
b.close()
