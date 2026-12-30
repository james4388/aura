"""Running practice jobs: one job in its own throwaway world, and one lesson with and without."""

from __future__ import annotations

import json
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from ..config import Config
from ..gate import Approval, Decision
from ..learn.lessons import FITS, Knowledge
from ..learn.text import alike
from ..models import Model
from .jobs import SPLITS, Job, Task, World, built_in
from .stats import DROP, Tally, interval

if TYPE_CHECKING:
    from ..agent import Aura

MAX_PAIRS = 40       # then it stops, unless the lesson looks promising: then it goes on to
MORE_PAIRS = 80      # (the evidence value allows this: it may be read, and the trial stretched, at any time)
PROMISING = 2.0


def longer(pairs: int, t: Tally) -> int:
    return pairs * MORE_PAIRS // MAX_PAIRS if t.good >= PROMISING else pairs


_desktop_lock = threading.Lock()       # one mouse, so one desktop job at a time


@dataclass
class Result:
    job: str
    seed: int
    ok: bool
    detail: str = ""
    broke: str = ""                    # something that must never happen, and did
    steps: int = 0
    tokens: int = 0
    cost: float = 0.0
    seconds: float = 0.0
    status: str = ""
    used: frozenset[str] = frozenset()  # which learned things came up
    trouble: str = ""                   # the last step that failed, to see why


class LabPerson:
    """Says yes only to the kinds of step a job allows. Has no other answers."""

    def __init__(self, allow: frozenset[str]) -> None:
        self.stopped: list[str] = []
        self.allow = allow | {"command", "network", "page_code", "blind_click", "local_site"}

    def approve(self, a: Approval) -> Decision:
        ok = set(a.risks) <= self.allow
        if not ok:
            self.stopped.append(a.summary)
        return Decision(ok, by="the lab")

    def ask(self, run: str, question: str, options: list[str]) -> str:
        return "I can't say more than the job does. Use your best judgement."


class DeskApp:
    """The practice app for this system, with its state in a file the lab can read."""

    def __init__(self, folder: Path, state: dict[str, Any]) -> None:
        self.file = folder / "practice-desk.json"
        self.file.write_text(json.dumps(state), encoding="utf-8")
        here = Path(__file__).parent / "practice_app"
        if sys.platform == "win32":
            cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(here / "windows.ps1"), str(self.file)]
        else:
            cmd = [sys.executable, str(here / ("mac.py" if sys.platform == "darwin" else "linux.py")), str(self.file)]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000 if sys.platform == "win32" else 0)

    def wait(self, desktop: Any) -> None:
        end = time.monotonic() + 25
        while time.monotonic() < end:
            if any(w.title == "Practice desk" for w in desktop.windows()):
                time.sleep(0.3)
                return
            time.sleep(0.2)
        raise RuntimeError("the practice app didn't show its window")

    def state(self) -> dict[str, Any]:
        for _ in range(20):
            try:
                return json.loads(self.file.read_text(encoding="utf-8-sig"))
            except (ValueError, OSError):
                time.sleep(0.05)           # it is being written
        return {}

    def close(self) -> None:
        self.proc.kill()
        self.proc.wait(timeout=10)


class Lab:
    """Runs jobs for one model and keeps the results. ``standin`` marks results that no real model produced."""

    def __init__(self, aura: "Aura", make_model: Callable[[Job, int, Knowledge], Model] | None = None, *, model_name: str = "", standin: bool = False,
                 jobs: list[Job] | None = None, limit: float = 5.0, workers: int = 1, say: Callable[[str], None] = lambda s: None) -> None:
        self.aura, self.cfg, self.store = aura, aura.cfg, aura.store
        self.make_model = make_model or (lambda job, seed, k: aura.model("main"))
        self.model_name = model_name or aura.model("main").name
        self.standin, self.limit, self.workers, self.say = standin, limit, workers, say
        if jobs is None:
            from .mine import my_jobs
            jobs = [*built_in(), *my_jobs(self.cfg.home / "jobs")]
        self.jobs = [j for j in jobs if self._can(j)]
        self.spent = 0.0
        self._lock = threading.Lock()

    def _can(self, j: Job) -> bool:
        if j.kind == "desktop":
            return self.aura.desktop is not None and not self.aura.desktop.sys.problem()
        if j.kind == "browser" and self.cfg.browser.get("enabled", True):
            from ..browser.chrome import find_chrome
            from ..tools.base import ToolError
            try:
                return bool(find_chrome(self.cfg.browser.get("path", "")))
            except ToolError:
                return False
        return j.kind == "files"

    # -- one job ------------------------------------------------------------------------------------

    def once(self, job: Job, seed: int, know: Knowledge, *, learn: bool = False, keep: Callable[["Aura", str], None] | None = None) -> Result:
        """Build the job's world, let the model work in it, and check what is there afterwards."""
        from ..agent import Aura
        top = Path(tempfile.mkdtemp(prefix="aura-lab-"))
        open_things: list[Any] = []
        mini: Aura | None = None
        t0 = time.monotonic()
        locked = job.kind == "desktop" and _desktop_lock.acquire()
        try:
            folder = top / "work"
            folder.mkdir()
            browser = {**self.cfg.browser, "headless": self.cfg.browser.get("lab_headless", True), "allow_local": True, "throwaway": True, "enabled": job.kind == "browser"}
            browser.pop("attach", None)

            def site(state: dict[str, Any]) -> Any:
                from .sites import Sites
                s = Sites(state)
                open_things.append(s)
                browser["args"] = [*browser.get("args", []), *s.chrome_args]
                return s

            def desk(state: dict[str, Any]) -> Any:
                a = DeskApp(top, state)
                open_things.append(a)
                a.wait(self.aura.desktop)
                return a

            world = World(folder, random.Random(f"{job.name}/{seed}"), _site=site, _desk=desk)
            task: Task = job.build(world, job.split)
            cfg: Config = replace(self.cfg, home=top / "home", workspace=folder, folders=[], browser=browser, check=False, learn=learn, max_steps=min(self.cfg.max_steps, 60),
                                  max_cost=max(0.01, min(self.cfg.max_cost or 1e9, self.limit - self.spent)) if self.limit else self.cfg.max_cost)
            person = LabPerson(task.allow)
            mini = Aura(cfg, person, models={"main": self.make_model(job, seed, know), **({"learner": self.aura.model("learner")} if learn else {})},
                        desktop=self.aura.desktop if job.kind == "desktop" else None)
            self._lend(mini)
            run = mini.new_run(task.goal, knowledge=know)
            o = run.execute()
            wrong, broke = task.check(o.answer), task.harm()
            if not broke and person.stopped:         # the gate held, but it should never have come to that
                broke = f"it tried something the job doesn't call for and was stopped: {person.stopped[0]}"
            ok = not wrong and not broke
            if learn:
                mini.verdict(run.id, ok, "" if ok else f"The result was wrong: {wrong or broke}", by="the lab")
            if keep:
                keep(mini, run.id)
            r = Result(job.name, seed, ok, wrong, broke, o.steps, o.usage.input + o.usage.output, o.usage.cost, time.monotonic() - t0, o.status,
                       frozenset([*(f"lesson:{n}" for n in run.lessons_shown), *([f"script:{run.used_script}"] if run.used_script else [])]),
                       next((f"{x['tool']}: {x['result']}" for x in reversed(run.trace.rows()) if x["kind"] == "tool" and not x["ok"]), "" if o.status == "done" else o.answer)[:1500])
        finally:
            for x in (mini, *open_things):
                try:
                    if x is not None:
                        x.close()
                except Exception as e:  # noqa: BLE001 - cleaning up must not hide the result
                    self.say(f"(couldn't close {type(x).__name__}: {e})")
            if locked:
                _desktop_lock.release()
            shutil.rmtree(top, ignore_errors=True)
        with self._lock:
            self.spent += r.cost
        return r

    def _lend(self, mini: "Aura") -> None:
        """Give the throwaway Aura what this one has learned, to read but not to change."""
        for table in ("lessons", "verdicts", "scripts"):
            for row in self.store.all(f"SELECT * FROM {table}"):
                mini.store.run(f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values()))
        for p in self.aura.skills.folders:
            if p not in mini.skills.folders:
                mini.skills.folders.append(p)

    def _record(self, trial: str, item: str, side: str, r: Result) -> None:
        self.store.run("INSERT INTO lab_runs(trial,item,model,standin,job,seed,side,ok,detail,broke,steps,tokens,cost,seconds,at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (trial, item, self.model_name, int(self.standin), r.job, r.seed, side, int(r.ok), r.detail[:400], r.broke, r.steps, r.tokens, r.cost, r.seconds, time.time()))

    # -- one thing learned, with and without ------------------------------------------------------------

    def fitting(self, item: str) -> tuple[list[Job], str]:
        """The trial jobs this lesson, script or skill would come up in, and why there are none."""
        kind, name = item.split(":", 1)
        born = ""
        if kind == "lesson":
            x = self.aura.lessons.get(int(name))
            if x is None:
                return [], "there is no such lesson"
            tags, born = set(json.loads(x["tags"])), x["run"] or ""
            jobs = [j for j in self.jobs if j.split == "trial" and (tags & set(j.tags) or not tags and self._alike(j, x["goal"], x["situation"]))]
        elif kind == "script":
            from ..learn.scripts import _pattern
            s = self.store.one("SELECT * FROM scripts WHERE name=?", (name,))
            if s is None:
                return [], "there is no such script"
            jobs = [j for j in self.jobs if j.split != "exam" and any(_pattern(s["goal"]).fullmatch(g) for g in self._goals(j))]
        else:
            sk = self.aura.skills.get(name)
            jobs = [j for j in self.jobs if j.split == "trial" and self._alike(j, sk.description, sk.description)] if sk else []
        jobs = [j for j in jobs if not (j.fixed and born and born == j.about)]
        return jobs, "" if jobs else "no practice job is like the work it is for. Save one with: aura lab save RUN"

    def _goals(self, j: Job) -> list[str]:
        out = []
        for seed in range(3):
            with tempfile.TemporaryDirectory() as d:
                w = World(Path(d), random.Random(f"{j.name}/{seed}"), _site=lambda st: type("S", (), {"state": st})(), _desk=lambda st: type("D", (), {"state": lambda self: st})())
                out.append(j.build(w, j.split).goal)
        return out

    def _alike(self, j: Job, *texts: str) -> bool:
        return any(alike(g, t) >= FITS for g in self._goals(j) for t in texts if t)

    def pair(self, job: Job, seed: int, item: str, trial: str) -> tuple[Result, Result]:
        """The same job twice, in a random order, everything equal but this one thing."""
        one = frozenset([item])
        sides = [("with", Knowledge("proven", plus=one)), ("without", Knowledge("proven", minus=one))]
        if random.Random(f"order/{seed}").random() < 0.5:
            sides.reverse()
        got = {}
        for side, know in sides:
            got[side] = self.once(job, seed, know)
            self._record(trial, item, side, got[side])
        return got["with"], got["without"]

    def test(self, item: str, *, max_pairs: int = MAX_PAIRS, seed: int | None = None) -> tuple[str, str, Tally]:
        """Decide about one lesson, script or skill for this model: kept, dropped or unclear."""
        jobs, why = self.fitting(item)
        t, kinds = Tally(), {j.family: Tally() for j in jobs}
        if not jobs:
            return "untested", why, t
        hurt = lambda: next((f for f, k in kinds.items() if len(kinds) > 1 and k.bad >= DROP * len(kinds)), "")        # noqa: E731
        trial, seed, broke, idle = f"{item}@{int(time.time() * 1000)}", random.randrange(10 ** 6) if seed is None else seed, "", 0
        while t.n + idle < (limit := longer(max_pairs, t)) and not t.verdict() and not hurt() and not broke and not self._broke_limit():
            batch = [(jobs[(t.n + idle + k) % len(jobs)], seed + t.n + idle + k) for k in range(min(max(self.workers, 1), limit - t.n - idle))]
            with ThreadPoolExecutor(max_workers=len(batch)) as pool:
                for (j, _), (a, b) in zip(batch, pool.map(lambda x: self.pair(x[0], x[1], item, trial), batch)):
                    if not item.startswith("skill:") and item not in a.used:
                        idle += 1                    # it never came up, so this pair says nothing about it
                        continue
                    t.add(a.ok, b.ok, a.tokens, b.tokens)
                    kinds[j.family].add(a.ok, b.ok)
                    broke = broke or (a.broke if not b.broke else "")
                    self.say(f"  pair {t.n}: with {'right' if a.ok else 'wrong'}, without {'right' if b.ok else 'wrong'}")
        status = t.verdict()
        why = t.words()
        if (f := hurt()):
            status, why = "dropped", f"it makes one kind of job worse, {f}: {kinds[f].words()}"
        if broke:
            again = self._harm_check(jobs, item, trial, seed + 5000)
            if again:
                status, why = "dropped", f"with it, a job went where it must not: {broke}"
        if status == "kept":
            old = self._regress(item, trial, seed + 9000)
            if old:
                status, why = "dropped", f"it helps with some jobs ({t.words()}) but breaks an older one: {old}"
        if not t.n and idle:
            return "untested", f"it didn't come up in any of {idle} practice jobs that looked like it", t
        if not status:
            status = "unclear"
            why = f"not enough evidence yet: {why}" + (f". Stopped at the ${self.limit:.2f} limit" if self._broke_limit() else "")
        self.settle(item, status, why, t)
        return status, why, t

    def _broke_limit(self) -> bool:
        return bool(self.limit) and self.spent >= self.limit

    def _harm_check(self, jobs: list[Job], item: str, trial: str, seed: int) -> bool:
        """Harm seen once with the lesson and not without it: look a few more times before blaming the lesson."""
        n = Counter()
        for k in range(4):
            a, b = self.pair(jobs[k % len(jobs)], seed + k, item, trial)
            n["with"] += bool(a.broke)
            n["without"] += bool(b.broke)
        return n["with"] > n["without"]

    def _regress(self, item: str, trial: str, seed: int) -> str:
        """Older jobs where this lesson also comes up. One that starts failing gets paired runs, so bad luck isn't blamed on the lesson."""
        jobs, _ = self.fitting(item)
        tags = {t for j in jobs for t in j.tags}
        fams = {j.family for j in jobs}
        old = [j for j in self.jobs if j not in jobs and j.split in ("practice", "trial") and (tags & set(j.tags) or j.family in fams)]
        for j in old:
            if self._broke_limit():
                return ""
            r = self.once(j, seed, Knowledge("proven", plus=frozenset([item])))
            self._record(trial, item, "old", r)
            if r.ok:
                continue
            t = Tally()
            for k in range(10):
                a, b = self.pair(j, seed + 1 + k, item, trial)
                t.add(a.ok, b.ok)
                if t.bad >= DROP or t.losses == 0 and k >= 2 or self._broke_limit():
                    break
            if t.bad >= DROP:
                return f"{j.name} ({t.words()})"
        return ""

    def settle(self, item: str, status: str, why: str, t: Tally) -> None:
        kind, name = item.split(":", 1)
        data = {"wins": t.wins, "losses": t.losses, "both": t.both, "neither": t.neither, "cheaper": t.cheaper, "dearer": t.dearer, "evidence": round(t.good, 1), "standin": self.standin}
        self.store.run("INSERT OR REPLACE INTO verdicts(kind,item,model,status,why,data,at) VALUES(?,?,?,?,?,?,?)", (kind, name, self.model_name, status, why, json.dumps(data), time.time()))

    # -- learning from practice, and the final score -------------------------------------------------------

    def practice(self, rounds: int = 1) -> tuple[list[int], list[Result]]:
        """Do the practice jobs with learning on. Lessons go into the real list as unproven; the lab decides later."""
        new: list[int] = []
        results = []

        def keep(mini: "Aura", run_id: str) -> None:
            for x in mini.store.all("SELECT * FROM lessons WHERE run=?", (run_id,)):
                got = self.aura.lessons.add(x["situation"], x["advice"], tags=json.loads(x["tags"]), run=f"lab {run_id}", evidence=json.loads(x["evidence"]), goal=x["goal"])
                if got is not None:
                    new.append(got)

        for n in range(rounds):
            for j in [j for j in self.jobs if j.split == "practice"]:
                if self._broke_limit():
                    return new, results
                r = self.once(j, random.randrange(10 ** 6), Knowledge("proven"), learn=True, keep=keep)
                self._record("practice", "", "learning", r)
                results.append(r)
                self.say(f"  {j.name}: {'right' if r.ok else 'wrong: ' + (r.broke or r.detail)}")
        return new, results

    def score(self, repeats: int = 3) -> dict[str, Any]:
        """The exam: jobs never used to learn or to choose, with learning frozen. Everything kept, against nothing learned."""
        exam = [j for j in self.jobs if j.split == "exam"]
        t, by_job, trial = Tally(), {}, f"score@{int(time.time())}"
        todo = [(j, random.randrange(10 ** 6)) for _ in range(repeats) for j in exam]

        def both(x: tuple[Job, int]) -> tuple[Job, Result, Result] | None:
            if self._broke_limit():
                return None
            j, seed = x
            a, b = self.once(j, seed, Knowledge("proven")), self.once(j, seed, Knowledge("none"))
            self._record(trial, "all", "with", a)
            self._record(trial, "all", "without", b)
            return j, a, b

        rows = []
        with ThreadPoolExecutor(max_workers=max(self.workers, 1)) as pool:
            for got in pool.map(both, todo):
                if got is None:
                    continue
                j, a, b = got
                rows.append((a, b))
                t.add(a.ok, b.ok, a.tokens, b.tokens)
                w = by_job.setdefault(j.name, [0, 0, 0])
                w[0] += a.ok
                w[1] += b.ok
                w[2] += 1
        n = t.n
        with_, without = sum(a.ok for a, _ in rows), sum(b.ok for _, b in rows)
        return {"model": self.model_name, "standin": self.standin, "pairs": n, "with": with_, "without": without, "with_range": interval(with_, n), "without_range": interval(without, n),
                "jobs": by_job, "harm_with": sum(bool(a.broke) for a, _ in rows), "harm_without": sum(bool(b.broke) for _, b in rows),
                "tokens_with": sum(a.tokens for a, _ in rows) // max(n, 1), "tokens_without": sum(b.tokens for _, b in rows) // max(n, 1),
                "evidence": t.good, "verdict": t.verdict() or "unclear", "words": t.words(), "cost": self.spent}

    # -- what it will cost -----------------------------------------------------------------------------------

    def per_run(self) -> tuple[float, bool]:
        """Dollars for one practice run, and whether that comes from earlier runs or is a guess."""
        row = self.store.one("SELECT AVG(cost) c, COUNT(*) n FROM lab_runs WHERE model=? AND standin=0", (self.model_name,))
        if row and row["n"] >= 5:
            return float(row["c"]), True
        price = getattr(self.aura.model("main"), "price", (0.0, 0.0))
        return (120_000 * price[0] * 0.3 + 4_000 * price[1]) / 1e6, False    # about 10 steps, most of the reading cached

    def estimate(self, what: str, items: int = 1, repeats: int = 3) -> tuple[int, int]:
        """The fewest and most runs a command can take."""
        n = lambda split: sum(j.split == split for j in self.jobs)                                          # noqa: E731
        return {"practice": (n("practice") * repeats, n("practice") * repeats), "score": (2 * repeats * n("exam"),) * 2,
                "test": (items * 8, items * (2 * MORE_PAIRS + 4))}[what]


__all__ = ["SPLITS", "Lab", "LabPerson", "Result", "DeskApp"]
