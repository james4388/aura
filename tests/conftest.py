import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

for v in ("AURA_HOME", "AURA_WORKSPACE", "AURA_MODEL"):
    os.environ.pop(v, None)

from helpers import FakeModel, FakePerson  # noqa: E402

from aura.agent import Aura  # noqa: E402
from aura.config import Config  # noqa: E402


@pytest.fixture
def person():
    return FakePerson()


@pytest.fixture
def make(tmp_path, person):
    """An Aura on a throwaway folder with a scripted model: make(step, step, ..., check=False)."""
    made = []

    def build(*steps, **kw):
        n = len(made)
        cfg = Config(home=tmp_path / f"home{n}", workspace=tmp_path / f"ws{n}", check=kw.pop("check", False), learn=kw.pop("learn", False),
                     browser=kw.pop("browser", {"enabled": False}), **{k: kw.pop(k) for k in ("max_steps", "max_cost", "sandbox", "folders", "mcp") if k in kw})
        models = kw.pop("models", None) or {"main": FakeModel(*steps)}
        a = Aura(cfg, person, models=models, desktop=kw.pop("desktop", None), **kw)
        made.append(a)
        return a

    yield build
    for a in made:
        a.close()
