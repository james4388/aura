"""Throwaway: a script of steps works the practice app over and over, on a Mac."""
import json, sys, tempfile, random
from pathlib import Path
sys.path.insert(0, "tests")
from helpers import FakeModel, FakePerson, call
from aura.agent import Aura
from aura.config import Config
from aura.desktop.hands import open_desktop
from aura.lab.run import DeskApp
d = open_desktop(strict=True)
print("problem:", d.sys.problem(), flush=True)
bad = 0
for n in range(int(sys.argv[1])):
    rng = random.Random(n)
    want = [(p, rng.choice(["Small", "Medium", "Large"])) for p in ("Cy", "Di", "Eva", "Fay")]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as top:
        cfg = Config(home=Path(top) / "h", workspace=Path(top) / "w", browser={"enabled": False}, learn=False, check=False)
        cfg.on = ["write-steps"]
        seen = []
        code = f"""for name, size in {want!r}:
    desktop_type(find("Name"), name)
    desktop_click(find("Size"))
    desktop_click(find(size))
    desktop_click(find("Add"))
desktop_click(find("Save"))"""
        a = Aura(cfg, FakePerson(), models={"main": FakeModel(call("desktop_look", window="Practice desk"), call("run_steps", code=code), "end")}, desktop=d)
        app = DeskApp(Path(top), {"records": [], "saved": True, "on_disk": []})
        try:
            app.wait(d)
            a.control.dir = getattr(a.control, "dir", None)
            r = a.new_run("x"); o = r.execute()
            got = [(x["name"], x["size"]) for x in app.state().get("on_disk") or []]
            if got != want:
                bad += 1
                print("WRONG", n, want, got, flush=True)
                for row in r.trace.rows():
                    if row["kind"] == "tool" and row["tool"] != "run_steps":
                        print("   ", row["tool"], json.dumps(row["args"])[:80], "->", row["result"][:700].replace("\n", " / "), flush=True)
        finally:
            app.close()
print("wrong", bad, "of", sys.argv[1])
