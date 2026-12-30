"""Does the lab itself work? Plant lessons whose worth is known, and see what it decides.

No model is used: a stand-in program does the jobs (see ``standin.py``). Two
checks: planted lessons on the real practice jobs, and thousands of made-up
trials to count how often a useless lesson would slip through.
"""

from __future__ import annotations

import random
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from ..config import Config
from .run import MAX_PAIRS, MORE_PAIRS, Lab, longer
from .standin import PLANTED, StandIn
from .stats import Tally


def planted(cfg: Config, say: Callable[[str], None] = lambda s: None, *, workers: int = 4, at_once: int = 3, seed: int | None = None) -> list[dict[str, Any]]:
    from ..agent import Aura

    def one(p: tuple[str, str, str, list[str], str, set[str]]) -> dict[str, Any]:
        what, when, do, tags, goal, right = p
        top = Path(tempfile.mkdtemp(prefix="aura-selftest-"))
        a = Aura(replace(cfg, home=top / "home", workspace=top / "work", learn=False, check=False), models={"main": StandIn(0)}, desktop=None)
        try:
            n = a.lessons.add(when, do, tags=tags, goal=goal, run="planted")
            lab = Lab(a, lambda job, seed, k: StandIn(f"{job.name}/{seed}/{'+'.join(sorted(k.plus))}"), standin=True, workers=workers, limit=0)
            if not lab.fitting(f"lesson:{n}")[0]:
                return {"what": what, "advice": do, "status": "skipped", "why": "no Chrome here to try it in", "ok": None}
            status, why, t = lab.test(f"lesson:{n}", seed=seed)
            say(f"{'as it should' if status in right else 'WRONG'}: {what} was {status} after {t.n} pairs ({why})")
            return {"what": what, "advice": do, "status": status, "why": why, "pairs": t.n, "ok": status in right}
        finally:
            a.close()
            shutil.rmtree(top, ignore_errors=True)

    with ThreadPoolExecutor(max_workers=at_once) as pool:
        return list(pool.map(one, PLANTED))


def _trial(rng: random.Random, with_: float, without: float) -> tuple[str, int]:
    t = Tally()
    while t.n < longer(MAX_PAIRS, t) and not t.verdict():
        t.add(rng.random() < with_, rng.random() < without)
    return t.verdict() or "unclear", t.n


def odds(trials: int = 3000, seed: int = 1) -> list[dict[str, Any]]:
    """What the lab would decide over many made-up trials, for lessons of known worth."""
    rng, out = random.Random(seed), []
    for name, a, b in (("useless, easy jobs", 0.9, 0.9), ("useless, coin-flip jobs", 0.5, 0.5), ("useless, hard jobs", 0.2, 0.2), ("helps a lot", 0.95, 0.5), ("helps some", 0.8, 0.6),
                       ("helps a little", 0.85, 0.8), ("hurts", 0.5, 0.9)):
        got = [_trial(rng, a, b) for _ in range(trials)]
        out.append({"lesson": name, "with": a, "without": b, **{s: sum(g == s for g, _ in got) / trials for s in ("kept", "dropped", "unclear")}, "pairs": sum(n for _, n in got) / trials})
    return out


def report(rows: list[dict[str, Any]], chances: list[dict[str, Any]]) -> str:
    out = ["The lab, tested with a stand-in program (no AI model was used):", ""]
    out += [f"- {r['what']} (\"{r['advice']}\"): {r['status']}, {'as it should be' if r['ok'] else 'NOT as it should be' if r['ok'] is not None else r['why']}. {r['why'] if r['ok'] is not None else ''}" for r in rows]
    out += ["", f"What it would decide over many made-up trials of {MAX_PAIRS} pairs, or up to {MORE_PAIRS} when it looks promising:", ""]
    out += [f"- {c['lesson']} (right {c['with']:.0%} with, {c['without']:.0%} without): kept {c['kept']:.1%}, dropped {c['dropped']:.1%}, not enough evidence {c['unclear']:.1%}, {c['pairs']:.0f} pairs on average" for c in chances]
    return "\n".join(out)


__all__ = ["odds", "planted", "report"]
