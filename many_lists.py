"""The same small form for each person, in the practice app, many times over."""
import sys, tempfile
sys.path.insert(0, "tests")
from pathlib import Path
from aura.agent import Aura
from aura.config import Config
from aura.lab.run import Lab
from aura.lab.standin import StandIn
from aura.learn.lessons import Knowledge
from helpers import FakeModel, FakePerson
t = Path(tempfile.mkdtemp())
a = Aura(Config(home=t / "h", workspace=t / "w", browser={"enabled": False}), models={"main": FakeModel()}, person=FakePerson())
lab = Lab(a, lambda j, s, k: StandIn(f"{j.name}/{s}", 0, 0), model_name="stand-in", standin=True, limit=0, workers=1)
job = lab.fitting("change:together")[0][0]
for off in (frozenset(), frozenset({"together"})):
    got = [lab.once(job, n, Knowledge("none"), off=off) for n in range(25 if not off else 5)]
    print("RESULT", "one by one" if off else "at once", sum(r.ok for r in got), "of", len(got), "seconds", round(sum(r.seconds for r in got) / len(got), 1), "steps", sum(r.steps for r in got) / len(got), [r.detail for r in got if not r.ok], flush=True)
