"""Does OSWorld's own answer stay right when LibreOffice on this desktop really saves it, with and without OSWorld's fonts? And a few edits done by hand."""
import json, hashlib, subprocess, sys, tempfile, time, zipfile
from pathlib import Path
from aura.config import Config
from aura.lab.outside import osworld, screen
from aura.lab.outside.docker import docker
fonts, what = sys.argv[1] == "fonts", sys.argv[2]
cfg = Config.load(); osworld.ready(cfg); d = docker()
base = screen.image()
screen.ready(d, print)
t = Path(tempfile.mkdtemp()); df = f"FROM {base}\nRUN apt-get update -qq && apt-get install -y -qq --no-install-recommends python3-uno >/dev/null\n"
z = osworld.get(cfg, "https://huggingface.co/datasets/xlangai/ubuntu_osworld_file_cache/resolve/main/fonts_20250608_fixed.zip")
print("fonts", z.stat().st_size, hashlib.sha256(z.read_bytes()).hexdigest()); names = zipfile.ZipFile(z).namelist(); print(len(names), names[:12])
if fonts:
    (t / "f.zip").write_bytes(z.read_bytes()); df += "COPY f.zip /tmp/f.zip\nRUN unzip -qo /tmp/f.zip -d /usr/share/fonts/osworld && fc-cache -f && fc-list | wc -l\n"
(t / "Dockerfile").write_text(df)
subprocess.run(["docker", "build", "-q", "-t", "probe:x", str(t)], check=True)
screen.image = lambda: "probe:x"
T = {n.split("-")[1]: (n, x) for n, x in screen._tasks(cfg)}
HEAD = '''
import uno, sys, time
from com.sun.star.beans import PropertyValue
from com.sun.star.awt.FontWeight import BOLD
ctx = uno.getComponentContext(); r = ctx.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", ctx)
for k in range(60):
    try: c = r.resolve("uno:socket,host=localhost,port=2002;urp;StarOffice.ComponentContext"); break
    except Exception: time.sleep(.5)
desk = c.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", c); doc = desk.getCurrentComponent()
def page(n): return doc.DrawPages.getByIndex(n)
def shapes(p): return [p.getByIndex(k) for k in range(p.Count)]
def go(name): c.ServiceManager.createInstanceWithContext("com.sun.star.frame.DispatchHelper", c).executeDispatch(doc.CurrentController.Frame, name, "", 0, ())
'''
def one(i, code, answer):
    n, x = T[i]; c = screen.Computer(d)
    try:
        conf = [s for s in x["config"] if s["type"] == "download"]
        c.prepare(cfg, conf)
        e = x["evaluator"]; path = next(s["parameters"]["path"] for s in x["config"] if s["type"] == "open")
        if answer:
            for r, g in zip(osworld._all(e["result"]), osworld._all(e["expected"])):
                for p, u in zip(osworld._all(r["path"]), osworld._all(g["path"])):
                    if Path(p).suffix == Path(u).suffix: c.put(osworld.get(cfg, u), p)
        c.run(f"nohup soffice '--accept=socket,host=localhost,port=2002;urp;' --norestore '{path}' >/dev/null 2>&1 &", True)
        for k in range(120):
            if any(Path(path).name in w.title for w in c.screen.windows()): break
            time.sleep(.5)
        time.sleep(3)
        f = Path(tempfile.mkdtemp()) / "e.py"; f.write_text(HEAD + code + "\ndoc.setModified(True)\ntime.sleep(1)\n")
        c.put(f, "/tmp/e.py"); print("   ", c.run(["/usr/bin/python3", "/tmp/e.py"])[1].strip()[-300:]) if code or True else 0
        if e.get("postconfig"): pass
        else: c.run("xdotool key ctrl+s", True)
        with tempfile.TemporaryDirectory() as o: return screen.score(cfg, c, x, Path(o))
    finally: c.close()
def say(i, tag, said):
    k = said.find("MISMATCH"); print(f"{'fonts' if fonts else 'plain'} {T[i][0]} {tag}: " + ("RIGHT" if not said else "wrong " + " ".join(said[max(k, 0):][:420].split())), flush=True)
EDITS = {
 "a53f80cd": {"only what was asked": '''
for n, title in ((1, "How to Use This Presentation"), (2, "Add an Agenda Page")):
    s = next(s for s in shapes(page(n)) if getattr(s, "String", "") == title); s.CharWeight = BOLD; s.CharColor = 0
p = page(3)
for s in shapes(p):
    if any(s.Name.startswith(f"Google Shape;{k};") for k in (468, 469, 470, 471, 472, 473, 478, 479, 480, 481)): p.remove(s)
''', "and slide 2's title smaller": '''
for n, title in ((1, "How to Use This Presentation"), (2, "Add an Agenda Page")):
    s = next(s for s in shapes(page(n)) if getattr(s, "String", "") == title); s.CharWeight = BOLD; s.CharColor = 0
    if n == 1: s.CharHeight = 50
p = page(3)
for s in shapes(p):
    if any(s.Name.startswith(f"Google Shape;{k};") for k in (468, 469, 470, 471, 472, 473, 478, 479, 480, 481)): p.remove(s)
'''},
 "a434992a": {f"12 on {a}, orange on {b}": f'''
t, b = shapes(page(0))[:2]
for s in {[x for x in (["t"] if "title" in a else []) + ["b"]]}: {{"t": t, "b": b}}[s].CharHeight = 12
for s in {[x for x in (["t"] if "title" in b else []) + ["b"]]}: {{"t": t, "b": b}}[s].CharColor = 0xFF8000
bg = doc.createInstance("com.sun.star.drawing.Background"); bg.FillStyle = uno.Enum("com.sun.star.drawing.FillStyle", "SOLID"); bg.FillColor = 0xFF0000; page(0).Background = bg
''' for a in ("text", "title and text") for b in ("text", "title and text")},
 "af23762e": {"the feature alone": 'go(".uno:SummaryPage")\ntime.sleep(2)\nprint(doc.DrawPages.Count)', "and a title": 'go(".uno:SummaryPage")\ntime.sleep(2)\np = page(doc.DrawPages.Count - 1)\nprint([(s.ShapeType, s.String) for s in shapes(p)])\nshapes(p)[0].String = "Summary"'},
}
if what == "edits":
    for i, e in EDITS.items():
        for tag, code in e.items():
            try: say(i, tag, one(i, code, False))
            except Exception as x: print(i, tag, "ERROR", repr(x)[:300], flush=True)
    for folder in ("test_environment", "."):
        c = screen.Computer(d); x = T["5c1075ca"][1]
        try:
            c.prepare(cfg, x["config"]); print("windows", [w.title for w in c.screen.windows()])
            c.run(f"cd {folder}; mkdir -p fails && find . -path ./fails -prune -o -type f -name '*failed.ipynb' -exec cp --parents -t ./fails -- {{}} +", True)
            with tempfile.TemporaryDirectory() as o: say("5c1075ca", f"in {folder}", screen.score(cfg, c, x, Path(o)))
        finally: c.close()
else:
    kind, part = what.split(":"); mine = [i for i, (n, x) in T.items() if n.startswith(kind) and not screen.left_out(n, x) and x["evaluator"].get("expected")]
    for i in mine[int(part)::3]:
        try: say(i, "their answer, saved", one(i, "", True))
        except Exception as x: print(i, "ERROR", repr(x)[:300], flush=True)
