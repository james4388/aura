import faulthandler, os; faulthandler.dump_traceback_later(200, exit=True)
import json, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, "tests")
from aura.agent import Aura
from aura.browser import link
from aura.config import Config
from helpers import FakeModel, FakePerson, call
top = Path("/tmp/try"); top.mkdir(exist_ok=True); home = top / "h"
d = top / "profile"; ext = link.install(home, d)
(d / "Default").mkdir(parents=True, exist_ok=True); (d / "Default" / "Preferences").write_text('{"extensions":{"ui":{"developer_mode":true}}}')
r3, w3 = os.pipe(); r4, w4 = os.pipe()
def ends(): os.dup2(r3, 13); os.dup2(w4, 14); os.dup2(13, 3); os.dup2(14, 4)
p = subprocess.Popen(["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "--remote-debugging-pipe", "--enable-unsafe-extension-debugging", f"--user-data-dir={d}", "--no-first-run", "--no-default-browser-check", "https://example.com/?theirs"], pass_fds=(3, 4), preexec_fn=ends, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
n = 0
def ask(m, **a):
    global n; n += 1
    os.write(w3, json.dumps({"id": n, "method": m, "params": a}).encode() + b"\0"); buf = b""
    while True:
        buf += os.read(r4, 1)
        if buf.endswith(b"\0"):
            x = json.loads(buf[:-1]); buf = b""
            if x.get("id") == n: return x
print(ask("Browser.getVersion")); time.sleep(4)
print(ask("Extensions.loadUnpacked", path=str(ext)))
def pic(k): subprocess.run(["screencapture", "-x", f"/tmp/p{k}.png"])
end = time.time() + 40
while not link.places(home) and time.time() < end: time.sleep(.2)
print("places", len(link.places(home)))
person = FakePerson()
a = Aura(Config(home=home, workspace=top / "w", browser={"allow_local": True}, check=False, learn=False, own_chrome=True), models={"main": FakeModel()}, person=person)
a.model().steps = [call("browser_open", url="https://example.com/"), lambda t: (pic(1), call("browser_look"))[1], call("browser_open", url="https://www.iana.org/help/example-domains", new_tab=True), call("browser_tabs"), "done"]
o = a.do("look at example.com"); print(o.status, o.answer); pic(2)
for row in [x for f in (home / "runs").rglob("*.jsonl") for x in f.read_text().splitlines()]:
    if '"kind": "tool"' in row or '"browser"' in row: print(row[:500])
print(person.questions, a.browser.own, a.browser.linked, a.browser.pid == p.pid)
print([(x["url"], x["attached"]) for x in ask("Target.getTargets")["result"]["targetInfos"] if x["type"] == "page"])
a.close(); time.sleep(2); pic(3)
print("END", flush=True); os._exit(0)
