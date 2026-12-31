"""MiniWoB++: 125 small web tasks, each on one page that says what to do and scores the first answer by itself.

By the Farama Foundation, MIT licence. The tasks, the seeds that make their
variants and the way of scoring are theirs; which 125 of its 130 pages count,
and ten steps for each, are BrowserGym's, whose public scores these can be put
beside. What differs here: Aura reads the task on the page instead of getting it
beforehand, opens the page itself, and never types a password.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..jobs import Job, Task, World
from .fetch import fetch

if TYPE_CHECKING:
    from ...config import Config

URL = "https://files.pythonhosted.org/packages/fc/a1/a34e0cc33dcba9de00001695979d2b9e3cc2de03bacdf010f045fb084afe/miniwob-1.1.0-py3-none-any.whl"
SHA256 = "297006e84219d56ad037e843527ed773a4a82509dc43b6031ec4a3ad3e3e61d9"
#: Pages that need a hand faster than a model's.
LEFT_OUT = {"button-delay", "chase-circle", "hover-shape", "moving-items", "simon-says"}
#: Aura leaves these to the person, here too.
PASSWORDS = {"enter-password", "login-user", "login-user-popup"}
#: Ten steps, as for the public scores, and one to open the page.
STEPS = 11
ALL = 125

#: Public scores on these 125 tasks, five variants of each: percent done. From BrowserGym's leaderboard and arXiv 2604.07776.
PUBLIC = {"Gemini 3.1 Pro": 77.1, "Gemini 3.1 Flash Lite": 74.1, "GPT-5": 71.5, "GPT-5 mini": 71.0, "Qwen3.5 27B": 70.9, "Claude 4 Sonnet": 70.7, "Claude 3.5 Sonnet": 69.8, "GPT-oss 120B": 66.4,
          "Llama 3.1 405B": 64.6, "GPT-4o": 63.8, "Qwen3.5 9B": 63.2, "Qwen3.5 4B": 61.1, "GPT-4o mini": 56.6}

#: Put into each page: starts the variant for this seed at once, hides what only a person needs, and passes on the first result.
START = """<style>#reward-display,#click-canvas,#sync-task-cover{display:none!important}</style>
<script>addEventListener('load',()=>{
 const end=core.endEpisode;
 core.endEpisode=function(reward,byTime,why){
  if(core.EP_TIMER===null)return;
  end.call(core,reward,byTime,why);
  const r=new XMLHttpRequest();r.open('POST','/result',false);r.setRequestHeader('Content-Type','application/x-www-form-urlencoded');r.send('raw='+WOB_RAW_REWARD_GLOBAL+'&why='+encodeURIComponent(why||''));
  setTimeout(()=>{document.body.innerHTML='<p>The page has taken your answer. This task is over.</p>'},0);
 };
 Math.seedrandom(SEED);core.EPISODE_MAX_TIME=1000000;core.startEpisodeReal();
})</script>"""


def files(cfg: "Config") -> Path:
    return fetch(URL, SHA256, cfg.home / "lab" / "outside" / "miniwob-1.1.0", ("miniwob/html/", "miniwob-1.1.0.dist-info/")) / "miniwob" / "html"


def _build(root: Path, name: str) -> Any:
    def build(w: World, split: str) -> Task:
        from ...gate import WORDS
        s = w.web(static=str(root), start=START.replace("SEED", json.dumps(w.rng.randint(0, 1_000_000))))

        def check(_: str) -> str:
            got = s.state.get("results") or []
            return "it gave no answer in time" if not got else "" if got[0] > 0 else "the page says it's wrong"
        return Task(f"Open http://miniwob.test/miniwob/{name}.html and do the task that the page gives you at the top, on that page. Your first answer counts, so be sure before you press the last button.", check,
                    allow=frozenset(WORDS), over=lambda: bool(s.state.get("results")))
    build.__doc__ = name
    return build


def jobs(cfg: "Config") -> list[Job]:
    root = files(cfg)
    names = sorted(p.stem for p in (root / "miniwob").glob("*.html") if p.stem not in LEFT_OUT)
    if len(names) != ALL:
        raise RuntimeError(f"there are {len(names)} tasks where there should be {ALL}")
    random.Random("miniwob").shuffle(names)          # so that the first of them, when there is no time for all, say something about the rest
    return [Job(f"miniwob-{n}", "outside", "browser", _build(root, n), about=n, most=STEPS) for n in names]
