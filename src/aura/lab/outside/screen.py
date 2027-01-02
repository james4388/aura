"""OSWorld's tasks for the system and for office apps, done on a screen: in an Ubuntu desktop that runs in a container.

Aura works it as it works your own desktop, by reading windows, clicking and
typing, but the mouse, the keyboard and the apps are the container's. So this says
how well Aura works a screen, and next to the same office tasks done on the files
themselves, what that costs. Each task starts from a fresh desktop, got ready as
OSWorld says, and OSWorld's own code decides.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import random
import re
import shlex
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Iterator

from ... import gate
from ...container import Container, start
from ...desktop.hands import Desktop
from ...tools.base import Tool, ToolError
from ..jobs import Job, Task, World
from . import osworld
from .docker import LABEL, Docker, docker
from .remote import HERE, Remote

if TYPE_CHECKING:
    from ...config import Config
    from ...loop import Run

STEPS = 80
MEMORY = 4096
KINDS = {"os": ("the system", "os"), "calc": ("Excel", "libreoffice_calc"), "impress": ("PowerPoint", "libreoffice_impress"), "writer": ("Word", "libreoffice_writer")}
#: Left out: what is impossible on purpose, and what this desktop or the lab hasn't got.
LEFT = {"94d95f96": "it wants an app from a shop this desktop doesn't have", "4e6fcf72": "it goes by the date of the day OSWorld was made ready", "c59742c0": "it listens to a sound in a slide", "ef9d12bd": "it is scored by a part of OSWorld's desktop that isn't here"}
#: The keys that open a terminal, in a step that gets the desktop ready.
OPENS = r"hotkey\(['\"]ctrl['\"], ?['\"]alt['\"], ?['\"]t['\"]\)"
DESK = ("linux.py", "model.py", "roles.py", "system.py", "data")


class Screen(Container):
    """A desktop in a container, where only the desktop tools work."""

    @property
    def note(self) -> str:
        return ("Where you work\n- An Ubuntu desktop in a container, not the person's own computer. You have its screen, mouse and keyboard through the desktop tools, and nothing else: no commands and no files of your own. "
                "What you need a command for, do in its Terminal app. The person's folder there is /home/user, with Desktop, Documents, Downloads and Pictures in it. The password of this account is: password\n"
                "- Nobody is there to answer questions. Decide for yourself, and go on until the work is done and you have seen that it is.")

    @contextlib.contextmanager
    def film(self) -> Iterator[Callable[[], tuple[str, int, int]]]:
        """For whoever watches: a way to take pictures of the screen, beside the work."""
        eye = Remote(self.docker, self.name)
        try:
            yield lambda: (eye.picture(), 1920, 1080)
        finally:
            eye.close()

    def tools(self, run: "Run", had: dict[str, Tool]) -> dict[str, Tool]:
        return {n: t for n, t in had.items() if n.startswith("desktop_") or n in ("add_tasks", "set_task")}


def image() -> str:
    """The name of the desktop's image, which changes with what it is made from."""
    h = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(HERE.iterdir()) if p.is_file()))
    return f"aura-lab/desktop:{h.hexdigest()[:12]}"


def ready(d: Docker, say: Callable[[str], None]) -> Callable[[], None]:
    """Build the desktop if it isn't there. What comes back takes it away again."""
    name, new = image(), False
    if not d.has("image", name):
        say("Building the desktop, about 2.5 GB. This takes 5 to 10 minutes the first time...")
        d.build(name, HERE, 3600)
        new = True
    return lambda: d.drop(name) if new else None


class Computer:
    """One fresh desktop, for one task."""

    def __init__(self, d: Docker) -> None:
        self.docker, self.id = d, ""
        self.kept: dict[str, str] = {}              # what a step before the task said, which OSWorld keeps on its own side
        try:
            self.id = d("run", "-d", "--init", "--hostname", "ubuntu", "--label", f"{LABEL}={os.getpid()}", "--cpus", str(min(2, d.cpus)), "--memory", f"{MEMORY}m", "--shm-size", "512m", "--pids-limit", "4096", image(), timeout=300).splitlines()[-1][:12]
            self.box = Screen(d.exe, self.id, "/home/user")
            own = Path(__file__).parents[2] / "desktop"
            self.box.sh("mkdir -p /opt/aura/aura/desktop && touch /opt/aura/aura/__init__.py /opt/aura/aura/desktop/__init__.py")
            for n in DESK:
                d("cp", str(own / n), f"{self.id}:/opt/aura/aura/desktop/{n}")
            self.screen = Remote(d.exe, self.id)
            self.screen.wait(90)
        except (RuntimeError, ToolError) as e:
            self.close()
            raise RuntimeError(str(e)) from None

    def close(self) -> None:
        with contextlib.suppress(AttributeError):
            self.screen.close()
        if self.id:
            with contextlib.suppress(RuntimeError):
                self.docker("rm", "-f", "-v", self.id)
            self.id = ""

    def run(self, command: str | list[str], shell: bool = False, seconds: float = 120) -> tuple[int, str]:
        """Something OSWorld wants done on the desktop, as the person whose desktop it is."""
        words = ["bash", "-c", command if isinstance(command, str) else " ".join(command)] if shell or isinstance(command, str) else list(command)
        words = [w.replace("{CLIENT_PASSWORD}", "password").replace("{SCREEN_WIDTH_HALF}", "960").replace("{SCREEN_HEIGHT_HALF}", "540").replace("{SCREEN_WIDTH}", "1920").replace("{SCREEN_HEIGHT}", "1080") for w in words]
        code, out, err, cut = start([self.docker.exe, "exec", "-u", "user", "-w", "/home/user", self.id, "bash", "-c", '. /tmp/.session; exec timeout "$1" "${@:2}"', "aura", str(int(seconds)), *words], timeout=seconds + 20)
        return (124 if cut else code), (out or err if code else out).decode("utf-8", errors="replace")

    def put(self, f: Path, to: str) -> None:
        to = to if to.startswith("/") else f"/home/user/{to}"
        self.box.sh('mkdir -p "$(dirname "$1")" && cat > "$1" && chown user:user "$1" && chmod 644 "$1" && case "$1" in /home/user/*) chown user:user "$(dirname "$1")";; esac', to, feed=f.read_bytes())

    def prepare(self, cfg: "Config", steps: list[dict[str, Any]], after: bool = False, answer: dict[str, str] | None = None) -> None:
        """What OSWorld does before a task, or before it looks at how it went. ``answer``: files to put there once its own are."""
        for n, c in enumerate(steps):
            kind, p = c["type"], c.get("parameters") or {}
            if answer and not any(x["type"] == "download" for x in steps[n:]):
                for to, url in answer.items():
                    self.put(osworld.get(cfg, url), to)
                answer = None
            if kind == "download":
                for f in p["files"]:
                    self.put(osworld.get(cfg, f["url"]), f["path"])
            elif kind in ("execute", "command", "execute_with_verification"):
                code, said = self.run(p["command"], p.get("shell", False))
                if re.search(OPENS, str(p["command"])):
                    self.prompt(p["command"])
                if p.get("stdout"):
                    self.kept[p["stdout"]] = said
                if code and (p.get("check") or kind == "execute_with_verification") and not after:
                    raise RuntimeError(f"getting the desktop ready didn't work: {said.strip()[-300:]}")
            elif kind == "launch":
                self.run(f"nohup {p['command'] if isinstance(p['command'], str) else ' '.join(p['command'])} > /dev/null 2>&1 &", True)
                time.sleep(5)
            elif kind == "open":
                self.open(p["path"])
            elif kind == "sleep":
                time.sleep(min(float(p.get("seconds", 1)), 15))
            elif kind == "activate_window":
                self.run(["wmctrl", "-F" if p.get("strict") else "-a", p["window_name"], *(["-a", p["window_name"]] if p.get("strict") else [])])
                time.sleep(0.5)
            else:
                raise RuntimeError(f"OSWorld's step {kind} isn't known here")

    def open(self, path: str) -> None:
        """Open a file as a double click would, and wait until its window is there and still."""
        self.run(f"nohup gio open {shlex.quote(path)} > /dev/null 2>&1 &", True)
        name, end = Path(path).name, time.monotonic() + 90
        while time.monotonic() < end:
            if any(name in w.title for w in self.screen.windows()):
                time.sleep(2)
                return
            time.sleep(0.5)
        raise RuntimeError(f"{name} didn't open")

    def prompt(self, command: str | list[str]) -> None:
        """Wait for the terminal that a step opens with its keys. A desktop that has only just started can miss them, and what the next step types would go nowhere."""
        for again in (True, True, False):
            end = time.monotonic() + 8
            while time.monotonic() < end:
                if self.terminal().endswith("$"):
                    return
                time.sleep(0.3)
            if again:
                self.run(command)
        raise RuntimeError("the terminal this task starts with didn't open")

    # -- what the scoring looks at -----------------------------------------------------------------------

    def terminal(self) -> str:
        """What the terminal in front shows."""
        for w in self.screen.windows():
            if w.app == "gnome-terminal-server":
                texts = [n.value or "" for n in self.screen.tree(w.window_id).walk() if n.native_role == "terminal"]
                return max(texts, key=len, default="").rstrip()
        return ""

    def seen(self, r: dict[str, Any]) -> str:
        kind = r.get("type")
        if kind == "vm_command_line":
            return self.run(r["command"], r.get("shell", False))[1]
        if kind == "vm_terminal_output":
            return self.terminal()
        if kind == "vm_terminal_size":
            self.run("rm -f /tmp/.size; gnome-terminal --wait -- bash -c 'sleep 1; stty size > /tmp/.size'", True, 20)
            return self.run(["cat", "/tmp/.size"])[1]
        if kind == "cache_file":
            return self.kept.get(r["path"], "")
        raise RuntimeError(f"OSWorld looks at {kind}, which isn't known here")


def _tasks(cfg: "Config") -> list[tuple[str, dict[str, Any]]]:
    top = osworld.files(cfg) / "evaluation_examples"
    names = json.loads((top / "test_all.json").read_text(encoding="utf-8"))
    return [(f"{kind}-{i[:8]}", json.loads((top / "examples" / folder / f"{i}.json").read_text(encoding="utf-8"))) for kind, (_, folder) in KINDS.items() for i in names[folder]]


def left_out(name: str, d: dict[str, Any]) -> str:
    if "infeasible" in osworld._all(d["evaluator"]["func"]):
        return "it can't be done on purpose, and only the words of the answer would count"
    return LEFT.get(name.split("-")[1], "")


def jobs(cfg: "Config", say: Callable[[str], None] = lambda s: None) -> list[Job]:
    d, out = docker(), []
    if d.memory < 3500:
        raise RuntimeError(f"Docker here has {d.memory / 1024:.1f} GB of memory, and the desktop needs 4. In Rancher Desktop that is under Preferences, Virtual Machine.")
    d.tidy()
    for name, t in _tasks(cfg):
        if not left_out(name, t):
            out.append(Job(f"desktop-{name}", "outside", "files", _build(cfg, d, t), tags=(name.split("-")[0],), about=re.sub(r"\s+", " ", t["instruction"])[:120], most=STEPS))
    random.Random("desktop").shuffle(out)
    return out


def _build(cfg: "Config", d: Docker, t: dict[str, Any]) -> Callable[[World, str], Task]:
    def build(w: World, split: str) -> Task:
        c = w.own(Computer(d))
        c.prepare(cfg, t.get("config") or [])
        w.elsewhere, w.desktop = c.box, Desktop(c.screen)
        return Task(f"{t['instruction'].strip()}\n\nIt is about the desktop in front of you. If a document is open there, change it there and save it under the same name and in the same format, unless I asked for another one.",
                    lambda answer: score(cfg, c, t, w.folder), allow=frozenset(gate.ALWAYS_ASK | gate.FOLLOWS | {gate.BLIND}), once=True)
    return build


def score(cfg: "Config", c: Computer, t: dict[str, Any], folder: Path, before: bool = True) -> str:
    """OSWorld's own steps before it looks, and its own code on what is there then. "" when all of it is right."""
    e = json.loads(json.dumps(t["evaluator"]))
    try:
        c.prepare(cfg, (e.get("postconfig") or []) if before else [], after=True)
        for side in ("result", "expected"):
            for r in osworld._all(e.get(side) or []):
                if r and r.get("type") == "vm_file":
                    for p in osworld._all(r["path"]):
                        to = osworld._place(folder, p)
                        to.parent.mkdir(parents=True, exist_ok=True)
                        with contextlib.suppress(ToolError):
                            to.write_bytes(c.box.sh('cat "$1"', p))
                elif r and r.get("type") not in (*osworld.GOLD, "rule"):
                    r["_text"] = c.seen(r)
    except (ToolError, KeyError) as x:
        raise RuntimeError(f"it couldn't be scored: {x}") from None
    got, said = osworld.compare(cfg, {"evaluator": e}, folder)
    return "" if got >= osworld.RIGHT else f"OSWorld's code gives it {got:g} of 1" + (f": {said}" if said else "")


NO = "it couldn't be set up or scored: "


def sound(cfg: "Config", say: Callable[[str], None], only: Callable[[str], bool] = lambda n: True) -> dict[str, tuple[str, str]]:
    """Each task without a model: what OSWorld's code says with nothing done, which must be something, and with OSWorld's own answer there from the start, which must be nothing.

    LibreOffice moves some things by a hair each time it opens and saves a file, so an answer that it saved once more can stop being right. Then it is scored as it came.
    """
    d, out = docker(), {}
    d.tidy()
    for name, t in _tasks(cfg):
        if left_out(name, t) or not only(name):
            continue
        e, t0, got = t["evaluator"], time.monotonic(), []
        both = [(r, x) for r, x in zip(osworld._all(e.get("result") or []), osworld._all(e.get("expected") or [])) if x and x.get("type") in osworld.GOLD and r.get("type") == "vm_file"]
        both = both[:1] if e.get("conj") == "or" else both
        answer = {p: u for r, x in both for p, u in zip(osworld._all(r["path"]), osworld._all(x["path"])) if Path(p).suffix == Path(u).suffix}
        for a, before in ((None, True), (answer, True), (answer, False))[: 3 if answer else 1]:
            if not before and not got[1]:
                break
            try:
                c = Computer(d)
                try:
                    c.prepare(cfg, t.get("config") or [], answer=a)
                    with tempfile.TemporaryDirectory(prefix="aura-desktop-") as f:
                        got.append(score(cfg, c, t, Path(f), before))
                finally:
                    c.close()
            except (RuntimeError, ToolError) as x:
                got.append(f"{NO}{' '.join(str(x).split())[-300:]}")
        out[name] = (got[0], got[-1] if answer else "")
        bad = got[0].startswith(NO) or not got[0] or answer and got[-1]
        say(f"  {name:<20} " + ("works" + (", but not once LibreOffice saves their answer again" if answer and got[1] else "") if not bad else "DOES NOT WORK: " + ("right with nothing done" if not got[0] else " ".join((got[0] if got[0].startswith(NO) else got[-1]).split())[:300]))
            + ("" if answer else ", no answer of theirs to try") + f", {time.monotonic() - t0:.0f} s")
    return out
