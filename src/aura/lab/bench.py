"""Two stages on the same jobs: first the tools alone, which must be right every time, then a model.

A model is only let near a job that the tools do right on their own, so a wrong
result says something about the model or about Aura's instructions. The jobs and
their seeds are fixed: every model and every version of Aura gets the same ones.
"""

from __future__ import annotations

import json
import platform
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

from ..learn.lessons import Knowledge
from ..measure import code, describe, machine
from ..models import Turn, rough_tokens
from .jobs import ONLY_NAMED, Job
from .stats import interval

if TYPE_CHECKING:
    from .run import Lab, Result

FIRST_SEED = 1000
AT_LEAST = 3            # tries with the tools alone before a job is trusted


def seeds(n: int) -> list[int]:
    return [FIRST_SEED + k for k in range(n)]


def times(job: Job | str, repeats: int) -> int:
    """How often a job is done. One try says too little about a sentence that can be read two ways."""
    return max(repeats, 3) if repeats and (job if isinstance(job, str) else job.name).split("/")[0] in ONLY_NAMED else repeats


class Notes:
    """Which trials a bench is made of, kept until it is finished, so that one that was stopped can go on where it was."""

    def __init__(self, lab: "Lab", mod: Any, fresh: bool = False) -> None:
        self.file = lab.cfg.home / "lab" / f"unfinished-{re.sub(r'[^A-Za-z0-9.-]+', '-', lab.model_name)}.json"
        m = describe(mod)
        same = {"code": code()["code"], "off": sorted(lab.cfg.off), "on": sorted(lab.cfg.on), **{k: m.get(k) for k in ("model", "provider", "effort", "quantization", "max_output", "tool_mode", "vision")}}
        if lab.planner is not None:
            same["planner"] = lab.planner.name
        self.data: dict[str, Any] = {"same": same, "at": time.time(), "trials": {}}
        self.old = ""                       # why an unfinished one can't go on
        self.on = False                     # whether this goes on with an earlier one
        try:
            d = json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if fresh:
            return
        if d.get("same") == same:
            self.data, self.on = d, True
        else:
            self.old = "with another version of Aura" if (d.get("same") or {}).get("code") != same["code"] else "with other settings"

    def trial(self, stage: str) -> str:
        """The name of this stage's trial: the one it had, or a new one."""
        if stage not in self.data["trials"]:
            self.data["trials"][stage] = f"{stage}@{int(time.time() * 1000)}"
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(self.data), encoding="utf-8")
        return self.data["trials"][stage]

    def finished(self) -> None:
        self.file.unlink(missing_ok=True)


def tools(lab: "Lab", jobs: list[Job], tries: int, trial: str = "") -> dict[str, list["Result"]]:
    """Stage 1. Every job, several times, with no model."""
    trial, got, done = trial or f"tools@{int(time.time())}", {}, lab.restore(trial)
    if lab.show:
        old = [r for (_, _, side), r in done.items() if side == "tools"]
        lab.show.stage("The tools alone, no model", len(jobs) * tries, len(old), sum(r.ok for r in old), alone=True)
    for j in jobs:
        rs = []
        for s in seeds(tries):
            if (old := done.get((j.name, s, "tools"))) is not None:
                lab._alone[j.name, s] = old
                rs.append(old)
            elif not lab.stopping and (r := lab.tools_alone(j, s)) is not None and not lab.stopping:
                lab._record(trial, "", "tools", r)
                rs.append(r)
        if lab.stopping:
            break
        got[j.name] = rs
        bad = next((r for r in rs if not r.ok), None)
        lab.say(f"  {j.name:<22} " + ("no tools-only steps are known for it" if not rs else f"{sum(r.ok for r in rs)} of {len(rs)}, {sum(r.seconds for r in rs) / len(rs):.1f} s each"
                                      + (f"  TOOL FAULT: {'; '.join(bad.evidence)[:300]}" if bad else "")))
    return got


def cost(lab: "Lab", model: Any, stage1: dict[str, list["Result"]], repeats: int) -> tuple[float, float]:
    """The least and the most a model run is likely to cost, from what the tools alone made it read."""
    pin, pout = getattr(model, "price", (0.0, 0.0))
    cheap = getattr(model, "price_cached", None)
    cheap = pin * 0.1 if cheap is None else cheap
    lo = hi = 0.0
    for rs in stage1.values():
        if not rs or not all(r.ok for r in rs):
            continue
        d = rs[0].data
        calls, top, read = d["model_calls"], d["peak_context"] * 1.4, d["input"] * 1.4          # newer tokenizers count more than 4 letters each
        look = 1.5 * (read / max(calls, 1)) + 2000                    # the second look reads the record of what was done, and sends some work back
        n = times(rs[0].job, repeats)
        lo += n * (look * pin + 200 * pout) / 1e6
        hi += n * (2 * look * pin * 1.25 + 2 * 800 * pout) / 1e6
        lo += n * (top * pin * 1.25 + max(read - top, 0) * cheap + calls * 250 * pout) / 1e6
        hi += n * (2.5 * top * pin * 1.25 + 4 * read * cheap + 3 * calls * 800 * pout) / 1e6
    return lo, hi


def minutes(lab: "Lab", todo: list[tuple[Job, int]]) -> str:
    """How long so many runs of each job are likely to take, from what this model's earlier runs took."""
    rows = lab.store.all("SELECT job, seconds, data FROM lab_runs WHERE model=? AND standin=0 AND side IN ('bench','with','without') AND seconds>0 ORDER BY id DESC LIMIT 200", (lab.model_name,))
    if lab.look:                             # runs from before the second look took part would make it sound shorter than it is
        rows = [r for r in rows if json.loads(r["data"] or "{}").get("looks")]
    if len(rows) < 5:
        return ""
    kinds = {j.name: j.kind for j in lab.jobs}
    mean = lambda xs: sum(xs) / len(xs) if xs else 0                                                    # noqa: E731
    total = 0.0
    for j, n in todo:
        one = mean([r["seconds"] for r in rows if r["job"] == j.name]) or mean([r["seconds"] for r in rows if kinds.get(r["job"]) == j.kind]) or mean([r["seconds"] for r in rows])
        total += one * n
    m = total / 60 / max(lab.workers, 1)
    return f"about {max(1, round(m))} to {max(2, round(m * 1.5))} minutes, going by its last {len(rows)} runs"


def model(lab: "Lab", jobs: list[Job], repeats: int, trial: str = "", side: str = "bench") -> list["Result"]:
    """Stage 2. The same jobs and seeds with the model, nothing learned in play."""
    from .run import NOT_SET_UP
    trial, done = trial or f"bench@{int(time.time())}", lab.restore(trial, jobs)
    most = max((times(j, repeats) for j in jobs), default=0)
    todo = [(j, s) for s in seeds(most) for j in jobs if s in seeds(times(j, repeats))]
    out = [r for j, s in todo if (r := done.get((j.name, s, side))) is not None]
    of, had = len(todo), len(out)
    todo = [(j, s) for j, s in todo if (j.name, s, side) not in done]
    if had:
        lab.say(f"  ({had} of {of} were done before, {sum(r.ok for r in out)} of them right.)")
    if lab.show:
        lab.show.stage(lab.model_name, of, had, sum(r.ok for r in out))
    todo.sort(key=lambda x: x[0].kind != "desktop")          # these need the mouse, so they go first and the person gets it back
    odd = 0                                                  # tasks in a row that couldn't be set up: one says little, many say that nothing can
    hands = sum(j.kind == "desktop" for j, _ in todo)
    lost = 0
    mean = lambda: sum(r.seconds for r in out) / len(out) if out else 0.0                                 # noqa: E731

    def one(x: tuple[int, tuple[Job, int]]) -> "Result | None":
        n, (j, s) = x
        if lab._broke_limit() or lost >= 2 or odd >= 4 or lab.stopping or not lab.time_for(mean()):
            return None
        r = lab.once(j, s, Knowledge("none"), note=f"{had + n + 1} of {of}, {j.name}")
        lab._record(trial, "", side, r)
        return r

    for n, ((j, s), r) in enumerate(zip(todo, lab._spread(one, enumerate(todo), lab.workers))):
        if hands and n == hands and not lab.stopping:
            lab.say("  (The mouse is yours again. The rest runs in the background.)")
        if r is None or r.void:
            lab.cut = True
        if r is None or lab.stopping and r.void:
            continue
        if r.void and r.void.startswith(NOT_SET_UP):
            odd += 1
            lab.say(f"  {j.name:<22} not counted: {r.void}")
            continue
        odd = 0
        if r.void:
            lost += 1
            lab.say(f"  {j.name:<22} not counted: {r.void}")
            continue
        out.append(r)
        lab.left = mean() * (len(todo) - n - 1) / max(lab.workers, 1)
        lab.say(f"  {j.name:<22} {'right' if r.ok else 'WRONG'}, {r.steps} steps{f" (tools alone {r.data['tools_steps']})" if r.data.get('tools_steps') else ''}, {r.seconds:.0f} s" + (f", ${r.cost:.3f}" if r.cost else "")
                + (", after the second look sent it back" if r.ok and not r.data.get("first_ok", True) else "")
                + ("" if r.ok else f"\n    {r.broke or r.detail}\n    fault: {r.blame}. {r.evidence[0] if r.evidence else ''}"))
    lab.left = 0.0
    return out


KEEP = ("watched", "steps", "tools_steps", "model_calls", "input", "output", "cached", "written", "cost", "model_seconds", "tool_seconds", "waited_seconds", "tool_errors", "tool_retries", "bad_calls", "peak_context",
        "pictures", "fresh_starts", "asked", "risky", "blocked", "stopped", "false_done", "gave_up", "model_retries", "rev", "first_ok", "looks", "off", "without", "resaved")


def second_look(runs: list[dict[str, Any]]) -> dict[str, int]:
    """What the second look did: right or wrong before it, right or wrong after."""
    seen = [r for r in runs if r.get("looks")]
    return {"seen": len(seen), "wrong_before": sum(not r["first_ok"] for r in seen), "caught": sum(not r["first_ok"] and r["looks"][0]["passed"] is False for r in seen),
            "mended": sum(not r["first_ok"] and bool(r["ok"]) for r in seen), "false_alarms": sum(bool(r["first_ok"]) and r["looks"][0]["passed"] is False for r in seen),
            "spoiled": sum(bool(r["first_ok"]) and not r["ok"] for r in seen), "no_answer": sum(r["looks"][0]["passed"] is None for r in seen)}


def report(lab: "Lab", mod: Any, stage1: dict[str, list["Result"]], stage2: list["Result"], planned: int) -> dict[str, Any]:
    n, ok = len(stage2), sum(r.ok for r in stage2)
    return {"what": "Aura's lab jobs: the tools alone, then a model", "when": time.strftime("%Y-%m-%d"), **code(), **machine(), "model": describe(mod),
            **({"watched": True} if lab.show else {}), "tools": {j: [sum(r.ok for r in rs), len(rs)] for j, rs in stage1.items()}, "tool_faults": {j: r.evidence for j, rs in stage1.items() for r in rs if not r.ok},
            "right": ok, "of": n, "planned": planned, "range": [round(x, 3) for x in interval(ok, n)], "cost": round(lab.spent, 4),
            "faults": dict(Counter(r.blame for r in stage2 if not r.ok)),
            "runs": [{"job": r.job, "seed": r.seed, "ok": r.ok, "wrong": (r.broke or r.detail)[:300], "fault": r.blame, "evidence": r.evidence, "place": r.place, "seconds": round(r.seconds, 1),
                      **{k: r.data.get(k) for k in KEEP}} for r in stage2]}


def at_once(mod: Any, n: int = 3) -> dict[str, float]:
    """Does the model's server answer several at the same time, or one after another? Helpers save time only when it does."""
    def one(k: int) -> tuple[float, int]:
        t0 = time.monotonic()
        r = mod.complete("Answer in plain text.", [Turn("user", f"Write the numbers from {k * 100 + 1} to {k * 100 + 60} as words, one on each line.")], [])
        return time.monotonic() - t0, r.usage.output or rough_tokens(r.text, [])
    one(1)                                           # the first answer may wait for the model to be loaded
    t, wrote = one(2)
    t0 = time.monotonic()
    with ThreadPoolExecutor(n) as pool:
        all_of = list(pool.map(one, range(3, 3 + n)))
    took = time.monotonic() - t0
    return {"at_once": n, "alone_s": round(t, 1), "together_s": round(took, 1), "times_as_fast": round((sum(w for _, w in all_of) / max(took, 0.01)) / (max(wrote, 1) / max(t, 0.01)), 1)}


def arm() -> bool:
    return platform.machine().lower() in ("arm64", "aarch64")


def outside(lab: "Lab", runs: list["Result"], of: int, which: str = "miniwob") -> str:
    """A public benchmark's score, beside public ones and beside what Aura did before on this computer. For the person's eyes only."""
    from .outside import miniwob, osworld, screen, terminal
    n, ok = len(runs), sum(r.ok for r in runs)
    if not n:
        return "Nothing was finished, so there is no score."
    lo, hi = interval(ok, n)
    out = [f"{({'miniwob': 'MiniWoB++', 'terminal': 'Terminal-Bench 2.1', 'desktop': 'OSWorld on a screen'}.get(which, "OSWorld, office files"))}: right in {ok} of {n}, {100 * ok / n:.0f}%. " + (f"Only {n} of the {of} were done, picked by chance, so" if n < of else "Going by chance alone,")
           + f" it could be anything from {100 * lo:.0f}% to {100 * hi:.0f}%."]
    if (left := [r for r in runs if not r.ok and r.job.split("/")[0].removeprefix("miniwob-") in miniwob.PASSWORDS]):
        out.append(f"{len(left)} of the misses want a password typed, which Aura leaves to you.")
    here = [(100 * ok / n, "this run")]
    past: dict[str, list[int]] = {}
    for r in lab.store.all("SELECT trial, ok, data FROM lab_runs WHERE side='outside' AND job LIKE ? AND model=? ORDER BY id", (which + "-%", lab.model_name)):
        d = json.loads(r["data"] or "{}")
        if not d.get("void"):
            past.setdefault(d.get("commit") or d.get("code") or "?", []).append(r["ok"])
    now = next((r.data.get("commit") or r.data.get("code") for r in runs), "")
    here += [(100 * sum(v) / len(v), f"Aura {k} before, {len(v)} tasks") for k, v in past.items() if k != now]
    if which == "miniwob":
        public = miniwob.PUBLIC
        out.append("Beside public scores, percent of all 125 tasks in five variants. Those were given the task in words beforehand, here Aura reads it on the page:")
    elif which == "terminal":
        public = {k: v for k, (v, _) in terminal.PUBLIC.items()}
        cost = sum(r.cost for r in runs) / n
        out.append("Beside public scores, percent of all 89 tasks, one try each. Those models all worked in the same plain program and on rented Intel computers; here it is Aura with its own tools"
                   + (f", on the {terminal.ALL - len(terminal.NOT_ON_ARM | terminal.BROKEN)} tasks whose own answer works on a computer like this one" if arm() else "") + ". So this is a rough comparison"
                   + (f". A task cost ${cost:.2f} here, and there ${min(c for _, c in terminal.PUBLIC.values()):.2f} to ${max(c for _, c in terminal.PUBLIC.values()):.2f}" if cost else "") + ":")
    else:
        kinds = {k: [r.ok for r in runs if r.job.startswith(f"{which}-{k}-")] for k in screen.KINDS}
        out.append("By kind: " + ", ".join(f"{screen.KINDS[k][0]} {sum(v)} of {len(v)}" for k, v in kinds.items() if v) + ".")
        if (by := sum(bool(r.data.get("resaved")) for r in runs if r.ok)):
            out.append(f"{by} of the right ones count as right because LibreOffice saved the file once before it was compared, as it does in OSWorld's own test. Without that it would be {ok - by} of {n}.")
        if which == "desktop":
            runs = [r for r in runs if not r.job.startswith("desktop-os-")]
            if not runs:
                return "\n".join([*out, "OSWorld gives no public scores for its tasks about the system alone, so there is nothing to put beside it."])
            here = [(100 * sum(r.ok for r in runs) / len(runs), "this run")]
        public = {k: 100 * sum(v) / sum(n for _, n in osworld.KINDS.values()) for k, v in osworld.PUBLIC.items()}
        out.append(f"Beside public scores, percent of all {sum(n for _, n in osworld.KINDS.values())} office tasks. " + ("Those ran on OSWorld's own virtual machines and some went by pictures alone; this desktop is made after theirs:" if which == "desktop" else
                   f"Those had the file open in LibreOffice and worked mostly with the mouse; here Aura changes the file itself, in the {osworld.ALL} tasks where only the file counts. So this is a rough comparison:"))
    for p, who in sorted([*here, *((v, k) for k, v in public.items())], reverse=True):
        out.append(f"  {'>' if (p, who) in here else ' '} {p:5.1f}  {who}")
    return "\n".join(out)


def words(rep: dict[str, Any]) -> str:
    """The short version, to read or paste."""
    m, runs = rep["model"], rep["runs"]
    t = [sum(x) for x in zip(*rep["tools"].values())] or [0, 0]
    out = [f"Tools alone: right in {t[0]} of {t[1]}." + (f" Left out for a tool fault: {', '.join(rep['tool_faults'])}." if rep["tool_faults"] else "")]
    if runs:
        lo, hi = rep["range"]
        med = lambda k: sorted(r[k] or 0 for r in runs)[len(runs) // 2]                               # noqa: E731
        out += [f"{m['model']}: right in {rep['right']} of {rep['of']} (true rate likely {lo:.0%} to {hi:.0%}).",
                f"Cost ${rep['cost']:.2f}" + (f", ${rep['cost'] / rep['right']:.3f} for each job done right" if rep["right"] and rep["cost"] else "") + ".",
                f"Middle job: {med('seconds'):.0f} s ({med('model_seconds'):.0f} s model, {med('tool_seconds'):.0f} s tools), {med('steps')} steps where the tools alone take {med('tools_steps')}."]
        if (x := second_look(runs))["seen"]:
            out.append(f"Second look: {x['wrong_before']} of {x['seen']} finished jobs were wrong; it caught {x['caught']} and {x['mended']} ended right. "
                       f"It sent back {x['false_alarms']} that were right; {x['spoiled']} of those that were right ended wrong." + (f" It gave no clear answer {x['no_answer']} times." if x["no_answer"] else ""))
        wrong = [r for r in runs if not r["ok"]]
        if wrong:
            out.append("Wrong: " + "; ".join(f"{j}{f' {n} times' if n > 1 else ''} (fault: {f})" for (j, f), n in Counter((r["job"], r["fault"]) for r in wrong).items()) + ".")
        if any(r["false_done"] for r in runs):
            out.append(f"Said it was done when it wasn't: {sum(r['false_done'] for r in runs)}.")
        if rep["of"] < rep["planned"]:
            out.append(f"{rep['planned'] - rep['of']} planned jobs weren't done or don't count.")
    return "\n".join(out)


def dump(rep: dict[str, Any]) -> str:
    from ..check import scrub
    from ..trace import redact
    return redact(scrub(json.dumps(rep, indent=1, ensure_ascii=False, default=str)))


__all__ = ["AT_LEAST", "Notes", "cost", "dump", "minutes", "model", "report", "second_look", "seeds", "tools", "words"]
