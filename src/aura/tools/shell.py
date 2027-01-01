"""Commands, and throwaway sandboxes to try things in."""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..gate import COMMAND, command_risks, inside
from .base import Tool, ToolError, b, clip, i, rel, s

if TYPE_CHECKING:
    from ..loop import Run

_REFUSED = re.compile(r"Operation not permitted|Permission denied|Read-only file system")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]{0,30}")


def _place(run: "Run", sandbox: str) -> Path:
    if not sandbox:
        return run.folder
    p = _box(run, sandbox)
    if not p.is_dir():
        raise ToolError(f"there is no sandbox {sandbox!r}; make it with new_sandbox")
    return p


def _box(run: "Run", name: str) -> Path:
    if not _NAME.fullmatch(name):
        raise ToolError("a sandbox name is letters, digits, - and _")
    return run.cfg.workspace / ".sandboxes" / run.root_id / name


def _risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    cmd = a.get("command") or a.get("code") or ""
    net = bool(a.get("internet"))
    return "Run a command" if "command" in a else "Run a Python script", command_risks(cmd, confined=run.sandbox.confined, network=net), \
        cmd + ("\n\n(with internet)" if net else "")


def _run(run: "Run", argv: str | list[str], place: Path, seconds: int, internet: bool, sandbox: str) -> Any:
    """In a throwaway sandbox only that folder can change; otherwise every folder this run was given."""
    mine = run.may_write()
    return run.sandbox.run(argv, place, timeout=min(seconds, 1800), network=internet, stop=run.stop_event, write=[place] if sandbox else mine, read=[*(mine if sandbox else []), *run.given])


def run_command(run: "Run", command: str, seconds: int = 120, internet: bool = False, sandbox: str = "") -> str:
    return finish(run, _run(run, command, _place(run, sandbox), seconds, internet, sandbox), seconds)


def run_python(run: "Run", code: str, seconds: int = 120, internet: bool = False, sandbox: str = "") -> str:
    place = _place(run, sandbox)
    script = place / f".aura-script-{run.id[-5:]}-{run.trace.count}.py"
    script.write_text(code, encoding="utf-8")
    try:
        py = "python" if run.sandbox.kind == "docker" else sys.executable
        name = script.name if run.sandbox.kind == "docker" else str(script)
        r = _run(run, [py, "-I", name], place, seconds, internet, sandbox)
        if r.code == 2 and "can't open file" in r.output and script.name in r.output:
            raise RuntimeError(f"Python wasn't allowed to read the script that Aura put in {place}. Nothing in it ran, and changing it won't help. This is Aura's own fault: "
                               f"work with the other tools, and say so in your report. ({clip(r.output.strip(), 300)})")
        return finish(run, r, seconds)
    finally:
        script.unlink(missing_ok=True)


def finish(run: "Run", r: Any, seconds: int, walled: bool = True) -> str:
    """What a command wrote, for the model. ``walled``: whether it ran behind this computer's wall."""
    text = r.output.strip()
    saved = ""
    if len(text) > 12_000:
        f = run.folder / f"output-{run.trace.count}.txt"
        f.write_text(text, encoding="utf-8")
        saved = rel(f, run.folder)
    text = clip(text, saved=saved)
    if walled and run.sandbox.confined and _REFUSED.search(text):          # "ls x | head" ends well even when ls was refused
        text = f"(Some of this was refused. Commands may only use {', '.join(map(str, run.may_write()))}, and change nothing else. What was refused is missing below.)\n{text}"
    if r.timed_out:
        raise ToolError(f"stopped after {r.seconds:.0f} s (the limit was {seconds}).\n{text}")
    if r.code:
        raise ToolError(f"ended with code {r.code}\n{text}")
    return text or "(done, no output)"


def new_sandbox(run: "Run", name: str, copy: str = "") -> str:
    box = _box(run, name)
    if box.exists():
        raise ToolError(f"sandbox {name!r} is already there")
    if copy:
        from .files import resolve
        src = resolve(run, copy)
        if not inside(src, run.may_read()):
            raise ToolError("a sandbox can only copy from folders I may read")
        if not src.exists():
            raise ToolError(f"there is no {copy}")
        ignore = shutil.ignore_patterns(".sandboxes", ".git", "node_modules", ".venv", "__pycache__")
        if src.is_dir():
            shutil.copytree(src, box, ignore=ignore)
        else:
            box.mkdir(parents=True)
            shutil.copy2(src, box / src.name)
    else:
        box.mkdir(parents=True)
    how = {"none": "a separate folder only: commands in it are not walled in on this computer"}.get(
        run.sandbox.kind, "walled in: no internet unless you ask, nothing outside it can change")
    return f"Sandbox {name!r} is ready at {box} ({how}). Run things in it with sandbox={name!r}."


def end_sandbox(run: "Run", name: str, keep: list[str] | None = None) -> str:
    box = _place(run, name)
    kept = []
    for item in keep or []:
        src = (box / item).resolve()
        if box.resolve() not in src.parents or not src.exists():
            raise ToolError(f"{item} isn't in sandbox {name!r}")
        dst = (run.folder / item).resolve()
        if not inside(dst, [run.folder]):
            raise ToolError(f"{item} would land outside your folder")
        run.backup(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        (shutil.copytree(src, dst, dirs_exist_ok=True) if src.is_dir() else shutil.copy2(src, dst))
        kept.append(item)
    shutil.rmtree(box)
    return f"Sandbox {name!r} is gone." + (f" Kept: {', '.join(kept)}" if kept else " Nothing was kept.")


_COMMON = {"seconds": i("Time limit, default 120"), "internet": b("Let it use the internet (asks the person)"),
           "sandbox": s("Run it in this sandbox instead of your folder")}

TOOLS = [
    Tool("run_command", "Run a shell command in your folder (bash on Mac and Linux, PowerShell on Windows).",
         {"command": s("The command"), **_COMMON}, run_command, ["command"], risk=_risk),
    Tool("run_python", "Run a Python script in your folder. Best for bulk or fiddly file work. Print what you want to see.",
         {"code": s("The script"), **_COMMON}, run_python, ["code"], risk=_risk),
    Tool("new_sandbox", "Make a throwaway folder to try something risky or messy in, away from real files.",
         {"name": s("Short name"), "copy": s("File or folder to copy in")}, new_sandbox, ["name"]),
    Tool("end_sandbox", "Throw a sandbox away, keeping only the files you name.",
         {"name": s("Which one"), "keep": {"type": "array", "items": {"type": "string"}, "description": "Files or folders to copy to your folder first"}},
         end_sandbox, ["name"]),
]
__all__ = ["COMMAND", "TOOLS"]
