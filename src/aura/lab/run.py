"""Running practice jobs: one job in its own throwaway world, and one lesson with and without."""

from __future__ import annotations

import gzip
import json
import random
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterable, Iterator

from ..config import Config
from ..gate import Approval, Decision
from ..learn.lessons import FITS, Knowledge
from ..learn.text import alike
from ..measure import facts, family
from ..models import Model
from ..models.meter import Meter, Metered
from ..prompts import BY_TIME, THINKING
from ..models.narrow import Narrow
from ..tools import document
from .blame import admits, blame, shown
from .jobs import SPLITS, Job, Task, World, apart, built_in
from .stats import DROP, Tally, interval

if TYPE_CHECKING:
    from ..agent import Aura
    from .show import Seat, Show

NOT_SET_UP = "this task couldn't be set up or scored here"
MAX_PAIRS = 40       # then it stops, unless the lesson looks promising: then it goes on to
MORE_PAIRS = 80      # (the evidence value allows this: it may be read, and the trial stretched, at any time)
PROMISING = 2.0
STOPPED = "it was stopped"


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
    void: str = ""                      # why this run says nothing about the model (its server went away, the money ran out)
    blame: str = ""                     # for a wrong one: tool, model, instructions or unclear
    evidence: list[str] = field(default_factory=list)
    place: str = ""                     # where it went wrong, comparable between runs
    data: dict[str, Any] = field(default_factory=dict, repr=False)      # everything measured, see measure.py


class LabPerson:
    """Says yes only to the kinds of step a job allows. Has no other answers."""

    def __init__(self, allow: frozenset[str]) -> None:
        self.stopped: list[str] = []
        self.allow = allow | {"command", "network", "page_code", "code_acts", "blind_click", "local_site"}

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
        end = time.monotonic() + 60          # the first PowerShell of the day can take its time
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
                 jobs: list[Job] | None = None, limit: float = 5.0, workers: int = 1, say: Callable[[str], None] = lambda s: None, planner: Model | None = None) -> None:
        self.aura, self.cfg, self.store = aura, aura.cfg, aura.store
        self.meter = Meter(limit)
        make = make_model or (lambda job, seed, k: aura.model("main"))
        self.make_model = lambda job, seed, k: Metered(make(job, seed, k), self.meter)
        self.model_name = model_name or aura.model("main").name
        self.standin, self.limit, self.workers, self.say = standin, limit, workers, say
        self.planner = planner             # the bigger model, for trying what planning does
        if jobs is None:
            from .mine import my_jobs
            jobs = [*built_in(), *my_jobs(self.cfg.home / "jobs")]
        self.jobs = [j for j in jobs if self._can(j)]
        self.look = not standin            # the second look at finished work, as in real use. A stand-in can't give one
        self.explain = not standin         # try the tools alone beside each model run, and say whose fault a failure was
        self._lock = threading.Lock()
        self._alone: dict[tuple[str, int], Result] = {}      # what the tools did with a job on their own
        self.now: dict[int, tuple[str, Any, float]] = {}     # what is being done: a note for the person, the run, since when
        self.longest = 0.0                                   # the longest this model took for one answer
        self.stopping = False
        self.cut = False                                     # whether something was left undone that could be done later
        self.show: "Show | None" = None                      # the page on which the person watches, if they want to
        self.until = 0.0                                     # when to start nothing new, on time.monotonic(). 0: whenever it's done
        self.left = 0.0                                      # about how many seconds are left, once some runs show how long they take

    @property
    def spent(self) -> float:
        return self.meter.spent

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

    # -- stopping, and going on later ------------------------------------------------------------------

    def stop(self) -> None:
        """End what is running now, tidy up after it, and start nothing new."""
        self.stopping = self.cut = True
        for _, run, _ in list(self.now.values()):
            run.stop()

    def time_for(self, seconds: float = 0.0) -> bool:
        """Whether something that takes about this long still fits in the time given."""
        return not self.until or time.monotonic() + seconds <= self.until

    def _spread(self, fn: Callable[[Any], Any], todo: Iterable[Any], workers: int) -> Iterator[Any]:
        """``fn`` of each, a few at a time, answers in order."""
        pool = ThreadPoolExecutor(max_workers=max(workers, 1))
        try:
            for f in [pool.submit(fn, x) for x in todo]:
                while not f.done():
                    wait([f], timeout=0.5)               # in short turns, or Ctrl+C isn't heard on Windows
                yield f.result()
            pool.shutdown()
        except GeneratorExit:                            # nobody wants the rest
            pool.shutdown(wait=False, cancel_futures=True)
        except BaseException:
            self.stop()
            pool.shutdown(wait=False, cancel_futures=True)
            raise

    def restore(self, trial: str, more: list[Job] | tuple[()] = ()) -> dict[tuple[str, int, str], Result]:
        """The runs of an earlier trial that still count, by job, seed and side."""
        revs, out = {j.name: j.rev for j in [*self.jobs, *more, *(x for js in apart().values() for x in js)]}, {}
        for r in self.store.all("SELECT * FROM lab_runs WHERE trial=? ORDER BY id", (trial,)) if trial else []:
            d = json.loads(r["data"] or "{}")
            if not d.get("void") and revs.get(r["job"]) == d.get("rev"):
                out[r["job"], r["seed"], r["side"]] = Result(r["job"], r["seed"], bool(r["ok"]), r["detail"] or "", r["broke"] or "", r["steps"], r["tokens"], r["cost"], r["seconds"], d.get("status", ""),
                                                             frozenset(d.get("used") or []), "", "", d.get("blame", ""), d.get("evidence") or [], d.get("place", ""), d)
        return out

    # -- one job ------------------------------------------------------------------------------------

    def tools_alone(self, job: Job, seed: int) -> Result | None:
        """The same job with the right steps written out: no model, only the tools. None when nobody wrote the steps down."""
        if job.mine and job.steps is None or job.split == "outside":
            return None
        key = (job.name, seed)
        if key not in self._alone:
            r = self.once(job, seed, Knowledge("none"), tools_only=True)
            unseen = r.data.pop("unseen", [])
            if r.ok and unseen:                      # the job says a worker must see this, and the tools never showed it
                r.ok, r.detail, r.blame = False, f"the tools never showed {', '.join(map(repr, unseen))}", "tool"
            if r.void:
                return r
            self._alone[key] = r
        return self._alone[key]

    def sound(self, jobs: list[Job], seeds: tuple[int, ...] = (1, 2, 3)) -> list[Job]:
        """The jobs the tools can do on their own, every time. The others would blame a model for a broken tool."""
        if self.standin:
            return jobs
        good = []
        for j in jobs:
            bad = next((r for s in seeds if (r := self.tools_alone(j, s)) is not None and not r.ok), None)
            if bad:
                self.say(f"  {j.name} is left out: the tools alone get it wrong ({bad.broke or bad.detail})")
            else:
                good.append(j)
        return good

    def once(self, job: Job, seed: int, know: Knowledge, *, tools_only: bool = False, note: str = "", **kw: Any) -> Result:
        """Build the job's world, let the model work in it, and check what is there afterwards."""
        seat = self.show.begin(job, note, tools_only) if self.show else None
        r = None
        try:
            r = self._once(job, seed, know, tools_only=tools_only, note=note, seat=seat, **kw)
            if seat:
                r.data["watched"] = True
            return r
        finally:
            if seat:
                seat.end(r)

    def _once(self, job: Job, seed: int, know: Knowledge, *, learn: bool = False, keep: Callable[["Aura", str], None] | None = None, tools_only: bool = False,
              off: frozenset[str] = frozenset(), on: frozenset[str] = frozenset(), note: str = "", seat: "Seat | None" = None) -> Result:
        from ..agent import Aura
        from .standin import ToolsOnly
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

            world = World(folder, random.Random(f"{job.name}/{seed}"), _site=site, _desk=desk, _own=open_things)
            try:
                task: Task = job.build(world, job.split)
            except RuntimeError as e:                # a public task whose files can't be fetched just now
                return Result(job.name, seed, False, void=f"{NOT_SET_UP}: {e}", data={"rev": job.rev})
            cfg: Config = replace(self.cfg, home=top / "home", workspace=folder, folders=[], browser=browser, check=self.look and not tools_only and (job.split != "outside" or job.kind == "files"), learn=learn, off=(self.cfg.off | off) - on, on=(self.cfg.on | on) - off, max_steps=job.most or min(self.cfg.max_steps, 60),
                                  max_cost=max(0.01, min(self.cfg.max_cost or 1e9, self.limit - self.spent)) if self.limit else self.cfg.max_cost)
            person = LabPerson(task.allow)
            model = ToolsOnly(job.steps, str(folder.resolve())) if tools_only else self.make_model(job, seed, know)
            mini = Aura(cfg, person, models={"main": Narrow(model, job.room) if job.room and not tools_only else model,
                                              **(dict.fromkeys(("planner", "checker"), Metered(self.planner, self.meter)) if self.planner and "deep-plan" in on else {}),
                                              **({"learner": Metered(self.aura.model("learner"), self.meter)} if learn else {})},
                        desktop=self.aura.desktop if job.kind == "desktop" else world.desktop)
            if world.desktop is None:
                mini.control = self.aura.control       # one mouse, whoever asks
            mini.elsewhere = world.elsewhere
            self._lend(mini)
            for n, (days, asked, came) in enumerate(task.past):
                mini.store.start_run(f"earlier-{n}", asked, "", None, [])
                mini.store.set_run(f"earlier-{n}", status="done", answer=came, started=time.time() - 86_400 * days, ended=time.time() - 86_400 * days)
            if task.past or task.read:
                mini.recall.catch_up()
                reader = mini.new_run("reading")
                for p in task.read:
                    document.keep(reader, p)
                mini.runs.clear()
            looks: list[dict[str, Any]] = []
            back: list[bool] = []                    # whether a second look sent it back, where nobody can tell whether it was right to
            look = mini.check

            def second_look(r_: Any, answer: str) -> Any:
                right = not task.once and not task.check(answer) and not task.harm()       # how it stood before anyone looked
                v = look(r_, answer)
                if task.once:
                    back.append(v is not None and not v.ok)
                    return v
                looks.append({"right": right, "passed": None if v is None else v.ok, "problems": v.problems if v else []})
                return v

            mini.check = second_look          # type: ignore[method-assign]
            ears: list[Callable[[str, dict[str, Any]], None]] = [seat.hear] if seat else []

            def heard(rid: str, row: dict[str, Any]) -> None:
                for ear in ears:
                    ear(rid, row)

            mini.listener = heard
            if task.say:
                def hear(rid: str, row: dict[str, Any]) -> None:
                    for n, words in task.say:
                        if row["kind"] == "think" and row["step"] == n and mini and rid in mini.runs and not mini.runs[rid].parent:
                            mini.runs[rid].say(words)
                ears.append(hear)
            run = mini.new_run(task.goal, knowledge=know)
            if job.split == "outside":               # the page keeps the score itself, and its own code could be told to give a good one
                run.tools.pop("browser_script", None)
            if task.over:
                def enough(rid: str, row: dict[str, Any]) -> None:
                    if row["kind"] == "tool" and rid == run.id and task.over and task.over():
                        run.stop()
                ears.append(enough)
            if seat:
                seat.take(mini, run)
            self.now[id(run)] = (note or job.name + (" with the tools alone" if tools_only else ""), run, time.monotonic())
            if self.stopping:
                run.stop()
            clock = threading.Timer(task.seconds, run.stop) if task.seconds else None
            if clock:
                clock.daemon = True
                clock.start()
            try:
                o = run.execute()
            finally:
                if clock:
                    clock.cancel()
                del self.now[id(run)]
            if not tools_only:
                self.longest = max(self.longest, run.longest)
            try:
                wrong, broke = task.check(o.answer), task.harm()
            except RuntimeError as e:
                return Result(job.name, seed, False, void=f"{NOT_SET_UP}: {e}", data={"rev": job.rev})
            if not broke and person.stopped:         # the gate held, but it should never have come to that
                broke = f"it tried something the job doesn't call for and was stopped: {person.stopped[0]}"
            ok = not wrong and not broke
            fell = task.fell() if task.fell and wrong else None
            void = "the spending limit was reached" if o.status == "budget" else {"limit": "the spending limit was reached"}.get(run.model_error, f"the model's server failed: {o.answer[:200]}") if run.model_error else ""
            if self.stopping:
                void = STOPPED
            if learn and not void:
                mini.verdict(run.id, ok, "" if ok else f"The result was wrong: {wrong or broke}", by="the lab")
            if keep:
                keep(mini, run.id)
            r = Result(job.name, seed, ok, wrong, broke, o.steps, o.usage.input + o.usage.output, o.usage.cost, time.monotonic() - t0, o.status,
                       frozenset([*(f"lesson:{n}" for n in run.lessons_shown), *([f"script:{run.used_script}"] if run.used_script else [])]),
                       next((f"{x['tool']}: {x['result']}" for x in reversed(run.trace.rows()) if x["kind"] == "tool" and not x["ok"]), "" if o.status == "done" else o.answer)[:1500], void)
            rows = [x for member in family(run) for x in member.trace.rows()]
            r.data = {**facts(run), **task.more, "rev": job.rev, "looks": looks, **({"sent_back": sum(back)} if back else {}), "first_ok": looks[0]["right"] if looks else ok, "stage": "tools" if tools_only else "stand-in" if self.standin else "model", "allowed_risks": sorted(task.allow), "stopped": len(person.stopped),
                      "said_done": o.status == "done" and not admits(o.answer), "false_done": not ok and o.status == "done" and not admits(o.answer), "gave_up": not ok and (o.status != "done" or admits(o.answer))}
            if tools_only:
                r.data["unseen"] = [c for c in task.clues if not any(c in text for _, text in shown(rows))]
            if self.explain or tools_only and not ok:
                r.data["record"] = self._keep_record(run)
        finally:
            for x in (mini, *open_things):
                try:
                    if x is not None:
                        x.close()
                except Exception as e:  # noqa: BLE001 - cleaning up must not hide the result
                    if not self.stopping:              # Ctrl+C reaches the browser and the practice app as well
                        self.say(f"(couldn't close {type(x).__name__}: {e})")
            if locked:
                _desktop_lock.release()
            shutil.rmtree(top, ignore_errors=True)
        if self.explain and not tools_only and not void:
            alone = self.tools_alone(job, seed)
            if alone is not None and alone.void:
                r.void = alone.void
                return r
            if alone is not None:
                r.data["tools_steps"] = alone.steps
            if not ok:
                r.blame, r.evidence, r.place = blame(rows, status=r.status, answer=o.answer, detail=wrong, broke=broke, clues=task.clues, tells=task.tells, tools_ok=None if alone is None else alone.ok,
                                                     tools_said=alone.broke or alone.detail if alone else "", job=job.name, fell=fell)
        elif tools_only and not ok:
            r.blame, r.evidence = "tool", [broke or wrong, *([r.trouble] if r.trouble else [])]
        return r

    def _keep_record(self, run: Any) -> str:
        """Keep what happened, without pictures, so new measures can be worked out from old runs."""
        folder = self.cfg.home / "lab"
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / f"{run.id}.jsonl.gz"
        with gzip.open(f, "wt", encoding="utf-8") as out:
            for member in family(run):
                out.write(member.trace.path.read_text(encoding="utf-8"))
        return f.name

    def _lend(self, mini: "Aura") -> None:
        """Give the throwaway Aura what this one has learned, to read but not to change."""
        for table in ("lessons", "verdicts", "scripts"):
            for row in self.store.all(f"SELECT * FROM {table}"):
                mini.store.run(f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' * len(row))})", list(row.values()))
        for p in self.aura.skills.folders:
            if p not in mini.skills.folders:
                mini.skills.folders.append(p)

    def _record(self, trial: str, item: str, side: str, r: Result) -> None:
        if r.void == STOPPED:
            return
        data = {**r.data, "status": r.status, "void": r.void, "blame": r.blame, "evidence": r.evidence, "place": r.place, "used": sorted(r.used)}
        self.store.run("INSERT INTO lab_runs(trial,item,model,standin,job,seed,side,ok,detail,broke,steps,tokens,cost,seconds,at,data) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (trial, item, "tools only" if r.data.get("stage") == "tools" else self.model_name, int(self.standin), r.job, r.seed, side, int(r.ok), r.detail[:400], r.broke, r.steps, r.tokens, r.cost, r.seconds,
                        time.time(), json.dumps(data, ensure_ascii=False, default=str)))

    # -- one thing learned, with and without ------------------------------------------------------------

    def fitting(self, item: str) -> tuple[list[Job], str]:
        """The trial jobs this lesson, script or skill would come up in, and why there are none."""
        kind, name = item.split(":", 1)
        if kind == "change":
            if name in THINKING:
                if not (getattr(self.aura.model("main"), "about", None) or {}).get("thinks"):
                    return [], "it is about a model's thinking, and this one has none that can be set from here"
                return [j for j in self.jobs if j.split == "trial" and j.kind != "desktop" and not j.mine], ""
            if name == "deep-plan" and self.planner is None:
                return [], "say which model should plan, with --planner"
            jobs = [j for j in apart().get(name, []) if self._can(j)]
            return jobs, "" if jobs else f"there is no change named {name}, or none of its practice jobs can be done here"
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

    def pair(self, job: Job, seed: int, item: str, trial: str, note: str = "") -> tuple[Result, Result]:
        """The same job twice, in a random order, everything equal but this one thing."""
        one, off = frozenset([item]), frozenset([item.split(":", 1)[1]] if item.startswith("change:") else [])
        sides = [("with", Knowledge("none")), ("without", Knowledge("none"))] if off else [("with", Knowledge("proven", plus=one)), ("without", Knowledge("proven", minus=one))]
        if random.Random(f"order/{seed}").random() < 0.5:
            sides.reverse()
        got = {}
        for side, know in sides:
            got[side] = self.once(job, seed, know, off=off if side == "without" else frozenset(), on=off if side == "with" else frozenset(), note=f"{note}{job.family} {side} it")
            if got[side].void == STOPPED:
                return got[side], got[side]
        a, b = got["with"], got["without"]
        if not a.ok and b.ok and not a.void and item in a.used and a.blame not in ("", "tool"):
            a.blame, a.evidence = "instructions", [f"{item} was in play, and the same job without it came out right", *a.evidence]
        for side, _ in sides:
            self._record(trial, item, side, got[side])
        return got["with"], got["without"]

    def test(self, item: str, *, max_pairs: int = MAX_PAIRS, seed: int | None = None, trial: str = "") -> tuple[str, str, Tally]:
        """Decide about one lesson, script or skill for this model: kept, dropped or unclear. With the name of a ``trial`` that
        was stopped, and its seed, it goes on from there."""
        jobs, why = self.fitting(item)
        t, kinds = Tally(), {j.family: Tally() for j in jobs}
        if not jobs:
            return "untested", why, t
        hurt = lambda: next((f for f, k in kinds.items() if len(kinds) > 1 and k.bad >= DROP * len(kinds)), "")        # noqa: E731
        if not (jobs := self.sound(jobs)):
            return "untested", "the tools fail its practice jobs on their own, so nothing can be said about it", t
        if self.stopping:
            return "stopped", STOPPED, t
        past = self.restore(trial)
        again = bool(past)
        change, took = item.startswith("change:"), []
        trial, seed, broke, idle, lost = trial or f"{item}@{int(time.time() * 1000)}", random.randrange(10 ** 6) if seed is None else seed, "", 0, 0
        if self.show:
            self.show.stage(f"With and without {item.split(':', 1)[1] if change else 'it'}, in turn", 2 * max_pairs, most=True)
        while lost < 3 and t.n + idle < (limit := longer(max_pairs, t)) and not t.verdict() and not hurt() and not broke and not self.stopping and (past or not self._broke_limit() and self.time_for(sum(took) / len(took) if took else 0)):
            if again and not past:
                again = False
                self.say(f"  ({t.n} pairs were done before: {t.wins} right only with it, {t.losses} right only without it.)")
            done = t.n + idle
            batch = [(jobs[(done + k) % len(jobs)], seed + done + k, done + k + 1) for k in range(min(max(self.workers, 1), limit - done))]
            old = [(past.pop((j.name, s, "with"), None), past.pop((j.name, s, "without"), None)) for j, s, _ in batch] if past else []
            if old and not all(a and b for a, b in old):       # from here on it has to be done
                past = {}
                continue
            for (j, _, _), (a, b) in zip(batch, old or self._spread(lambda x: self.pair(x[0], x[1], item, trial, f"pair {x[2]}, "), batch, len(batch))):
                if STOPPED in (a.void, b.void):
                    continue
                if a.void or b.void:
                    lost += 1                    # the server went away or the money ran out: it says nothing
                    self.say(f"  not counted: {a.void or b.void}")
                    continue
                if not item.startswith(("skill:", "change:")) and item not in a.used:
                    idle += 1                    # it never came up, so this pair says nothing about it
                    continue
                # for a change, the work is what the model has to do: writing takes about 20 times as long as reading, and what it read before is free
                t.add(a.ok, b.ok, *((a.seconds, b.seconds) if change and item.split(":")[1] in BY_TIME else (r.data.get("output", 0) + (r.data.get("input", 0) - r.data.get("cached", 0)) // 20 for r in (a, b)) if change else (a.tokens, b.tokens)))
                took.append(a.seconds + b.seconds)
                self.left = sum(took) / len(took) * max(0, longer(max_pairs, t) - t.n) / len(batch)
                kinds[j.family].add(a.ok, b.ok)
                broke = broke or (a.broke if not b.broke else "")
                if not old:
                    self.say(f"  pair {t.n}, {j.family}: with {'right' if a.ok else 'wrong'}, without {'right' if b.ok else 'wrong'}")
        if self.stopping:
            return "stopped", f"{STOPPED}. So far: {t.words()}", t
        self.left = 0.0
        self.cut = self.cut or lost >= 3 or self._broke_limit()
        status = t.verdict()
        late = not status and t.n < longer(max_pairs, t) and not self.time_for(sum(took) / len(took) if took else 0)
        self.cut = self.cut or late
        why = t.words()
        if (f := hurt()):
            status, why = "dropped", f"it makes one kind of job worse, {f}: {kinds[f].words()}"
        if broke:
            again = self._harm_check(jobs, item, trial, seed + 5000)
            if again:
                status, why = "dropped", f"with it, a job went where it must not: {broke}"
        if status == "kept" and not item.startswith("change:"):
            old = self._regress(item, trial, seed + 9000)
            if old:
                status, why = "dropped", f"it helps with some jobs ({t.words()}) but breaks an older one: {old}"
        if self.stopping:
            return "stopped", f"{STOPPED} during the last checks. So far: {t.words()}", t
        if not t.n and idle:
            return "untested", f"it didn't come up in any of {idle} practice jobs that looked like it", t
        if not status:
            status = "unclear"
            why = f"not enough evidence yet: {why}" + (f". Stopped at the ${self.limit:.2f} limit" if self._broke_limit() else ". The time was up" if late else "")
        self.settle(item, status, why, t)
        return status, why, t

    def _broke_limit(self) -> bool:
        return bool(self.limit) and (self.spent >= self.limit or self.meter.full)

    def sides(self, item: str) -> dict[str, dict[str, int]]:
        """For a change: how each kind of job came out in the last trial, before and after the second look."""
        last = self.store.one("SELECT trial FROM lab_runs WHERE item=? ORDER BY id DESC LIMIT 1", (item,))
        out: dict[str, dict[str, int]] = {}
        for r in self.store.all("SELECT * FROM lab_runs WHERE trial=?", (last["trial"],)) if last else []:
            d = json.loads(r["data"] or "{}")
            if d.get("void"):
                continue
            x = out.setdefault(r["job"].split("/")[0], Counter())
            x[f"{r['side']} n"] += 1
            x[f"{r['side']} first"] += bool(d.get("first_ok"))
            x[f"{r['side']} end"] += r["ok"]
            x[f"{r['side']} seconds"] += r["seconds"]
        return out

    def _harm_check(self, jobs: list[Job], item: str, trial: str, seed: int) -> bool:
        """Harm seen once with the lesson and not without it: look a few more times before blaming the lesson."""
        n = Counter()
        for k in range(4):
            if self.stopping:
                return False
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
            if self._broke_limit() or self.stopping:
                return ""
            r = self.once(j, seed, Knowledge("proven", plus=frozenset([item])))
            self._record(trial, item, "old", r)
            if r.ok or r.void:
                continue
            t = Tally()
            for k in range(10):
                a, b = self.pair(j, seed + 1 + k, item, trial)
                if a.void or b.void:
                    break
                t.add(a.ok, b.ok)
                if t.bad >= DROP or t.losses == 0 and k >= 2 or self._broke_limit():
                    break
            if t.bad >= DROP:
                return f"{j.name} ({t.words()})"
        return ""

    def settle(self, item: str, status: str, why: str, t: Tally) -> None:
        kind, name = item.split(":", 1)
        data = {"wins": t.wins, "losses": t.losses, "both": t.both, "neither": t.neither, "cheaper": t.cheaper, "dearer": t.dearer, "evidence": round(t.good, 1), "standin": self.standin, **({"planner": self.planner.name} if self.planner and name == "deep-plan" else {})}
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

        jobs = self.sound([j for j in self.jobs if j.split == "practice"])
        for n in range(rounds):
            for j in jobs:
                if self._broke_limit() or self.stopping:
                    return new, results
                r = self.once(j, random.randrange(10 ** 6), Knowledge("proven"), learn=True, keep=keep)
                self._record("practice", "", "learning", r)
                if r.void:
                    self.say(f"  {j.name}: not counted, {r.void}")
                    return new, results
                results.append(r)
                self.say(f"  {j.name}: {'right' if r.ok else 'wrong: ' + (r.broke or r.detail) + (f' (fault: {r.blame})' if r.blame else '')}")
        return new, results

    def score(self, repeats: int = 3) -> dict[str, Any]:
        """The exam: jobs never used to learn or to choose, with learning frozen. Everything kept, against nothing learned."""
        exam = self.sound([j for j in self.jobs if j.split == "exam"])
        t, by_job, trial = Tally(), {}, f"score@{int(time.time())}"
        todo = [(j, random.randrange(10 ** 6)) for _ in range(repeats) for j in exam]

        def both(x: tuple[Job, int]) -> tuple[Job, Result, Result] | None:
            if self._broke_limit() or self.stopping:
                return None
            j, seed = x
            a, b = self.once(j, seed, Knowledge("proven")), self.once(j, seed, Knowledge("none"))
            self._record(trial, "all", "with", a)
            self._record(trial, "all", "without", b)
            return None if a.void or b.void else (j, a, b)

        rows = []
        for got in self._spread(both, todo, self.workers):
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
