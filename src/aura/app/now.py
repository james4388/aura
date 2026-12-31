"""What a job is about to do, in one plain line, and everything the bubble shows about it."""

from __future__ import annotations

import re
import threading
import time
from pathlib import PurePath
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from ..store import waits_for
from ..tools.base import clip

if TYPE_CHECKING:
    from .server import App

#: What kind of step a tool is: the bubble has one icon for each.
KINDS = {"browser": "web", "fetch": "web", "web": "web", "desktop": "app", "run": "command", "new": "command", "end": "command", "start": "helpers", "wait": "helpers",
         "read": "file", "write": "file", "edit": "file", "list": "file", "find": "file", "move": "file", "delete": "file"}


def _site(url: Any) -> str:
    host = urlsplit(str(url)).netloc.rsplit("@", 1)[-1]
    return host.removeprefix("www.") or clip(str(url), 40)


def _file(p: Any) -> str:
    return PurePath(str(p).replace("\\", "/")).name or str(p)


def _q(text: Any, n: int = 40) -> str:
    return f"“{clip(' '.join(str(text).split()), n)}”"


def kind(tool: str) -> str:
    return "command" if tool == "run_script" else KINDS.get(tool.split("_")[0], "think")


def named(run: Any, tool: str, ref: Any) -> str:
    """The name of the control behind a ref, as this run last saw it."""
    try:
        if tool.startswith("desktop_"):
            return f"“{clip(run.aura.desktop.seen[ref].name, 40)}”"
        page = run.aura.browser.pages[run.id][-1]
        line = next(x for x in page.lines if f"[{ref}]" in x)
        return _q(re.search(r'"([^"]+)"', line)[1])                 # type: ignore[index]
    except Exception:  # noqa: BLE001 - only a nicer sentence hangs on it
        return ""


def sentence(run: Any, tool: str, a: dict[str, Any]) -> str:
    """The step in everyday words."""
    at = named(run, tool, a["ref"]) if a.get("ref") else ""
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
    return {"wait_agents": "Waiting for my helpers", "run_command": "Running a command", "run_python": "Running a small script", "run_script": "Doing it the way that worked before",
            "add_tasks": "Writing down the steps", "set_task": "Ticking off a step", "use_skill": f"Reading what I know about {a.get('name', 'this')}", "save_skill": "Saving how this is done",
            "new_sandbox": "Making a safe copy to try this in", "end_sandbox": "Clearing up the safe copy"}.get(tool, "Using " + tool.replace("_", " "))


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
            elif k == "note" and "used the mouse" in row.get("text", ""):
                n.update(line="Carrying on, now that you're done with the mouse")
            elif k not in ("end", "helper", "helper_done", "said", "learned", "verdict", "files", "error", "question", "paused"):
                return False
            return True


def view(app: "App") -> dict[str, Any]:
    """Everything the bubble shows, in one piece."""
    st, control = app.aura.store, app.aura.control.state()
    cards = list(app.window.cards.values())
    jobs = []
    for rid in list(app.session)[-12:]:
        run, row = app.live.get(rid), st.get_run(rid)
        if row is None:
            continue
        now = app.now.at.get(rid, {})
        rows = st.tasks(rid)
        helpers = {}
        if run is not None:
            for name, (c, t, _) in list(run.children.items()):
                if t.is_alive():
                    helpers[c.line] = {"name": name, "waits": c.holding, "line": app.now.at.get(c.id, {}).get("line", ""), "kind": app.now.at.get(c.id, {}).get("kind", "think")}
        jobs.append({
            "id": rid, "goal": row["goal"], "live": run is not None, "status": row["status"], "answer": (row["answer"] or "") if run is None else "", "outcome": row["outcome"],
            "paused": bool(run and run.paused.is_set()), "background": bool(run and run.background), "mouse": control["holder"] == rid, "waits": rid in control["waiting"],
            "line": now.get("line", ""), "kind": now.get("kind", "think"), "busy": bool(now.get("busy")),
            "helpers": len(helpers),
            "tasks": [{"id": r["id"], "title": r["title"], "status": r["status"], "note": r["note"] or "", "parent": r["parent"], "waits": waits_for(r, rows) if r["status"] == "todo" else [],
                       "helper": helpers.get(r["id"])} for r in rows]})
    return {"jobs": jobs, "cards": cards, "elsewhere": bool(control["elsewhere"]), "at": len(app.window.events), "home": str(app.aura.cfg.workspace)}
