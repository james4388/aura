"""What a job is about to do, in one plain line, and everything the bubble shows about it."""

from __future__ import annotations

import re
import threading
import time
from pathlib import PurePath
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ..store import in_order, waits_for
from ..tools.base import clip

if TYPE_CHECKING:
    from .server import App

#: What kind of step a tool is: the bubble has one icon for each.
KINDS = {"browser": "web", "fetch": "web", "web": "web", "desktop": "app", "run": "command", "new": "command", "end": "command", "start": "helpers", "wait": "helpers",
         "read": "file", "write": "file", "edit": "file", "list": "file", "find": "file", "move": "file", "delete": "file", "listen": "file"}


def _site(url: Any) -> str:
    host = urlsplit(str(url)).netloc.rsplit("@", 1)[-1]
    return host.removeprefix("www.") or clip(str(url), 40)


def _file(p: Any) -> str:
    return PurePath(str(p).replace("\\", "/")).name or str(p)


def _q(text: Any, n: int = 40) -> str:
    return f"“{clip(' '.join(str(text).split()), n)}”"


def kind(tool: str) -> str:
    return "command" if tool in ("run_script", "run_steps") else "file" if tool == "ask_table" else KINDS.get(tool.split("_")[0], "think")


def named(run: Any, tool: str, ref: Any) -> str:
    """The name of the control behind a ref, as this run last saw it."""
    if run is None:
        return ""
    try:
        if tool.startswith("desktop_"):
            return f"“{clip(run.aura.desktop.seen[ref].name, 40)}”"
        page = run.aura.browser.pages[run.id][-1]
        line = next(x for x in page.lines if f"[{ref}]" in x)
        return _q(re.search(r'"([^"]+)"', line)[1])                 # type: ignore[index]
    except Exception:  # noqa: BLE001 - only a nicer sentence hangs on it
        return ""


def sentence(run: Any, tool: str, a: dict[str, Any], name: str = "") -> str:
    """The step in everyday words. ``name``: what the control is called, where the record says so."""
    at = _q(name) if name else named(run, tool, a["ref"]) if a.get("ref") else ""
    what = tool.split("_", 1)[-1]
    if tool in ("browser_open", "fetch_page"):
        return f"Opening {_site(a.get('url', ''))}"
    if tool.startswith(("browser_", "desktop_")):
        app = tool.startswith("desktop_")
        plain = {"look": "Reading the window" if app else "Reading the page", "read": "Reading the whole page", "windows": "Checking which windows are open", "picture": "Taking a look at it",
                 "scroll": "Scrolling", "back": "Going back a page", "drag": "Dragging it into place", "tabs": "Going through my tabs", "upload": "Adding a file to the page",
                 "dialog": "Answering the page's question", "script": "Working the page with a small script", "click_at": "Clicking a spot in the window", "fill": "Filling in the form"}
        if what == "open":
            return f"Opening {_file(a.get('what', ''))}"
        if what == "click":
            return f"Clicking {at or 'a button'}"
        if what == "type":
            return f"Typing {_q(a.get('text', ''), 30)}" + (f" in {at}" if at else "")
        if what == "press":
            return f"Pressing {a.get('keys', '')}"
        if what == "wait":
            return f"Waiting for {_q(a.get('text', ''))}" + (" to go away" if a.get("gone") else "")
        return plain.get(what, "Working in the app" if app else "Working on the page")
    if tool == "ask_person" or tool == "hand_over":
        return "I have a question for you" if tool == "ask_person" else "This step is yours"
    if tool == "listen":
        return f"Listening to {_file(a.get('path', ''))}"
    if tool in ("read_file", "write_file", "edit_file", "delete_file"):
        return f"{ {'read': 'Reading', 'write': 'Writing', 'edit': 'Changing', 'delete': 'Deleting'}[tool.split('_')[0]] } {_file(a.get('path', 'a file'))}"
    if tool == "move_file":
        return f"Moving {_file(a.get('path', ''))} to {_file(a.get('to', ''))}"
    if tool == "list_files":
        return "Looking through the folder" if a.get("path", ".") in (".", "") else f"Looking through {_file(a['path'])}"
    if tool == "find_text":
        return "Searching inside the files"
    if tool == "start_agents":
        n = len(a.get("jobs") or a.get("agents") or [])
        return f"Starting {n} helpers" if n > 1 else "Starting a helper"
    return {"wait_agents": "Waiting for my helpers", "run_command": "Running a command", "run_python": "Running a small script", "run_script": "Doing it the way that worked before", "run_steps": "Doing the same thing many times", "ask_table": "Adding up a table",
            "add_tasks": "Writing down the steps", "set_task": "Ticking off a step", "use_skill": f"Reading what I know about {a.get('name', 'this')}", "save_skill": "Saving how this is done",
            "new_sandbox": "Making a safe copy to try this in", "end_sandbox": "Clearing up the safe copy"}.get(tool, "Using " + tool.replace("_", " "))


def steps(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A record as plain lines: one for each step, with the model's own words where it gave some, and same steps in a row as one."""
    out: list[dict[str, Any]] = []
    t0, said = next((r["t"] for r in rows if r["kind"] == "start"), 0), ""

    def add(line: str, icon: str, r: dict[str, Any], **more: Any) -> None:
        if out and out[-1]["line"] == line and out[-1]["kind"] == icon and not more:
            out[-1].update(times=out[-1]["times"] + 1, at=round(r["t"] - t0), ok=r.get("ok", True))
        else:
            out.append({"n": r["n"], "line": line, "kind": icon, "at": round(r["t"] - t0), "ok": r.get("ok", True), "times": 1, **more})
    for r in rows:
        k = r["kind"]
        if k == "think":
            said = own_words(r.get("text") or "") if r.get("calls") else ""
        elif k == "tool":
            if r["tool"] not in ("add_tasks", "set_task", "ask_person", "start_agents"):
                target = r.get("target") if isinstance(r.get("target"), dict) else {}
                add(said or sentence(None, r["tool"], r.get("args") or {}, str(target.get("name") or "")), kind(r["tool"]), r, **({"no": True} if r.get("denied") else {}))
            said = ""
        elif k == "said":
            add(r["text"], "you", r)
        elif k == "question":
            add(f"{r['question']} You said: {r['answer'] or 'nothing'}", "you", r)
        elif k == "helper":
            add(f"Started a helper: {clip(r['task'], 120)}", "helpers", r)
        elif k == "check" and r.get("problems"):
            add("Looked it over again and found: " + "; ".join(r["problems"]), "check", r)
        elif k == "check" and r.get("error") and not any(x["kind"] == "check" and x["n"] > r["n"] for x in rows):
            add("I couldn't get a second look at this, so nobody checked it", "check", r)
        elif k == "plan" and r.get("text"):
            add("The bigger model stepped in" if r.get("stuck") else "The bigger model made a plan", "plan", r, more=r["text"])
        elif k == "room":
            add("Made room by putting older results away", "room", r)
        elif k == "learned" and r.get("lessons"):
            add("Something to remember, not proven yet: " + " ".join(f"when {x['when']}, {x['do']}" for x in r["lessons"]), "learned", r)
        elif k == "lessons":
            add(f"Used {len(r['ids'])} lesson{'s' if len(r['ids']) > 1 else ''} from earlier jobs", "learned", r)
        elif k == "error":
            add("Problem: " + (str(r["error"]).strip().splitlines() or [""])[-1], "error", {**r, "ok": False})
    return out


def own_words(text: str) -> str:
    """The first sentence the model wrote beside its step, if it is short enough to show."""
    text = " ".join(re.sub(r"[*_`#>]+", "", text).split())
    first = re.split(r"(?<=[.!?:])\s", text)[0].rstrip(".:")
    return first if 6 < len(first) <= 110 else ""


class Now:
    """The latest step of every job and helper. Fed by the record as it is written."""

    def __init__(self) -> None:
        self.at: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def see(self, run: Any, run_id: str, row: dict[str, Any]) -> bool:
        """Take in one row of the record. True when the bubble has something new to show."""
        with self._lock:
            n = self.at.setdefault(run_id, {"line": "", "kind": "think", "busy": False, "said": "", "since": time.time()})
            k = row["kind"]
            if k == "now":
                n.update(line=n["said"] or sentence(run, row["tool"], row["args"]), kind=kind(row["tool"]), busy=True, said="", since=time.time())
            elif k == "think":
                n.update(said=own_words(row.get("text") or "") if row.get("calls") else "")
            elif k == "tool":
                n.update(busy=False, since=time.time())
                if row["tool"] in ("add_tasks", "set_task"):
                    n["line"] = ""
            elif k == "start":
                n.update(line="", kind="think", busy=False)
            elif k == "control" and row.get("state") == "waits":
                n.update(line="Waiting for the mouse", kind="app", busy=True)
            elif k == "note" and "Allow" in row.get("text", ""):
                n.update(line="Press Allow in your Chrome", kind="web", busy=True)
            elif k == "note" and "used the mouse" in row.get("text", ""):
                n.update(line="Carrying on, now that you're done with the mouse")
            elif k not in ("end", "helper", "helper_done", "said", "learned", "verdict", "files", "error", "question", "paused"):
                return False
            return True


def view(app: "App", only: list[str] | None = None) -> dict[str, Any]:
    """Everything the bubble shows, in one piece, or the same for some jobs alone."""
    st, control = app.aura.store, app.aura.control.state()
    cards = app.cards()
    jobs = []
    for rid in only if only is not None else list(app.session)[-12:]:
        run, row = app.live.get(rid), st.get_run(rid)
        if row is None:
            continue
        now = app.now.at.get(rid, {})
        rows = in_order(st.tasks(rid))
        helpers = {}
        if run is not None:
            for name, (c, t, _) in list(run.children.items()):
                if t.is_alive():
                    helpers[c.line] = {"name": name, "waits": c.holding, "line": app.now.at.get(c.id, {}).get("line", ""), "kind": app.now.at.get(c.id, {}).get("kind", "think")}
        jobs.append({
            "id": rid, "goal": row["goal"], "title": row["title"] or row["goal"], "live": run is not None, "status": row["status"], "answer": (row["answer"] or "") if run is None else "", "outcome": row["outcome"],
            "paused": bool(run and run.paused.is_set()), "background": bool(run and run.background), "mouse": control["holder"] == rid, "waits": rid in control["waiting"],
            "line": now.get("line", ""), "kind": now.get("kind", "think"), "busy": bool(now.get("busy")), "asking": row["permission"],
            "helpers": len(helpers),
            "tasks": [{"id": r["id"], "title": r["title"], "status": r["status"], "note": r["note"] or "", "parent": r["parent"], "waits": waits_for(r, rows) if r["status"] == "todo" else [],
                       "helper": helpers.get(r["id"])} for r in rows]})
    return {"jobs": jobs, "cards": cards, "asking": app.aura.cfg.permission, "elsewhere": bool(control["elsewhere"]), "at": len(app.window.events), "home": str(app.aura.cfg.workspace)}
