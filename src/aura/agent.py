"""Aura as a whole: settings, storage, hands and know-how, shared by every run."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Callable

from .config import Config
from .checker import Verdict, check_work
from .gate import Away, Person
from .learn.lessons import Lessons
from .learn.reconcile import learn_from
from .learn.scripts import Scripts
from .container import Container
from .control import Control
from .loop import MAX_DEPTH, MAX_HELPERS, Outcome, Run
from .models import Model, ModelError
from .recall import Recall
from .sandbox import Sandbox
from .skills import Skills
from .store import Store, task_lines
from .tools import before, files, plain, shell, steps
from .tools.base import Tool, clip


class Aura:
    def __init__(self, cfg: Config | None = None, person: Person | None = None,
                 listener: Callable[[str, dict[str, Any]], None] | None = None, *, models: dict[str, Model] | None = None,
                 desktop: Any = "auto") -> None:
        self.cfg = cfg or Config.load()
        self.cfg.ensure()
        self.person: Person = person or Away()
        self.name_jobs = False                       # give long requests a short name: where there is a list of jobs to look at
        self.listener = listener
        self.policy: dict[str, str] = {}
        self.store = Store(self.cfg.home / "aura.db")
        self.sandbox = Sandbox(self.cfg.workspace, self.cfg.sandbox, self.cfg.docker_image)
        self.skills = Skills([self.cfg.home / "skills", self.cfg.workspace / "skills", *self.cfg.skill_folders])
        self.lessons = Lessons(self.store, self.cfg.unproven)
        self.scripts = Scripts(self.store)
        self.recall = Recall(self.store, self.cfg.remember)
        self.control = Control(self.cfg.home)
        self.elsewhere: Container | None = None           # where the work is done, when not on this computer: for tests in a container
        self.helper_slots = threading.Semaphore(MAX_HELPERS)
        self.runs: dict[str, Run] = {}
        self._models = dict(models or {})
        self._models_cache: dict[str, Model] = {}
        self._desktop = desktop
        self._browser: Any = None
        self._addons: list[Any] | None = None
        self._lock = threading.RLock()

    # -- models -------------------------------------------------------------------------

    def model(self, role: str = "main") -> Model:
        with self._lock:
            if self._models and (role in self._models or "main" in self._models):
                return self._models.get(role) or self._models["main"]
            name = self.cfg.model_name(role)
            key = f"cfg:{name}"
            if key not in self._models_cache:
                self._models_cache[key] = self.cfg.model(role)
            return self._models_cache[key]

    def planner(self) -> Model | None:
        """The model picked to plan jobs and to step in, or None when none is, or it is the one that does the work anyway."""
        if self._models:
            return self._models.get("planner")
        if os.environ.get("AURA_MODEL") or self.cfg.roles.get("planner") in (None, "", self.cfg.model_name("main")):
            return None
        return self.model("planner")

    def reload(self) -> None:
        """Take in settings that changed while Aura is open. Jobs at work keep the model they started with."""
        new = Config.load(self.cfg.home)
        with self._lock:
            for k in ("models", "roles", "folders", "check", "learn", "max_cost", "max_steps", "own_chrome", "permission"):
                setattr(self.cfg, k, getattr(new, k))
            self._models_cache.clear()
            if new.workspace != self.cfg.workspace:
                self.cfg.workspace = new.workspace
                self.cfg.ensure()
                self.sandbox = Sandbox(new.workspace, self.cfg.sandbox, self.cfg.docker_image)
                self.skills = Skills([self.cfg.home / "skills", new.workspace / "skills", *self.cfg.skill_folders])

    # -- hands ---------------------------------------------------------------------------

    @property
    def browser(self) -> Any:
        """The browser, started the first time a run needs it."""
        with self._lock:
            if self._browser is None:
                from .browser.chrome import Browser
                self._browser = Browser(self.cfg)
            return self._browser

    @property
    def desktop(self) -> Any:
        """This computer's desktop, or None where there is none Aura can drive."""
        with self._lock:
            if self._desktop == "auto":
                from .desktop.hands import open_desktop
                self._desktop = open_desktop()
            return self._desktop

    def addons(self) -> list[Tool]:
        with self._lock:
            if self._addons is None:
                from .tools.mcp import connect_all
                self._addons = connect_all(self.cfg.mcp)
            return [t for server in self._addons for t in server.tools]

    def tools_for(self, run: Run) -> dict[str, Tool]:
        """The tools a run gets. Fixed for the whole run, so the conversation's start never changes."""
        from .tools import browse, desk
        tools = [*(files.TOOLS if "open-files" not in run.without else files.OLD_TOOLS), *shell.TOOLS, *plain.TASK_TOOLS, *plain.PERSON_TOOLS, *plain.WEB_TOOLS]
        tools += plain.SKILL_TOOLS[0 if run.skills.names() else 1: None if run.depth == 0 else 1]         # with no skills yet, a model that sees the tool tries names that aren't there
        if run.depth < MAX_DEPTH and "helpers" not in run.without:
            tools += plain.AGENT_TOOLS
        if self.cfg.browser.get("enabled", True):
            tools += [t for t in browse.TOOLS if t.name != "browser_fill" or "fill-forms" not in run.without]
        if not run.depth and not run.background and self.desktop is not None:       # one job drives this computer; helpers and background jobs never do
            tools += [t for t in desk.TOOLS if t.name != "desktop_fill" or "together" not in run.without]
        tools += self.addons()
        if run.depth == 0:
            tools.append(self.scripts.tool())
        if self.cfg.remember and "look-back" not in run.without:
            tools += before.TOOLS
        if "write-steps" not in run.without:
            tools += steps.TOOLS
        had = {t.name: t for t in tools}
        return self.elsewhere.tools(run, had) if self.elsewhere else had

    # -- running --------------------------------------------------------------------------

    def new_run(self, goal: str, **kw: Any) -> Run:
        run = Run(self, goal, **kw)
        self.runs[run.id] = run
        return run

    def do(self, goal: str, **kw: Any) -> Outcome:
        return self.new_run(goal, **kw).execute()

    def resume(self, run_id: str, say: str = "", files: list[Path] | None = None) -> Run:
        row = self.store.get_run(run_id)
        if row is None:
            raise KeyError(f"there is no run {run_id}")
        run = Run(self, row["goal"], run_id=run_id)
        run.load()
        if say:
            if (tasks := self.store.tasks(run_id)):              # one list for the whole session: what is asked now joins it
                run.last_added = []
                self.store.add_task(clip(" ".join(say.split()), 120), None, run_id, helper="")
                say += "\n\n(Your task list. The last line is this new request.)\n" + task_lines(self.store.tasks(run_id))
            run.say(say, files)
            from .models import Turn
            run._add(Turn("user", run._messages()))
        self.store.set_run(run_id, status="running")
        self.runs[run_id] = run
        return run

    def release(self, run: Run) -> None:
        """Give back what a run was holding."""
        if self._browser is not None:
            if run is run.root:
                self._browser.leave_tabs(run.id)
            else:
                self._browser.close_tabs(run.id)
        if self._desktop not in (None, "auto"):
            self._desktop.release(run.id)
        self.control.release(run)

    def close(self) -> None:
        for r in list(self.runs.values()):
            r.stop()
        if self._browser is not None:
            self._browser.close()
        for a in self._addons or []:
            a.close()
        self.store.close()

    # -- know-how --------------------------------------------------------------------------

    def hints(self, run: Run) -> str:
        """Lessons and saved scripts that fit this job, for the start of the conversation."""
        if run.parent or run.knowledge.mode == "none" and not run.knowledge.plus:
            return ""
        parts = [self.lessons.hints(run), self.scripts.hints(run)]
        return "\n\n".join(p for p in parts if p)

    def lessons_for(self, run: Run, tags: list[str]) -> str:
        """Lessons about a site or app, given the moment a run first gets there."""
        return self.lessons.for_tags(run.root, tags) if run.root.knowledge.mode != "none" or run.root.knowledge.plus else ""

    def try_script(self, run: Run) -> tuple[str, str] | None:
        if run.parent:
            return None
        return self.scripts.try_exact(run)

    def check(self, run: Run, answer: str) -> Verdict | None:
        try:
            return check_work(self.model("checker"), run, answer)
        except ModelError as e:
            run.trace.add("check", error=str(e))
            return None

    def after_run(self, run: Run) -> None:
        if self.name_jobs:
            run.name_it()
        try:
            self.recall.job(run, run.trace.rows())
        except Exception as e:  # noqa: BLE001 - nor may keeping it for later
            run.trace.add("error", error=f"{type(e).__name__}: {e}", what="remembering")
        if not self.cfg.learn or run.knowledge.mode != "live":
            return
        try:
            learn_from(self, run)
        except Exception as e:  # noqa: BLE001 - learning must never spoil a finished job
            run.trace.add("error", error=f"{type(e).__name__}: {e}", what="learning")

    def verdict(self, run_id: str, ok: bool, note: str = "", by: str = "person") -> None:
        """What the person (or a benchmark) says about a finished run. It outranks Aura's own checker."""
        row = self.store.get_run(run_id)
        if row is None:
            raise KeyError(f"there is no run {run_id}")
        self.store.set_run(run_id, outcome="ok" if ok else "bad", outcome_by=by, note=note)
        self.lessons.score(run_id, ok)
        self.scripts.settle(run_id, ok)
        run = self.runs.get(run_id) or _finished(self, row)
        run.trace.add("verdict", ok=ok, note=note, by=by)
        if not self.cfg.learn:
            return
        if ok:
            self.scripts.consider(run)
        elif note:
            learn_from(self, run, correction=note)


def _finished(aura: Aura, row: dict[str, Any]) -> Run:
    """A finished run opened again only to learn from its record."""
    run = Run(aura, row["goal"], run_id=row["id"], model=_NoModel())
    run.outcome = Outcome(run.id, row["status"], row["answer"], steps=row["steps"] or 0)
    run.steps = row["steps"] or 0
    return run


class _NoModel:
    name, context, vision = "none", 1, False

    def complete(self, *a: Any) -> Any:
        raise ModelError("this run is finished", "bad_request")

