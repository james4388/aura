"""``aura check``: does Aura work on this computer? No AI model is used and nothing is sent anywhere.

It reads the screen's controls, does small jobs in a practice window and in
Aura's own Chrome window, and writes one report. The report holds versions,
times and results. It leaves out window titles, file names, paths, and the
names of the person and the computer.
"""

from __future__ import annotations

import functools
import getpass
import importlib.metadata as meta
import json
import os
import platform
import re
import shutil
import socket
import sys
import tempfile
import time
import traceback
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .config import Config


@functools.cache
def _ties() -> tuple[str, ...]:
    """The person's full name, and the company's network this computer belongs to: every listing of files names it as their group."""
    out = {os.environ.get("USERDOMAIN", ""), os.environ.get("USERDNSDOMAIN", "")}
    if os.name == "posix":
        import grp
        import pwd
        for look, n in [(pwd.getpwuid, os.getuid()), *((grp.getgrgid, g) for g in {os.getgid(), *os.getgroups()})]:
            try:
                name = look(n)[0]
            except (KeyError, OSError):
                continue
            if "\\" in name:
                out.add(name.split("\\")[0])
        try:
            out.add(pwd.getpwuid(os.getuid()).pw_gecos.split(",")[0])
        except (KeyError, OSError):
            pass
    return tuple(x for x in out if len(x) > 3 and x.lower() not in ("workgroup", "root", "user", "admin", "runner", "ubuntu", "system", "administrator"))


def scrub(text: str) -> str:
    """Take out what says who and where: home folders, user and computer names, addresses."""
    names = {getpass.getuser(), socket.gethostname(), socket.gethostname().split(".")[0], os.environ.get("COMPUTERNAME", ""), os.environ.get("USERNAME", ""), Path.home().name, *_ties()}
    for p in sorted({str(Path.home()), str(Path.home()).replace("\\", "\\\\"), tempfile.gettempdir(), str(Path.cwd()), sys.prefix}, key=len, reverse=True):
        if len(p) > 3:
            text = text.replace(p, "<folder>")
    text = re.sub(r"(?i)([a-z]:\\+users\\+|/users/|/home/)[^\\/\"'\n]+", r"\1<name>", text)
    for n in sorted(names, key=len, reverse=True):
        if len(n) > 2 and n.lower() not in ("root", "user", "admin", "runner", "python"):
            text = re.sub(rf"(?i)\b{re.escape(n)}\b", "<name>", text)
    text = re.sub(r"(?i)\b[a-z][\w.-]*(?=\\+domain (?:users|admins|computers|guests)\b)", "<network>", text)
    text = re.sub(r"\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01])|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7]))(?:\.\d{1,3}){2,3}\b(?!\.\d)", "<address>", text)      # computers on your own network
    text = re.sub(r"(?i)\b[\w-]+\.(?:local|lan|home\.arpa)\b", "<address>", text)
    return re.sub(r"(\\[nrt])?[\w.+-]+@[\w-]+\.[\w.]+", r"\1<address>", text)       # in a record, a new line before it is written \n


class Check:
    def __init__(self, cfg: Config, say: Callable[[str], None] = print) -> None:
        self.cfg, self.say, self.rows = cfg, say, []

    def part(self, name: str, fn: Callable[[], Any]) -> Any:
        t0 = time.monotonic()
        try:
            note, ok = fn(), True
        except Skip as e:
            note, ok = str(e), None
        except Exception as e:  # noqa: BLE001 - a broken part is what this is here to find
            note, ok = f"{type(e).__name__}: {e}", False
            self.rows.append({"part": name + " (details)", "ok": None, "note": scrub(traceback.format_exc()[-2500:]), "seconds": 0})
        row = {"part": name, "ok": ok, "note": scrub(str(note or "")), "seconds": round(time.monotonic() - t0, 1)}
        self.rows.append(row)
        self.say(f"[{'ok' if ok else 'FAILED' if ok is False else 'skipped'}] {name}{': ' + row['note'] if row['note'] else ''}")
        return note if ok else None

    # -- the parts -------------------------------------------------------------------------

    def setup(self) -> str:
        have = {}
        for d in ("anthropic", "httpx2", "websockets", "pillow", "comtypes", "pyobjc-core"):
            try:
                have[d] = meta.version(d)
            except meta.PackageNotFoundError:
                if d in ("comtypes", "pyobjc-core") and (d == "comtypes") != (sys.platform == "win32"):
                    continue
                if d == "pyobjc-core" and sys.platform != "darwin":
                    continue
                have[d] = "missing"
        if "missing" in have.values():
            raise RuntimeError(f"missing: {[k for k, v in have.items() if v == 'missing']}")
        return f"Aura {__version__}, Python {platform.python_version()}, {platform.system()} {platform.release()} {platform.version()} {platform.machine()}; " + ", ".join(f"{k} {v}" for k, v in have.items())

    def sandbox(self) -> str:
        from .sandbox import Sandbox
        sb = Sandbox(self.cfg.workspace, self.cfg.sandbox, self.cfg.docker_image)
        if sb.kind == "docker":                      # trying it would download an image
            return "commands run walled in by Docker (found, not tried here)"
        with tempfile.TemporaryDirectory(prefix="aura-check-", dir=self.cfg.home.resolve().parent) as d:      # a folder that isn't the workspace, as with --folder
            for place in (self.cfg.workspace, Path(d)):
                (place / "aura-check.py").write_text("open('aura-check.txt', 'w').write('x'); print(6*7)")
                r = sb.run([sys.executable, "-I", str(place / "aura-check.py")], cwd=place, write=[self.cfg.workspace, place])
                for f in ("aura-check.py", "aura-check.txt"):
                    (place / f).unlink(missing_ok=True)
                if "42" not in r.output:
                    raise RuntimeError(f"a command didn't run in {'the workspace' if place == self.cfg.workspace else 'another folder'} ({sb.kind}): {r.output[:300]}")
        return f"commands run {'walled in' if sb.confined else 'with no wall, so each one asks you'} ({sb.kind})"

    def screen(self, desktop: Any) -> str:
        if desktop is None:
            raise Skip("no desktop here that Aura can work")
        if (p := desktop.sys.problem()):
            raise RuntimeError(p)
        t0 = time.monotonic()
        wins = desktop.windows()
        seen = f"sees {len([w for w in wins if not w.popup])} windows in {time.monotonic() - t0:.1f} s"
        try:
            im, area = desktop.sys.grab(None)
        except RuntimeError as e:
            raise RuntimeError(f"{seen}, but {e}") from None
        dark = im.convert("L").resize((40, 40)).getextrema()
        return (f"{seen}; screen {int(area.width)} by {int(area.height)}, picture {im.width} by {im.height}"
                + ("; the picture is one flat color, which on a Mac means Screen Recording isn't allowed yet" if dark[0] == dark[1] else ""))

    def look(self, desktop: Any, lab: Any) -> str:
        """Read the practice window and say how good the reading was."""
        from .lab.run import DeskApp
        if desktop is None:
            raise Skip("no desktop")
        top = Path(tempfile.mkdtemp(prefix="aura-check-"))
        a = DeskApp(top, {"records": [{"name": "Ann", "size": "Small"}], "saved": True})
        try:
            a.wait(desktop)
            w = next(w for w in desktop.windows() if w.title == "Practice desk")
            t0 = time.monotonic()
            root = desktop.sys.tree(w.window_id)
            took = time.monotonic() - t0
            lines = desktop.render(w, root)
            want = ("Name", "Size", "Password", "Urgent", "Add", "Save", "Ann, Small")
            missing = [x for x in want if not any(f'"{x}' in y for y in lines)]
            shape = "\n".join(lines)
            if missing:
                raise RuntimeError(f"didn't see {missing} in the practice window. It read:\n{shape[:2500]}")
            if "secret" not in shape:
                raise RuntimeError("the password box wasn't recognised as one")
            return f"read {sum(1 for _ in root.walk())} controls in {took * 1000:.0f} ms, app name {w.app!r}"
        finally:
            a.close()
            shutil.rmtree(top, ignore_errors=True)

    def keys(self, desktop: Any) -> str:
        """Type and click for real in the practice window, for controls that don't take the system's way."""
        from .agent import Aura
        from .lab.run import DeskApp
        from .lab.standin import _ref
        if desktop is None:
            raise Skip("no desktop")
        top = Path(tempfile.mkdtemp(prefix="aura-check-"))
        a, mini = DeskApp(top, {"records": [], "saved": True}), Aura(replace(self.cfg, home=top / "h", workspace=top / "w"), models={"main": None}, desktop=desktop)     # type: ignore[dict-item]
        try:
            a.wait(desktop)
            run = mini.new_run("check")
            page = desktop.look(run, "Practice desk")
            desktop.click(run, _ref(page, '"Name"'), mouse=True)
            desktop.sys.type("Zoë 7")
            desktop.press(run, "Tab")
            now = desktop.look(run, "Practice desk")
            if '"Name" = "Zoë 7"' not in now:
                raise RuntimeError(f"typed text didn't arrive. The window read:\n{now[:2000]}")
            desktop.click(run, _ref(page, '"Urgent"'), mouse=True)
            now = desktop.look(run, "Practice desk")
            if not any('checkbox "Urgent"' in x and 'on)' in x for x in now.splitlines()):
                raise RuntimeError("a real mouse click missed the checkbox")
            return "typed with the keyboard and clicked with the mouse"
        finally:
            desktop.release(run.id)
            mini.close()
            a.close()
            shutil.rmtree(top, ignore_errors=True)

    def chrome(self) -> str:
        """Start the browser the way a job does, load a small page and read it."""
        from .agent import Aura
        from .browser.chrome import find_chrome
        from .tools.base import ToolError
        try:
            find_chrome(self.cfg.browser.get("path", ""))
        except ToolError as e:
            raise Skip(str(e)) from None
        top = Path(tempfile.mkdtemp(prefix="aura-check-"))
        mini = Aura(replace(self.cfg, home=top / "h", workspace=top / "w", browser={**self.cfg.browser, "headless": True, "throwaway": True}), models={"main": None}, desktop=None)     # type: ignore[dict-item]
        try:
            t0 = time.monotonic()
            version = mini.browser.cdp.call("Browser.getVersion")["product"]
            started = time.monotonic() - t0
            page = mini.browser.page(mini.new_run("check"))
            page.cmd("Page.navigate", {"url": "data:text/html,<title>t</title><button>Press me</button>"})
            page.settle()
            if '"Press me"' not in "\n".join(page.js("view", 2000)["lines"]):
                raise RuntimeError(f"{version} started, but a small page couldn't be read")
            return f"{version} started in {started:.1f} s and a page was read"
        finally:
            mini.close()
            shutil.rmtree(top, ignore_errors=True)

    def job(self, lab: Any, family: str, times: int = 1) -> str:
        from .learn.lessons import Knowledge
        jobs = [j for j in lab.jobs if j.family == family]
        if not jobs:
            raise Skip("can't be tried here")
        took = []
        for n in range(times):
            r = lab.once(jobs[n % len(jobs)], 40 + n, Knowledge("none"))
            took.append(r.seconds)
            if not r.ok:
                raise RuntimeError(f"{r.job}: {r.broke or r.detail} (after {r.steps} steps, {r.status})" + (f". What went wrong: {r.trouble}" if r.trouble else ""))
        return f"done right, {sum(took) / len(took):.1f} s each"

    def run(self) -> dict[str, Any]:
        from .agent import Aura
        from .desktop.hands import open_desktop
        from .lab.run import Lab
        from .lab.selftest import odds
        from .lab.standin import StandIn
        self.cfg.ensure()
        self.part("Setup", self.setup)
        self.part("Running commands", self.sandbox)
        box: list[Any] = []
        self.part("Opening the desktop", lambda: (box.append(open_desktop(strict=True)), "")[1])
        desktop = box[0] if box else None
        a = Aura(replace(self.cfg, learn=False, check=False), models={"main": StandIn(0)}, desktop=desktop)
        try:
            lab = Lab(a, lambda j, seed, k: StandIn(seed, slip=0, luck=0), standin=True, limit=0)
            self.part("Seeing the screen", lambda: self.screen(desktop))
            self.part("Reading a window", lambda: self.look(desktop, lab))
            self.part("Opening the browser", self.chrome)
            for name, family in (("Files job", "ledger"), ("Desktop job: add someone and save", "desk-add"), ("Desktop job: remove someone", "desk-remove"), ("Browser job: fill a basket", "basket"),
                                 ("Browser job: book a room", "rooms"), ("Browser job: look something up", "look-up")):
                self.part(name, lambda f=family: self.job(lab, f))
            self.part("Real mouse and keyboard", lambda: self.keys(desktop))
        finally:
            a.close()
        self.part("The lab's statistics", lambda: _odds(odds(500)))
        return {"what": "Aura check, done by a stand-in program, no AI model", "when": time.strftime("%Y-%m-%d"), "system": platform.system(), "aura": __version__,
                "passed": sum(r["ok"] is True for r in self.rows), "failed": sum(r["ok"] is False for r in self.rows), "parts": self.rows}


class Skip(Exception):
    pass


def _odds(rows: list[dict[str, Any]]) -> str:
    worst = max(r["kept"] for r in rows if r["lesson"].startswith("useless"))
    if worst > 0.05:
        raise RuntimeError(f"a useless lesson is kept {worst:.1%} of the time")
    return f"a useless lesson is kept at most {worst:.1%} of the time"


def write(report: dict[str, Any], to: Path) -> Path:
    to.parent.mkdir(parents=True, exist_ok=True)
    to.write_text(scrub(json.dumps(report, indent=2, ensure_ascii=False)), encoding="utf-8")
    return to
