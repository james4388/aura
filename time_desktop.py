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
each, t0 = [], time.monotonic()
if way == "one":
    for x in [x for y in rows for x in y]: each.append(do("desktop_type", **x)[1])
elif way == "line":
    for y in rows: each.append(do("desktop_fill", fields=y)[1])
else: each.append(do("desktop_fill", fields=[x for y in rows for x in y])[1])
all_ = time.monotonic() - t0
mid = lambda v: round(sorted(v)[len(v) // 2], 3) if v else None
nodes = sum(1 for _ in tree(d.views[r.id].window.window_id).walk())
now = do("desktop_look")[0]
do("desktop_click", ref=ref(now, '"Save as draft"')); time.sleep(1)
right = [[x["day"], x["kind"], x["amount"], x["note"]] for x in s.state["saved"]] == want
print("RESULT", json.dumps({"way": way, "steps": len(each), "seconds": round(all_, 1), "middle": mid(each), "longest": round(max(each), 2), "trees": len(cost["tree"]), "tree": mid(cost["tree"]), "windows": [len(cost["windows"]), mid(cost["windows"])], "nodes": nodes, "right": right}))
print('WHERE', {k: (len(v), round(sum(v), 2)) for k, v in cost.items()})
if not right: print(s.state["saved"][:3])
a.close(); os._exit(0)
