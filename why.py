"""A long form in a window, filled in with the desktop tools: one box at a time, a line at a time, all at once."""
import faulthandler, json, os, re, sys, tempfile, time
from pathlib import Path
faulthandler.dump_traceback_later(420, exit=True)
sys.path.insert(0, "tests")
from aura.agent import Aura
from aura.config import Config
from aura.lab.sites import Sites
from aura.models import Call
from helpers import FakeModel, FakePerson
way, n = sys.argv[1], [0]
s = Sites({"saved": [], "sent": []}); LINES = int(os.environ.get('LINES_', 10))
top = Path(tempfile.mkdtemp())
args = [*s.chrome_args, "--force-renderer-accessibility"]
a = Aura(Config(home=top / "h", workspace=top / "w", browser={"allow_local": True, "args": args + ["--no-sandbox"] * sys.platform.startswith("linux"), **({"path": os.environ["AURA_TEST_CHROME_FULL"]} if os.environ.get("AURA_TEST_CHROME_FULL") else {})}, check=False, learn=False), models={"main": FakeModel()}, person=FakePerson())
r = a.new_run("x"); d = a.desktop
def do(tool, **args):
    n[0] += 1; t = time.monotonic(); out = r._one(Call(f"c{n[0]}", tool, args)); took = time.monotonic() - t
    if not out.ok: print("FAILED", tool, out.text[:600])
    return out.text, took
def ref(t, words): return re.search(r"\[(d\d+)\] (?:text_field|combobox|button)[^\n]*" + re.escape(words), t)[1]
print(do("browser_open", url="http://claims.test")[0][:60])
p = a.browser.pages[r.id][-1]
p.cmd("Runtime.evaluate", {"expression": f"for(let i=1;i<{LINES};i++)add()"}); time.sleep(1.5)
t = ""
for _ in range(20):
    t, took = do("desktop_look", window="Expense claim")
    if f'Note {LINES}"' in t: break
    time.sleep(1)
print("look", round(took, 2), len(t.splitlines()), "lines")
tree, wins, cost = d.sys.tree, d.sys.windows, {"tree": [], "windows": []}
def timed(f, k):
    def g(*x):
        t0 = time.monotonic(); got = f(*x); cost[k].append(time.monotonic() - t0); return got
    return g
d.sys.tree, d.sys.windows = timed(tree, "tree"), timed(wins, "windows")
for name in ("settle", "_keys_to", "_choose", "_pick", "_put", "_elsewhere", "_take", "_form"):
    if hasattr(d, name): cost[name] = []; setattr(d, name, timed(getattr(d, name), name))
for name in ("perform", "type", "press", "focus"): cost["sys." + name] = []; setattr(d.sys, name, timed(getattr(d.sys, name), "sys." + name))
want = [[f"{k + 1}/2/2027", ("Meals", "Travel", "Hotel")[k % 3], f"{12.5 + k:.2f}", f"Shop {k}"] for k in range(LINES)]
rows = [[{"ref": ref(t, f'"{w} {k + 1}"'), "text": v} for w, v in zip(("Day", "Kind", "Amount", "Note"), line)] for k, line in enumerate(want)]

from aura.desktop.model import Action
v = d.views[r.id].window
if len(sys.argv) > 2: d.sys.focus(v.window_id); time.sleep(.5)
for name, text in (("Day 1", "1/2/2027"), ("Amount 1", "12.50"), ("Note 1", "Shop")):
    s0 = d.seen[ref(t, f'"{name}"')]
    n = d.sys.tree(v.window_id).find(s0.node)
    print(name, sorted(a.value for a in n.actions), n.native_role, n.state)
    for what in (Action.SET_VALUE, Action.FOCUS):
        t0 = time.monotonic(); seen = None
        try: d.sys.perform(v.window_id, s0.node, what, text)
        except Exception as e: print("  no", what.value, type(e).__name__, e)
        while time.monotonic() - t0 < 2.5:
            root = d.sys.tree(v.window_id); me = root.find(s0.node)
            now = (me and me.value, [f"{x.role.value}:{x.name[:25]}" for x in root.walk() if x.state.focused], (p.cmd("Runtime.evaluate", {"expression": "document.activeElement.name+'|'+document.querySelector('[name=day1]').value+'|'+document.hasFocus()"})["result"].get("value")))
            if now != seen: print(f"  {what.value} {time.monotonic() - t0:.2f}", now); seen = now
            time.sleep(.02)
a.close(); os._exit(0)
