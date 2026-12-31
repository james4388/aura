"""Many steps in one go: the model writes a script, and Aura does each step of it as if the model had asked for it one at a time.

What makes it quick is that the model isn't asked between the steps. What makes
it safe is that nothing else changes: a step from a script goes through the same
gate, waits for the same yes, is written in the same record, and only the job
that has the mouse gets the mouse. The script itself can reach nothing.
"""

from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..models import Call
from ..sandbox import clean_env
from .base import Tool, ToolError, clip, s

if TYPE_CHECKING:
    from ..loop import Run

CHILD = Path(__file__).parent.parent / "steps_child.py"
MOST_STEPS, MOST_LOOKS, THINKING, LONGEST = 120, 400, 20, 1800      # steps that do something in one script, looks, seconds without either, seconds in all
#: What a script can do. Not here: running code, helpers, questions to the person, and code inside a page.
_ALSO = {"read_file", "list_files", "find_text", "ask_table", "write_file", "edit_file", "move_file", "delete_file", "fetch_page"}
_NOT = {"browser_script", "browser_picture", "desktop_picture", "desktop_click_at", "desktop_drag"}


def allowed(run: "Run") -> dict[str, Tool]:
    return {n: t for n, t in run.tools.items() if (n.startswith(("browser_", "desktop_")) or n in _ALSO) and n not in _NOT}


def run_steps(run: "Run", code: str) -> str:
    tools = allowed(run)
    ask = {"code": code, "on": "desktop" if "desktop_" in code and "browser_" not in code else "browser",
           "reads": [n for n, t in tools.items() if t.reads and n != "browser_wait"], "tools": {n: [*t.required, *(k for k in t.params if k not in t.required)] for n, t in tools.items()}}
    p, lines, clean = _start(run)
    done: list[str] = []
    looks = 0
    last, end, began = "", None, time.monotonic()
    try:
        p.stdin.write((json.dumps(ask) + "\n").encode())
        p.stdin.flush()
        while end is None:
            try:
                raw = lines.get(timeout=THINKING)
            except queue.Empty:
                raise ToolError(_told(run, done, last, f"The script did nothing for {THINKING} seconds, so it was stopped. Is there a loop in it that never ends?")) from None
            if raw is None:
                raise ToolError(_told(run, done, last, "The script broke off."))
            d = json.loads(raw)
            if d.get("end"):
                end = d
                break
            why = _why_not(run, d, tools, len(done), looks, began)
            if why:
                raise ToolError(_told(run, done, last, f"Stopped at line {d.get('line', '?')}: {why}"))
            r = run._one(Call(f"{run.trace.count}-{len(done) + looks}", str(d["call"]), dict(d["args"])))
            if tools[d["call"]].reads:
                looks += 1
            else:
                done.append(f"{d['call']} {clip(json.dumps(d['args'], ensure_ascii=False), 90)}" + ("" if r.ok else ": didn't work"))
            last = r.text
            if r.denied:                              # a no ends the script: it isn't the script's to find a way round
                raise ToolError(_told(run, done, "", f"Stopped at line {d.get('line', '?')}: {r.text}"))
            p.stdin.write((json.dumps({"ok": r.ok, "text": r.text}) + "\n").encode())
            p.stdin.flush()
    except (BrokenPipeError, ValueError, OSError) as e:
        raise ToolError(_told(run, done, last, f"The script broke off ({type(e).__name__}).")) from None
    finally:
        if p.poll() is None:
            p.kill()
        clean()
    said = end.get("said", "").strip()
    if not end["ok"]:
        raise ToolError(_told(run, done, last, f"The script {'was not started' if end.get('never') else 'stopped'} at {end.get('error', 'a step')}", said))
    return f"The script ran to its end: {len(done)} step{'s' if len(done) != 1 else ''}." + (f"\nIt printed:\n{run.outside('your script', clip(said, 8000))}" if said else "") + \
        (f"\nThe last step brought:\n{clip(last, 2500)}" if last and not said else "") + "\nLook at the end result before you say it's done."


def _why_not(run: "Run", d: dict[str, Any], tools: dict[str, Tool], n: int, looks: int, began: float) -> str:
    run._break()                                      # Stop and pause count between any two steps
    if run.stop_event.is_set():
        return "the person stopped the run."
    if not run.inbox.empty():
        return "the person said something. Read it first; it comes with this answer."
    if d.get("call") not in tools:
        return f"a script can't use {d.get('call')!r}."
    if looks > MOST_LOOKS:
        return f"it looked {MOST_LOOKS} times. Check how far it came first."
    if n >= MOST_STEPS and not tools[d["call"]].reads:
        return f"a script may take {MOST_STEPS} steps at most. Check how far it came, then go on with another one."
    if time.monotonic() - began > LONGEST:
        return "it took too long."
    return ""


def _told(run: "Run", done: list[str], last: str, why: str, said: str = "") -> str:
    out = [why]
    if done:
        out.append(f"It took {len(done)} step{'s' if len(done) != 1 else ''} before that, and what they did stays done. The last ones:\n" + "\n".join(f"- {x}" for x in done[-6:]))
    if said:
        out.append("It printed:\n" + run.outside("your script", clip(said, 4000)))
    if last and last[:200] not in why:
        out.append("The last step brought:\n" + clip(last, 1500))
    return "\n".join(out)


def _start(run: "Run") -> tuple[Any, "queue.Queue[bytes | None]", Any]:
    scratch = os.path.realpath(tempfile.mkdtemp(prefix="aura-steps-"))
    env = clean_env(scratch) | {"TMPDIR": scratch, "TEMP": scratch, "TMP": scratch}
    argv = [sys.executable, "-I", str(CHILD)]
    if sys.platform == "win32":
        from ..low import start_low
        p = start_low(argv, env, scratch)
    else:
        if run.sandbox.kind in ("seatbelt", "bwrap"):
            argv = run.sandbox.wrap(argv, Path(scratch), False, scratch, write=[], read=[CHILD])
        p = subprocess.Popen(argv, cwd=scratch, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
    lines: queue.Queue[bytes | None] = queue.Queue()

    def pump() -> None:
        try:
            while x := p.stdout.readline(4_000_000):
                lines.put(x)
        except (OSError, ValueError):
            pass
        lines.put(None)
    threading.Thread(target=pump, daemon=True).start()

    def clean() -> None:
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except OSError:
                pass
        try:
            p.wait(timeout=5)
        except (subprocess.TimeoutExpired, OSError):
            pass
        if hasattr(p, "close"):
            p.close()
        shutil.rmtree(scratch, ignore_errors=True)
    return p, lines, clean


TOOLS = [
    Tool("run_steps", "Do many like steps at once with a short Python script, when you know how one goes: the same thing for each row, person or page. Your browser and desktop tools and the ones for files "
                      "are functions in it, with the same arguments, and each step still asks the person where it has to. Also there: find(\"Save\") gives the ref of the control called Save as the page is now, "
                      "find(\"Close\", after=\"Ann\") the first one after that text, page() the whole page as text, print() what you want to see. A step that fails stops the script. Do one round by hand first.",
         {"code": s('Like: for name, city in [("Ann", "Oslo"), ("Bob", "Rome")]:\n    browser_type(find("Name"), name)\n    browser_type(find("City"), city)\n    print(browser_click(find("Add")))')},
         run_steps, ["code"], reads=True),
]
