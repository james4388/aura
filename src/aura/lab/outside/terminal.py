"""Terminal-Bench 2.1: 89 jobs for a terminal, each in a Linux container of its own.

Terminal-Bench (Merrill and others, 2026, Apache 2.0) gives a container, the words
of a job and a script that tries the result afterwards. Aura works in it with its
own tools for commands and files; nothing else of this computer is in there. The
tasks' own answer and tests are brought in only once the work is over.

On an Intel or AMD computer the container is the one its makers give. Those don't
run on an Arm one (a newer Mac), so there it is built from the same recipe.

Docker belongs to the person: only what was made here is ever touched, and it is
taken away again after each task.
"""

from __future__ import annotations

import contextlib
import os
import random
import re
import time
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from ...container import Container
from ...tools.base import ToolError
from ..jobs import Job, Task, World
from .docker import LABEL, Docker, docker
from .fetch import fetch

if TYPE_CHECKING:
    from ...config import Config

COMMIT = "12b7565679ce5006230b820666353673a133db93"
URL = f"https://codeload.github.com/harbor-framework/terminal-bench-2-1/zip/{COMMIT}"
SHA = "4151c97ed464d6e91435f7ec2eb994ebf38f958b1e694371df1bf06a58d5e3fa"
ALL = 89
STEPS = 150
#: Their containers that were also made for Arm.
ARM = {"hf-model-inference", "mteb-leaderboard", "mteb-retrieve", "pytorch-model-recovery"}
#: What its own answer doesn't pass on an Arm computer, or not in time, so a wrong result would say nothing about a model.
NOT_ON_ARM = {"qemu-alpine-ssh": "it needs a program made for Intel only", "qemu-startup": "it needs a program made for Intel only", "fix-git": "it can't be built any more",
              **dict.fromkeys(("break-filter-js-from-html", "build-cython-ext", "build-pov-ray", "make-doom-for-mips", "make-mips-interpreter", "mcmc-sampling-stan", "portfolio-optimization", "protein-assembly", "rstan-to-pystan"),
                              "its own answer doesn't pass on an Arm computer")}
#: The same anywhere: what its own answer doesn't pass any more.
BROKEN: dict[str, str] = {}
#: Percent of the 89 tasks and dollars for each, as Vals AI measured them in October 2026, one try each, all with the same plain program (Terminus 2).
PUBLIC = {"Claude Opus 5.5": (87.64, 0.50), "GPT-6 Astra": (87.27, 1.34), "GPT-5.6 Sol": (85.77, 1.02), "GPT-6 Sol": (83.15, 0.37), "Claude Sonnet 5.5": (83.15, 0.63), "Gemini 3.8 Flash": (81.27, 1.54), "GPT-5.6 Luna": (79.03, 0.05),
          "GPT-5.6 Terra": (77.53, 0.47), "GPT-5.5": (76.40, 0.74), "Claude Opus 4.8": (71.91, 2.41), "Qwen 3.8 27B": (58.43, 0.68), "Claude Sonnet 4.6": (57.30, 0.57), "GPT-5.4 Mini": (54.68, 0.29), "DeepSeek V4 Pro": (54.68, 0.20),
          "Kimi K2.6": (53.56, 0.14), "Claude Haiku 4.5": (43.82, 0.36), "Mistral Medium 3.5": (38.95, 1.19)}
#: How a test run ends that did take place.
BEGUN = re.compile(r"\d+ (?:passed|failed|errors?)\b.* in [\d.]+")


# -- the tasks -----------------------------------------------------------------------------------------------

def folder(cfg: "Config") -> Path:
    top = f"terminal-bench-2-1-{COMMIT}/"
    return fetch(URL, SHA, cfg.home.resolve() / "lab" / "terminal" / COMMIT[:12], (top + "LICENSE", top + "tasks/")) / top / "tasks"


class Place:
    """One task's container, from its making to its end."""

    def __init__(self, d: Docker, task: Path, setup: dict[str, Any], stop: threading.Event | None = None) -> None:
        env, self.docker, self.task, self.setup = setup["environment"], d, task, setup
        native = not d.arm or task.name in ARM
        self.image = env["docker_image"] if native else f"aura-lab/{task.name}:{COMMIT[:12]}"
        self.new = not d.has("image", self.image)
        self.id = ""
        try:
            if self.new and native:
                d("pull", "-q", self.image, timeout=1800, stop=stop)
            elif self.new:
                d.build(self.image, task / "environment", max(1800, float(env.get("build_timeout_sec") or 0)), stop)
            self.id = d("run", "-d", "--init", "--label", f"{LABEL}={os.getpid()}", "--cpus", str(min(int(env.get("cpus") or 1), d.cpus)), "--memory", f"{env.get('memory_mb') or 2048}m", "--pids-limit", "4096", "--entrypoint", "sh",
                        self.image, "-c", "mkdir -p /logs/verifier /logs/agent; exec sleep infinity", timeout=300).splitlines()[-1][:12]
            self.box = Container(d.exe, self.id, d("inspect", "--format", "{{.Config.WorkingDir}}", self.id) or "/")
            self.box.about = self.box.sh('. /etc/os-release; echo "$PRETTY_NAME, $(uname -m)"').decode().strip()
        except (RuntimeError, ToolError) as e:
            self.close()
            raise RuntimeError(str(e)) from None

    def close(self) -> None:
        for args in ((("rm", "-f", "-v", self.id),) if self.id else ()) + ((("image", "rm", self.image),) if self.new else ()):
            with contextlib.suppress(RuntimeError):
                self.docker(*args)
        self.id = ""

    def solve(self) -> None:
        """Its makers' own answer, for finding out whether the task works here at all."""
        self.box.put(self.task / "solution", "/solution")
        self.box.run("bash /solution/solve.sh", float(self.setup["agent"]["timeout_sec"]))

    def score(self) -> str:
        """Its makers' own tests, brought in now that the work is over. "" when they pass."""
        try:
            self.box.sh("mkdir -p /tests /logs/verifier; rm -f /logs/verifier/reward.txt")
            self.box.put(self.task / "tests", "/tests")
            for wait in (15, 0):                       # they fetch what they need first, and that can fail
                r = self.box.run("bash /tests/test.sh", float(self.setup["verifier"]["timeout_sec"]))
                if BEGUN.search(r.output) or r.timed_out or not wait:
                    break
                time.sleep(wait)
            reward = self.box.sh("cat /logs/verifier/reward.txt 2>/dev/null || true").decode().strip()
        except ToolError as e:
            raise RuntimeError(f"its tests couldn't be run: {e}") from None
        if not reward:
            raise RuntimeError("its tests " + ("took too long" if r.timed_out else "gave no result") + f": {r.output.strip()[-300:]}")
        if float(reward) >= 1:
            return ""
        if not BEGUN.search(r.output) and self.box.run("getent hosts astral.sh", 30).code:          # with internet it is the work that keeps them from starting
            raise RuntimeError(f"its tests never began: {r.output.strip()[-300:]}")
        bad = re.findall(r"^(?:FAILED|ERROR) \S*?::(\S+)", r.output, re.M)
        return "its tests didn't pass" + (f": {', '.join(dict.fromkeys(bad))}" if bad else f": {r.output.strip()[-300:]}")


def _tasks(cfg: "Config") -> list[tuple[Path, dict[str, Any]]]:
    out = [(f.parent, tomllib.loads(f.read_text(encoding="utf-8"))) for f in sorted(folder(cfg).glob("*/task.toml")) if (f.parent / "instruction.md").exists()]
    if len(out) != ALL:
        raise RuntimeError(f"there are {len(out)} tasks where there should be {ALL}")
    return out


def left_out(name: str, setup: dict[str, Any], d: Docker) -> str:
    """Why a task can't be done on this computer, or ""."""
    if (need := int(setup["environment"].get("memory_mb") or 0)) > d.memory:
        return f"it needs {need / 1024:.0f} GB of memory and Docker here has {d.memory / 1024:.1f}"
    return BROKEN.get(name) or (NOT_ON_ARM.get(name) or "" if d.arm else "")


def jobs(cfg: "Config", say: Callable[[str], None] = lambda s: None) -> list[Job]:
    d, out, why = docker(), [], {}
    d.tidy()                                           # what a run that was cut off may have left
    for task, setup in _tasks(cfg):
        if (no := left_out(task.name, setup, d)):
            why[task.name] = no
            continue
        about = setup["metadata"].get("category") or ""
        out.append(Job(f"terminal-{task.name}", "outside", "files", _build(d, task, setup), tags=(about,), about=about, most=STEPS))
    if why:
        by: dict[str, list[str]] = {}
        for n, w in why.items():
            by.setdefault(w, []).append(n)
        say(f"{len(why)} of the {ALL} tasks are left out here:\n" + "\n".join(f"  {', '.join(ns)}: {w}" for w, ns in by.items()))
    random.Random("terminal").shuffle(out)
    return out


def _build(d: Docker, task: Path, setup: dict[str, Any]) -> Callable[[World, str], Task]:
    def build(w: World, split: str) -> Task:
        place = w.own(Place(d, task, setup))
        w.elsewhere = place.box
        return Task((task / "instruction.md").read_text(encoding="utf-8").strip(), lambda answer: place.score(), seconds=float(setup["agent"]["timeout_sec"]), once=True)
    return build


def sound(cfg: "Config", say: Callable[[str], None], only: Callable[[str], bool] = lambda n: True) -> dict[str, tuple[str, str]]:
    """Each task without a model: with nothing done its tests must fail, and with its makers' own answer pass. What came of each, "" for a pass."""
    d, out = docker(), {}
    d.tidy()
    for task, setup in _tasks(cfg):
        if not only(task.name):
            continue
        t0, got = time.monotonic(), []
        for answer in (False, True):
            try:
                p = Place(d, task, setup)
                try:
                    if answer:
                        p.solve()
                    got.append(p.score())
                finally:
                    p.close()
            except (RuntimeError, ToolError) as e:
                got.append(f"{NO}{' '.join(str(e).split())[-300:]}")
        out[task.name] = (got[0], got[1])
        say(f"  {task.name:<34} {'works' if got[0] and not got[0].startswith(NO) and not got[1] else 'DOES NOT WORK: ' + ('passes with nothing done' if not got[0] else got[1] or got[0])}, {time.monotonic() - t0:.0f} s")
    return out


NO = "it couldn't be set up or scored: "
