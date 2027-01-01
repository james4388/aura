"""The loop: look, choose, act, check, until the job is done.

One ``Run`` is one job. It owns a conversation that is only ever added to; when
that gets long it writes itself a hand-over and starts a fresh one. Every step
goes through the gate and into the trace, so a run can be stopped and picked up
again, and learned from afterwards.
"""

from __future__ import annotations

import hashlib
import json
import queue
import re
import shutil
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .autopilot import review
from .planner import plan, step_in
from .context import DOWN_TO, STILL_TOO_MUCH, Room, persons_words, put_away
from .gate import Denied, Gate, Theirs
from .learn.lessons import Knowledge
from .models.openai import near
from .models import Call, Image, Model, ModelError, Reply, Result, Turn, Usage, rough_tokens, thinking
from .measure import facts
from .prompts import BY_TIME, CHANGES, HANDOVER, UNPROVEN, system_prompt
from .store import task_lines, waits_for
from .tools.base import SKIP, Out, Tool, ToolError, clip, fix_args, gist, short_title
from .trace import Trace, new_id

if TYPE_CHECKING:
    from .agent import Aura

STOPPED = "Stopped before it was finished. It can be picked up again from here."
PARALLEL = {"read_file", "list_files", "find_text", "ask_table", "fetch_page", "listen"}
MAX_DEPTH = 2
MAX_HELPERS = 4


class Stopped(ModelError):
    """The person stopped the run while the model was thinking."""


@dataclass
class Outcome:
    """How a run ended. status: done, stopped, stuck, failed, budget, refused"""

    run: str
    status: str
    answer: str
    ok: bool | None = None          # did it do what was asked? None = nobody and nothing could tell
    by: str = ""                    # who says so: person, bench, checker
    steps: int = 0
    asked: int = 0
    usage: Usage = field(default_factory=Usage)
    used_script: str = ""


class Refs:
    """The refs one run was shown, over all its tabs. A number is never used twice."""

    def __init__(self) -> None:
        self.next = 1
        self.seen: dict[str, str] = {}
        self.where: dict[str, str] = {}              # and the page each was on
        self.alone: set[str] = set()                 # those that were the only one of their kind and name there


def folder_note(folder: Path, most: int = 40) -> str:
    """What is in a folder, one level deep. When there is a lot, the part that changed last."""
    try:
        there = [(p, p.stat().st_mtime, p.is_dir()) for p in folder.iterdir() if not p.name.startswith(".") and p.name not in SKIP]
    except OSError:
        return ""
    show = sorted(sorted(there, key=lambda x: -x[1])[:most], key=lambda x: (not x[2], x[0].name.lower()))
    return "\n".join(p.name[:120] + ("/" if d else "") for p, _, d in show) + (f"\n(and {len(there) - most} more that changed longer ago)" if len(there) > most else "\n(That is all there is in it.)" if there else "")


def given_note(files: list[Path]) -> str:
    """The files the person handed over, by name and size. What is in them, the model looks up itself."""
    rows = []
    for p in files[:50]:
        try:
            size = p.stat().st_size
            rows.append(f"- {p}" + (" (a folder)" if p.is_dir() else f" ({size / 1_000_000:.1f} MB)" if size >= 1_000_000 else f" ({max(1, size // 1000)} KB)"))
        except OSError:
            rows.append(f"- {p} (it isn't there any more)")
    return "The person gave you " + ("this file" if len(files) == 1 else "these files") + ", which you may read:\n" + "\n".join(rows)


class Run:
    def __init__(self, aura: "Aura", goal: str, *, run_id: str = "", parent: "Run | None" = None, name: str = "",
                 model: Model | None = None, folder: Path | None = None, knowledge: Knowledge | None = None, background: bool = False) -> None:
        self.aura, self.cfg, self.store, self.skills = aura, aura.cfg, aura.store, aura.skills
        self.goal, self.parent, self.name = goal.strip(), parent, name
        self.background = background or bool(parent and parent.background)      # works without the mouse, the keyboard and the apps
        self.knowledge = knowledge or (parent.knowledge if parent else Knowledge())
        self.lessons_shown: list[int] = []
        self.id = run_id or new_id()
        self.root: Run = parent.root if parent else self
        self.root_id = self.root.id
        self.depth = parent.depth + 1 if parent else 0
        self.model: Model = model or aura.model("helper" if parent else "main")
        self.without: frozenset[str] = frozenset(c for c in CHANGES if not self._uses(c))        # the changes to Aura's ways that this run goes without
        self._worker = thinking(self.model, "think-less" in self.without, "keep-thoughts" not in self.without)
        self.sandbox = aura.sandbox
        self.permission = (self.store.get_run(self.id) or {}).get("permission", "") if run_id and not parent else ""      # the person's choice for this one job, before the one for all
        if parent:
            self.gate: Gate = parent.gate
        else:
            self.gate = Gate(aura.person, aura.policy)
            self.gate.mode = lambda: self.permission or self.cfg.permission
            self.gate.reviewer = lambda a: review(self, a)
        self.trace = Trace(self.cfg.home / "runs" / self.id, aura.listener)
        self.folder = (folder or self.cfg.workspace).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.stop_event = threading.Event()
        self.paused = threading.Event()        # the person asked for a break; helpers go by the main job's
        self.inbox: "queue.Queue[str]" = queue.Queue()
        self.turns: list[Turn] = []
        self.usage = Usage()
        self.budget = self.cfg.max_cost
        self.steps = 0
        self.steps_until = aura.cfg.max_steps        # then the person is asked
        self.seen_files: dict[Path, int] = {}
        self.made: set[Path] = set()
        self.touched: list[Path] = []
        self.used_skills: set[str] = set()
        self.read_outside = False
        self.given: list[Path] = self.root.given if self.root is not self else []      # files the person handed over with the job: these it may read wherever they are
        self.refs = Refs()
        self.acted = False
        self.tags: set[str] = set()
        self.children: dict[str, tuple[Run, threading.Thread, list[Outcome]]] = {}
        self.last_added: list[int] = []        # the task lines that were added last: the next ones wait for them
        self.line = 0                          # the task line this helper does
        self.holding = False                   # it has not begun, because its line waits for others
        self._reminded = False
        self._fresh: list[int] = []                  # after which steps a new conversation was started
        self.outcome: Outcome | None = None
        self.model_error = ""          # why the model's server ended this run, if it did
        self.used_script = ""          # the saved script this run replayed, if any
        self.script_note = ""          # what the replay did, for the start of the conversation
        self._new_tags: list[str] = []
        self.moved = ""                              # what a step just changed that the next ones, sent along with it, could not know
        self._repeat: tuple[str, int] = ("", 0)
        self._fails = 0
        self.helped, self.helped_at = 0, 0     # how often the planner stepped in, and at which step it last did
        self._system = ""

    def _uses(self, change: str) -> bool:
        """Settings first, then what this model's own trials showed, then how it is for a model that hasn't tried it."""
        if change in self.cfg.off or change in self.cfg.on:
            return change not in self.cfg.off
        if change in BY_TIME:                        # that a server isn't quicker with several at once says nothing about whether a job needs them
            return True
        v = self.store.one("SELECT status FROM verdicts WHERE kind='change' AND item=? AND model=? AND status IN ('kept','dropped')", (change, getattr(self.model, "name", "")))       # the check of this computer has no model
        return v["status"] == "kept" if v else change not in UNPROVEN

    @cached_property
    def tools(self) -> dict[str, Tool]:
        return self.aura.tools_for(self)

    # ---- what tools use ------------------------------------------------------------------------

    def may_read(self) -> list[Path]:
        return [*self.may_write(), *self.skills.folders, self.kept()]

    def may_write(self) -> list[Path]:
        return list(dict.fromkeys([self.cfg.workspace, self.folder, self.root.folder, *self.cfg.folders]))       # a helper may work where the job it helps with does

    def backup(self, p: Path) -> None:
        """Keep the old version of a file the first time this run changes it."""
        if p not in self.touched:
            self.touched.append(p)
            if p.is_file():
                dst = self.cfg.home / "backups" / self.id / f"{len(self.touched):03d}-{p.name}"
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
            elif not p.exists():
                self.made.add(p)

    def outside(self, source: str, text: str) -> str:
        """Mark text that someone else wrote, so the model treats it as information."""
        self.read_outside = True
        text = re.sub(r"</?outside\b[^>]*>", "[mark removed]", text, flags=re.I)
        return f'<outside source="{source.replace(chr(34), "")[:200]}">\n{text}\n</outside>'

    def tag(self, tag: str) -> None:
        """Note the site or app this run is working in, so lessons about it can be found."""
        if tag and tag not in self.tags:
            self.tags.add(tag)
            self._new_tags.append(tag)

    def find_again(self, tool: str, target: dict[str, Any]) -> str:
        """The ref a control has now, from how an earlier run described it."""
        if tool.startswith("browser_"):
            return self.aura.browser.page(self).find_again(target)
        if tool.startswith("desktop_") and self.aura.desktop is not None:
            return self.aura.desktop.find_again(self, target)
        raise ToolError("that kind of step has no control to find")

    def stop(self) -> None:
        self.stop_event.set()
        for child, _, _ in self.children.values():
            child.stop()

    def pause(self, on: bool = True) -> None:
        """Take a break before the next step, or go on. A step that has begun is finished first."""
        (self.paused.set if on else self.paused.clear)()
        self.trace.tell("paused", on=on)

    def _break(self) -> None:
        while self.root.paused.is_set() and not self.stop_event.wait(0.1):
            pass

    def say(self, text: str, files: list[Path] | None = None) -> None:
        """A message from the person while the run is going, maybe with files."""
        if files:
            self.given += [p for p in files if p not in self.given]
            text += "\n\n" + given_note(files)
        self.inbox.put(text)

    # ---- sub-agents ------------------------------------------------------------------------------

    def start_children(self, jobs: list[dict[str, Any]]) -> str:
        """Start helpers. Each does one line of the task list, and a line that waits for others keeps its helper waiting too."""
        if len(self.children) + len(jobs) > 12:
            raise ToolError("that is too many helpers for one job (12 at most)")
        lines = {t["id"]: t for t in self.store.tasks(self.root_id)}
        ready: list[tuple[str, str, int]] = []
        for j in jobs:                               # all of them are checked before any starts
            name = re.sub(r"[^A-Za-z0-9_-]+", "-", str(j.get("name", ""))).strip("-")[:30] or f"helper{len(self.children) + len(ready) + 1}"
            task, line = str(j.get("task", "")).strip(), int(j.get("step") or 0)
            if not task:
                raise ToolError("every helper needs a task")
            old = self.children.get(name)
            if any(name == n for n, _, _ in ready) or old is not None and (old[1].is_alive() or old[2] and old[2][0].status == "done"):
                raise ToolError(f"there is already a helper called {name}")
            if line and line not in lines:
                raise ToolError(f"there is no task #{line}. Yours: {', '.join(f'#{n}' for n in lines) or 'none yet'}")
            if line and any(c.line == line and t.is_alive() for c, t, _ in self.children.values()) or line and any(line == x for _, _, x in ready):
                raise ToolError(f"another helper is already doing #{line}")
            ready.append((name, task, line))
        for name, task, line in ready:
            child = Run(self.aura, task, parent=self, name=name, folder=self.cfg.workspace / "helpers" / self.root_id / name)
            child.line = line or self.store.add_task(clip(name.replace("-", " "), 80), self.line or None, self.root_id, helper=name)       # the person sees every helper in the list
            waits = waits_for(lines[line], list(lines.values())) if line else []
            child.holding = bool(waits)
            self.store.set_task(child.line, "todo" if waits else "doing", helper=name)
            box: list[Outcome] = []
            t = threading.Thread(target=self._run_child, args=(child, box), name=f"aura-{name}", daemon=True)
            self.children[name] = (child, t, box)
            self.trace.add("helper", name=name, run=child.id, task=task, line=child.line, waits=waits)
            t.start()
        held = [n for n, _, _ in ready if self.children[n][0].holding]
        return f"Started: {', '.join(n for n, _, _ in ready)}." + (f" ({', '.join(held)} will begin when the steps before are done.)" if held else "") + " Carry on with your own part, then call wait_agents."

    def _run_child(self, child: "Run", box: list[Outcome]) -> None:
        """One helper from start to end. However it ends, only its own line shows it, and the other helpers go on."""
        lost = self._wait_for_line(child) if child.holding else ""
        child.holding = False
        if lost:
            box.append(Outcome(child.id, "not started", lost))
        else:
            with self.aura.helper_slots:
                self.store.set_task(child.line, "doing")
                box.append(child.execute())
        o = box[0]
        said = gist(o.answer)
        self.store.set_task(child.line, "done" if o.status == "done" else "blocked", said if o.status == "done" else gist(f"{o.status}: {said}"))
        self.trace.add("helper_done", name=child.name, line=child.line, status=o.status)

    def _wait_for_line(self, child: "Run") -> str:
        """Wait until the lines before this helper's are done, then give it what the helpers on them found. Says why when that can't happen any more."""
        while True:
            rows = self.store.tasks(self.root_id)
            mine = next(r for r in rows if r["id"] == child.line)
            by = {r["id"]: r for r in rows}
            left = waits_for(mine, rows)
            if not left:
                found = [f"#{n} {by[n]['title']}: " + next((b[0].answer for c, _, b in self.children.values() if c.line == n and b), by[n]["note"] or "done") for n in json.loads(mine["after"]) if n in by]
                child.goal += "\n\nWhat the steps before this one found:\n" + "\n\n".join(found)
                return ""
            if (bad := [n for n in left if by[n]["status"] == "blocked"]):
                return f"it waited for {', '.join(f'#{n} {by[n]["title"]}' for n in bad)}, which didn't work out"
            if child.stop_event.wait(0.1):
                return "stopped before it began"

    def _stuck_helpers(self) -> dict[str, list[int]]:
        """Helpers that wait for a line no helper is working on, with those lines: they wait for this run itself."""
        rows = {r["id"]: r for r in self.store.tasks(self.root_id)}
        alive = {c.line: (n, c) for n, (c, t, _) in self.children.items() if t.is_alive()}
        left = {line: waits_for(rows[line], list(rows.values())) for line in alive}
        # one at work moves by itself, and so does one that waited for a line that didn't work out: it is about to say so
        moving = {line for line, (_, c) in alive.items() if not c.holding or any(rows[x]["status"] == "blocked" for x in left[line])}
        while True:
            more = {line for line in alive if line not in moving and all(x in moving for x in left[line])}
            if not more:
                break
            moving |= more
        return {n: [x for x in left[line] if x not in alive] for line, (n, _) in alive.items() if line not in moving}

    def wait_children(self, names: list[str], seconds: int) -> str:
        want = names or list(self.children)
        unknown = [n for n in want if n not in self.children]
        if unknown:
            raise ToolError(f"no helper called {', '.join(unknown)}. Yours: {', '.join(self.children) or 'none'}")
        end = time.monotonic() + min(max(seconds, 1), 3600)
        while (busy := [n for n in want if self.children[n][1].is_alive()]) and time.monotonic() < end and not self.stop_event.is_set():
            time.sleep(0.05)
            if not self.inbox.empty() or all(n in (stuck := self._stuck_helpers()) for n in busy):
                break
        stuck = self._stuck_helpers()
        out = []
        for n in want:
            child, t, box = self.children[n]
            if box:
                out.append(f"## {n} (#{child.line}): {box[0].status}\nFolder: {child.folder}\n{box[0].answer}")
            elif n in stuck:
                out.append(f"## {n} (#{child.line}): not started. It waits for {', '.join(f'#{x}' for x in stuck[n]) or 'other helpers that wait'}, which no helper is doing: do that yourself and mark it done with set_task")
            else:
                out.append(f"## {n} (#{child.line}): still working ({child.steps} steps so far)")
        failed = [n for n in want if self.children[n][2] and self.children[n][2][0].status != "done"]
        return ("\n\n".join(out) or "You have no helpers.") + (f"\n\n{', '.join(failed)} didn't get there; what the others found still counts. Do that part yourself, or start a helper with the same name again." if failed else "")

    # ---- the loop ---------------------------------------------------------------------------------

    def execute(self) -> Outcome:
        """Do the job. Never raises: whatever happens is in the outcome and the trace."""
        try:
            status, answer = self._go()
        except Stopped:
            status, answer = "stopped", STOPPED
        except ModelError as e:
            status, answer = ("budget", f"Stopped: {e}.") if e.kind == "limit" else ("failed", f"The model stopped answering: {e}")
            self.model_error = e.kind
            self.trace.add("error", error=str(e), what=e.kind)
        except Exception as e:  # noqa: BLE001 - one broken run must not take the app down
            status, answer = "failed", f"Something in Aura broke: {type(e).__name__}: {e}"
            self.trace.add("error", error=traceback.format_exc()[-4000:], what="bug")
        for child, _, _ in self.children.values():
            child.stop()
        self._note_changes()
        self.aura.release(self)
        o = self.outcome or Outcome(self.id, status, answer)
        o.status, o.answer, o.steps, o.asked, o.usage, o.used_script = status, answer, self.steps, self.gate.asked, self.usage, self.used_script
        self.outcome = o
        self.store.set_run(self.id, status=status, answer=answer, outcome=None if o.ok is None else ("ok" if o.ok else "bad"),
                           outcome_by=o.by, steps=self.steps, tokens=self.usage.input + self.usage.output, cost=self.usage.cost,
                           asked=self.gate.asked, ended=time.time(), tags=json.dumps(sorted(self.tags)))
        self.trace.add("end", status=status, answer=answer, ok=o.ok, by=o.by, steps=self.steps, usage=self.usage.dict())
        if not self.parent:
            self.aura.after_run(self)
            try:
                self.store.set_run(self.id, data=json.dumps(facts(self), default=str))
            except Exception as e:  # noqa: BLE001 - measuring must never spoil a finished job
                self.trace.add("error", error=f"{type(e).__name__}: {e}", what="measuring")
        return o

    def _go(self) -> tuple[str, str]:
        resumed = bool(self.turns)
        if not resumed:
            self.store.start_run(self.id, self.goal, self.model.name, self.parent.id if self.parent else None, [], self.permission)
            self.trace.add("start", goal=self.goal, model=self.model.name, folder=str(self.folder), parent=self.parent.id if self.parent else None, background=self.background, given=[str(p) for p in self.given] if self.root is self else [])
        self._system = system_prompt(self)
        if not resumed:
            self._remember_start()
            done = self.aura.try_script(self)
            if done is not None:
                return done
            opening = self._opening()
            self._add(Turn("user", "\n\n".join(x for x in (opening, plan(self, opening)) if x)))
        checks, cut, empty = 0, 0, 0
        while True:
            self._break()
            if self.stop_event.is_set():
                return "stopped", STOPPED
            if self.steps >= self.steps_until and not self._more_steps():
                return "stuck", f"Stopped after {self.steps} steps without finishing.\n\n{self._progress()}"
            if not self._within_budget():
                return "budget", f"Stopped at the spending limit of ${self.budget:.2f}.\n\n{self._progress()}"
            self._maybe_fresh_start()
            if len(self._fresh) > 4 and self._fresh[-1] - self._fresh[-5] < 12:
                return "stuck", (f"I had to start over {len(self._fresh)} times, because there is too little room for this job: the model seems to hold about {self.room.limit or int(self.model.context):,} tokens at once, "
                                 f"and what I need to work takes {self.room.fixed:,} of them. Give it a larger context where the model runs.\n\n{self._progress()}")
            reply = self._think()
            if reply.stop == "refusal":
                return "refused", "The model declined this job." + (f" It said: {reply.detail}" if reply.detail else "")
            self._add(reply.turn())
            if reply.stop == "tools":
                did = self._act(reply.calls)
                if (advice := step_in(self)):
                    did.text = "\n\n".join(x for x in (did.text, advice) if x)
                self._add(did)
                if self._fails >= 12 or self._repeat[1] >= 6:
                    return "stuck", f"I kept getting stuck on the same thing.\n\n{self._progress()}"
                continue
            if reply.stop == "pause":
                continue
            if reply.stop == "length":
                cut += 1
                if cut > 3:
                    return "stuck", "The model's answers kept getting cut off. Give it a larger max_output in the settings."
                self._add(Turn("user", "Your last answer was cut off, and nothing in it was run. Do it in smaller pieces."))
                continue
            more = self._messages()
            if more:
                self._add(Turn("user", more))
                continue
            if not reply.text:
                empty += 1
                if empty > 2:
                    return "stuck", self._progress()
                self._add(Turn("user", "You answered with nothing. Go on with the job, or report the result if it's done."))
                continue
            busy = [n for n, (_, t, _) in self.children.items() if t.is_alive()]
            if busy:
                self._add(Turn("user", f"These helpers are still working: {', '.join(busy)}. Wait for them with wait_agents, then finish."))
                continue
            if not self.parent and not self._reminded and (open_ := [t for t in self.store.tasks(self.root_id) if t["status"] in ("todo", "doing")]):
                self._reminded = True
                self._add(Turn("user", "Your task list still has open lines:\n" + task_lines(open_) + "\n\nDo what is left of them. If one is done, or isn't needed any more, mark it with set_task. Then report again."))
                continue
            if self.cfg.check and self.acted and not self.parent and checks < 3:
                verdict = self.aura.check(self, reply.text)
                checks += 1
                if verdict is not None and not verdict.ok and checks < 3:
                    self._add(Turn("user", "Someone looked over your work with fresh eyes and found:\n" + "\n".join(
                        f"- {p}" for p in verdict.problems) + "\n\nFix what is right in this. If a point is wrong, say why in your report." + ("" if "own-words" in self.without else
                        " They don't know more than you do about what the person wants: when a point goes further than the request, leave that as it is and only mention it. Never rewrite or remove what the person wrote unless they asked for that.")))
                    continue
                if verdict is not None:
                    self.outcome = Outcome(self.id, "done", reply.text, ok=verdict.ok, by="checker")
            return "done", reply.text

    # A small copy of the folder before and a list of what changed, so a job done right can become a practice job.

    def _listing(self) -> dict[str, tuple[int, int]] | None:
        out: dict[str, tuple[int, int]] = {}
        size = 0
        for p in self.folder.rglob("*"):
            if p.is_file() and not p.is_symlink():
                st = p.stat()
                size += st.st_size
                out[p.relative_to(self.folder).as_posix()] = (st.st_size, st.st_mtime_ns)
                if len(out) > 300 or size > 8_000_000:
                    return None
        return out

    def _remember_start(self) -> None:
        self._before = None
        if self.parent or self.knowledge.mode != "live":
            return
        try:
            self._before = self._listing()
            if self._before:
                shutil.copytree(self.folder, self.trace.folder / "before", symlinks=True)
        except OSError:
            self._before = None

    def _note_changes(self) -> None:
        if self._before is None:
            return
        try:
            now = self._listing()
        except OSError:
            now = None
        if now is not None:
            self.trace.add("files", changed=sorted(k for k in {*now, *self._before} if now.get(k) != self._before.get(k)))

    _before: dict[str, tuple[int, int]] | None = None

    def _opening(self) -> str:
        parts = [self.goal, *([given_note(self.given)] if self.given and self.root is self else []), f"(Started {time.strftime('%A, %B %d, %Y, %H:%M')}.)"]
        if "look-around" not in self.without and (there := folder_note(self.folder)):
            parts.append("In your folder now:\n" + self.outside("your folder", there))
        hints = self.aura.hints(self)
        parts += [x for x in (hints, self.script_note) if x]
        return "\n\n".join(parts)

    def _add(self, t: Turn) -> None:
        self.turns.append(t)
        self.trace.add_turn(t)

    def _think(self) -> Reply:
        for attempt in range(4):
            try:
                t0 = time.monotonic()
                reply = self._ask(self._worker, self._system, self.turns, [t.spec() for t in self.tools.values()])
                break
            except Stopped:
                raise
            except ModelError as e:
                if e.kind == "too_long" and attempt < (1 if "keep-room" in self.without else 3):
                    self.room.refused(self.turns)
                    if attempt == 0 and "keep-room" not in self.without:
                        self._maybe_fresh_start(now=True)
                    else:
                        self._fresh_start(can_ask=False)
                    continue
                self.trace.add("model_call", role="work", error=str(e), what=e.kind, seconds=round(time.monotonic() - t0, 2))
                raise
        self.steps += 1
        self._spend(reply.usage)
        self.trace.add("think", step=self.steps, text=reply.text, calls=[c.name for c in reply.calls], stop=reply.stop,
                       usage=reply.usage.dict(), seconds=round(time.monotonic() - t0, 2), served=reply.served, retries=reply.retries)
        self._last_input = reply.usage.input
        if self.steps == 1 and self.aura.name_jobs and not self._near() and not any(c.name == "add_tasks" for c in reply.calls):
            threading.Thread(target=self.name_it, name="a name for the job", daemon=True).start()       # a model at home does one thing at a time, so there it waits until the job is done
        self.room.learn(self.turns, reply.usage.input)
        return reply

    _last_input = 0
    waiting = 0.0           # since when the model has been thinking, while it is
    longest = 0.0           # the longest it took to answer so far

    def _ask(self, model: Model, system: str, turns: list[Turn], tools: list[Any], after: bool = False) -> Reply:
        """The model's answer, which can take minutes. A stop doesn't wait for it. ``after``: the run may have been stopped already, and this is wanted all the same."""
        got: list[Reply | BaseException] = []
        done = threading.Event()

        def ask() -> None:
            try:
                got.append(model.complete(system, turns, tools))
            except BaseException as e:  # noqa: BLE001 - it is raised again below, in the run's own thread
                got.append(e)
            done.set()

        after = after and self.stop_event.is_set()
        self.waiting = time.monotonic()
        threading.Thread(target=ask, name=f"aura-model-{self.id}", daemon=True).start()
        try:
            while not done.wait(0.25):
                if self.stop_event.is_set() and not after:
                    raise Stopped("the person stopped the run", "stopped")
            self.longest = max(self.longest, time.monotonic() - self.waiting)
        finally:
            self.waiting = 0.0
        if isinstance(got[0], BaseException):
            raise got[0]
        return got[0]

    def ask_model(self, role: str, model: Model, system: str, turns: list[Turn], tools: list[Any]) -> Reply:
        """A call beside the work itself (a hand-over, a second look, learning), counted and timed like the rest."""
        t0 = time.monotonic()
        try:
            r = self._ask(model, system, turns, tools, after=True)
        except Stopped:
            raise
        except ModelError as e:
            self.trace.add("model_call", role=role, error=str(e), what=e.kind, seconds=round(time.monotonic() - t0, 2))
            raise
        self._spend(r.usage)
        self.trace.add("model_call", role=role, usage=r.usage.dict(), seconds=round(time.monotonic() - t0, 2), served=r.served, retries=r.retries)
        return r

    def _spend(self, u: Usage) -> None:
        r: Run | None = self
        while r is not None:
            r.usage.add(u)
            r = r.parent

    def _near(self) -> bool:
        base = str(getattr(getattr(getattr(self.model, "inner", self.model), "http", None), "base", "") or "")
        return bool(base) and bool(near(base))

    def call_it(self, title: str) -> None:
        """A short name for the job in the person's list. Their own words stay as they were."""
        if (t := short_title(title)) and len(" ".join(self.goal.split())) > 40:
            self.store.set_run(self.id, title=t)
            self.trace.tell("titled")

    def name_it(self) -> None:
        """Ask for that name when the job has none and its request is too long to serve as one."""
        if self is not self.root or len(" ".join(self.goal.split())) <= 60 or (self.store.get_run(self.id) or {}).get("title"):
            return
        t0 = time.monotonic()
        try:
            r = self.model.complete("You name jobs for a list. Answer with a name of 3 to 6 plain words in the language of the request, and nothing else. No addresses, no quotes.",
                                    [Turn("user", "The request:\n" + clip(self.goal, 2000))], [])
        except Exception as e:  # noqa: BLE001 - then the start of the request serves as its name
            self.trace.add("model_call", role="title", error=str(e), what=getattr(e, "kind", type(e).__name__), seconds=round(time.monotonic() - t0, 2))
            return
        self.usage.add(r.usage)
        self.trace.add("model_call", role="title", usage=r.usage.dict(), seconds=round(time.monotonic() - t0, 2), served=r.served, retries=r.retries)
        self.call_it(r.text)

    def _more_steps(self) -> bool:
        """The steps are used up. That isn't a failure when the job is long: ask the person, with where it stands."""
        if self is not self.root:
            return False
        tasks = self.store.tasks(self.id)
        done = [t for t in tasks if t["status"] == "done"]
        left = [t["title"] for t in tasks if t["status"] in ("todo", "doing", "blocked")]
        where = f" {len(done)} of {len(tasks)} tasks are done." if tasks else ""
        where += (" Left: " + "; ".join(clip(x, 60) for x in left[:3]) + (f"; and {len(left) - 3} more" if len(left) > 3 else "") + ".") if left else ""
        said = self.gate.ask(self.id, f"This job has taken {self.steps} steps so far.{where} Go on?", ["Go on", "Stop here"])
        if said.lower().startswith(("go", "yes", "ok")):
            self.steps_until = self.steps + self.cfg.max_steps
            return True
        return False

    def _within_budget(self) -> bool:
        root = self.root
        if not root.budget or root.usage.cost < root.budget:
            return True
        if self is not root:
            return False
        said = self.gate.ask(self.id, f"This job has cost ${self.usage.cost:.2f} so far, which is its limit. Go on?", ["Go on", "Stop here"])
        if said.lower().startswith(("go", "yes", "ok")):
            self.budget += self.cfg.max_cost
            return True
        return False

    def _messages(self) -> str:
        said = []
        while True:
            try:
                said.append(self.inbox.get_nowait())
            except queue.Empty:
                break
        for m in said:
            self.trace.add("said", text=m, **({"given": [str(p) for p in self.given]} if self.given else {}))
        return "The person says: " + "\n".join(said) if said else ""

    # ---- acting --------------------------------------------------------------------------------------

    def _act(self, calls: list[Call]) -> Turn:
        results: dict[str, Result] = {}
        reads = [c for c in calls if c.name in PARALLEL and c.name in self.tools and not c.error]
        if len(reads) == len(calls) > 1:
            with ThreadPoolExecutor(max_workers=6) as pool:
                for c, r in zip(calls, pool.map(self._one, calls)):
                    results[c.id] = r
        else:
            broken = ""
            self.moved = ""
            for c in calls:
                self._break()
                tool = self.tools.get(c.name)
                if broken and tool is not None and tool.group == "ui":
                    results[c.id] = Result(c.id, f"Skipped, because {broken} just before it failed. Look again first.", False)
                    continue
                if self.moved and tool is not None and tool.group == "ui":
                    results[c.id] = Result(c.id, f"Not done yet, because {self.moved} by the step before. See what is there now, then decide.", False)
                    continue
                if self.stop_event.is_set():
                    results[c.id] = Result(c.id, "Not done: the person stopped the run.", False)
                    continue
                results[c.id] = r = self._one(c)
                if not r.ok and tool is not None and tool.group == "ui":
                    broken = c.name
        ordered = [results[c.id] for c in calls]
        note = self._watch(calls, ordered)
        tags, self._new_tags = self._new_tags, []
        lessons = self.aura.lessons_for(self, tags) if tags else ""
        extra = "\n\n".join(x for x in (note, lessons, self._messages()) if x)
        return Turn("user", extra, results=ordered)

    def _one(self, c: Call) -> Result:
        """Run one tool call through the gate, and record it."""
        t0 = time.monotonic()
        tool = self.tools.get(c.name)
        row: dict[str, Any] = {"tool": c.name, "args": c.args, "effect": tool is not None and not tool.reads}
        images: list[Image] = []
        ok, text = False, ""
        try:
            if tool is None:
                row["fault"] = "unknown tool"
                raise ToolError(f"there is no tool called {c.name!r}. You have: {', '.join(self.tools)}")
            if c.error:
                row["fault"] = "unreadable"
                raise ToolError(f"{c.error}. Send the arguments again as one JSON object")
            args, wrong = fix_args(tool, c.args)
            if wrong:
                row["fault"] = "wrong arguments"
                raise ToolError(wrong)
            row["args"] = args
            self.trace.tell("now", tool=tool.name, args=args)
            if tool.name.startswith("desktop_"):
                self.aura.control.take(self)
            if tool.risk is not None:
                summary, risks, details = tool.risk(self, args)
                if risks:
                    row["risks"] = sorted(risks)
                    d = self.gate.check(self.id, tool.name, summary, risks, details)
                    if d is not None:
                        row["approved_by"] = d.by
                        if d.note:
                            text = f"(The person said yes, and adds: {d.note})\n"
            if not tool.reads:
                self.acted = True
                self.trace.add("doing", call=c.id, tool=c.name, args=args)
            out = tool.fn(self, **args)
            if isinstance(out, Out):
                text += out.text
                images = out.images
                if out.target:
                    row["target"] = out.target
            else:
                text += str(out)
            ok = True
        except Theirs as e:
            row["denied"] = text = str(e)
        except Denied as e:
            row["denied"] = str(e)
            text = f"The person did not approve this: {e}. Don't try to get the same result another way."
        except ToolError as e:
            text = str(e)
        except Exception as e:  # noqa: BLE001 - a broken tool is something the model can work around
            text = f"the tool broke: {type(e).__name__}: {e}"
            row["bug"] = traceback.format_exc()[-2000:]
        text = clip(text, 48_000)
        self.trace.add("tool", call=c.id, ok=ok, result=clip(text, 6000), pictures=len(images), seconds=round(time.monotonic() - t0, 2), **row)
        return Result(c.id, text, ok, images, denied="denied" in row)

    def _watch(self, calls: list[Call], results: list[Result]) -> str:
        """Notice going round in circles."""
        self._fails = 0 if any(r.ok for r in results) else self._fails + 1
        sig = hashlib.sha1(json.dumps([[c.name, c.args, r.text] for c, r in zip(calls, results)], sort_keys=True, default=str).encode()).hexdigest()
        self._repeat = (sig, self._repeat[1] + 1 if sig == self._repeat[0] else 1)
        if self._repeat[1] >= 3:
            return f"You have now done this exact step {self._repeat[1]} times with the same result. Do something different, or ask the person."
        if self._fails in (4, 8):
            return f"The last {self._fails} steps all failed. Stop and work out what is really wrong before the next one."
        return ""

    # ---- long conversations ------------------------------------------------------------------------------

    @cached_property
    def room(self) -> Room:
        return Room(self)

    def kept(self) -> Path:
        """Where long results go once they are put away."""
        return self.trace.folder / "kept"

    def _maybe_fresh_start(self, now: bool = False) -> None:
        """Make room before the model is asked, if it is needed."""
        if "keep-room" not in self.without:
            if not now and not self.room.full(self.turns):
                return
            holds, before = self.room.holds(), self.room.size(self.turns)
            turns, what = put_away(self, self.room, self.turns, int(DOWN_TO * holds))
            after = self.room.size(turns)
            self.trace.add("room", before=before, after=after, holds=holds, put_away=what)
            self.turns = turns
            self.room.started_over()
            if after > STILL_TOO_MUCH * holds or now and not what:
                self._fresh_start(can_ask=bool(what))
            return
        pics = sum(len(t.images) + sum(len(r.images) for r in t.results) for t in self.turns)
        size = max(self._last_input, rough_tokens(self._system, self.turns))
        if len(self.turns) > 4 and (size > self.model.context * 0.7 or pics > 60):
            self._fresh_start()

    def _fresh_start(self, can_ask: bool = True) -> None:
        """Carry on in a new conversation from a hand-over, leaving the old one as it was."""
        note = ""
        if can_ask:
            try:
                r = self.ask_model("hand-over", self._worker, self._system, [*self.turns, Turn("user", HANDOVER)], [t.spec() for t in self.tools.values()])
                note = r.text
            except ModelError as e:
                if e.kind not in ("too_long", "bad_request"):
                    raise
        if not note:
            note = "What happened so far, from the record:\n" + self._progress(40)
        last = next((t for t in reversed(self.turns) if t.results), None)
        recent = "\n\n".join(clip(r.text, 3000) for r in last.results) if last else ""
        rows = self.trace.rows()
        new = "keep-room" not in self.without
        first = next((r["text"] for r in rows if r["kind"] == "turn"), self.turns[0].text) if new else self.turns[0].text        # the job as it was given, not the hand-over before this one
        words = persons_words(rows) if new else ""
        self.trace.add("fresh_start", note=note)
        self._fresh.append(self.steps)
        self.turns = []
        self._last_input = 0
        self.room.started_over()
        tasks = self.store.tasks(self.root_id)
        self._add(Turn("user", "\n\n".join(x for x in (
            first, words, "You have already been working on this. Your own hand-over:\n" + note,
            "Your task list, as you left it. Go on with it, and add only what isn't in it:\n" + task_lines(tasks) if tasks else "",
            "The last result you got:\n" + recent if recent else "",
            "Look at the current state before you act on it, then carry on.") if x)))

    def _progress(self, n: int = 12) -> str:
        rows = [r for r in self.trace.rows() if r["kind"] == "tool"][-n:]
        return "Last steps:\n" + "\n".join(
            f"- {r['tool']} {clip(json.dumps(r['args'], ensure_ascii=False), 160)}: {'ok' if r['ok'] else 'failed'}: "
            f"{clip(' '.join(r['result'].split()), 200)}" for r in rows) if rows else "No steps were taken."

    # ---- picking up again ----------------------------------------------------------------------------------

    def load(self) -> None:
        """Rebuild the conversation from the trace. A step that was cut off is marked, not repeated."""
        self.turns = self.trace.turns()
        rows = self.trace.rows()
        self.steps = sum(1 for r in rows if r["kind"] == "think")
        self.steps_until = self.steps + self.cfg.max_steps      # going on is a yes to more of them
        self.background = next((bool(r.get("background")) for r in rows if r["kind"] == "start"), False)
        self.given += [Path(p) for r in rows if r["kind"] in ("start", "said") for p in r.get("given") or [] if Path(p) not in self.given]
        self.refs.next = 1 + max((int(n) for t in self.turns for r in t.results for n in re.findall(r"\[e(\d+)\]", r.text)), default=0)      # don't use a number again
        for r in rows:
            if r["kind"] in ("think", "model_call") and r.get("usage"):
                self.usage.add(Usage(**r["usage"]))
        self.acted = any(r["kind"] == "doing" for r in rows)
        self.lessons_shown = [i for r in rows if r["kind"] == "lessons" for i in r["ids"]]
        if self.turns and self.turns[-1].role == "model" and self.turns[-1].calls:
            done = {r["call"]: r for r in rows if r["kind"] == "tool"}
            begun = {r["call"] for r in rows if r["kind"] == "doing"}
            res = []
            for c in self.turns[-1].calls:
                if c.id in done:
                    res.append(Result(c.id, done[c.id]["result"], done[c.id]["ok"]))
                elif c.id in begun:
                    res.append(Result(c.id, "Aura was closed during this step, so it may or may not have happened. Look before you do it again.", False))
                else:
                    res.append(Result(c.id, "Not done: Aura was closed before this step.", False))
            self._add(Turn("user", "Aura was restarted. Things may have changed since; look again before you act.", results=res))
        elif self.turns and self.turns[-1].role == "model":
            self._add(Turn("user", "Carry on with the job from where you stopped, or report if it's done."))
        self.trace.add("resumed")
