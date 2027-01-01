"""Aura's window: a small page served to this computer only.

Everything goes through one secret that is made fresh each time. Without it a
request gets nothing, so another website open in the same browser can't start a
job or press yes. The page's title starts with "Aura · ", and Aura's own hands
refuse to work any window that does (see ``desktop/hands.py``).
"""

from __future__ import annotations

import http.server
import json
import queue
import re
import secrets
import threading
import time
import uuid
import webbrowser
from importlib import resources
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlsplit

from ..agent import Aura
from ..config import Config, set_top
from ..gate import MODES, Approval, Decision, asks_anyway
from ..local_server import LocalServer
from ..models import ModelError
from ..tools.base import ToolError
from ..trace import Trace
from . import setup
from .now import Now, steps, view


class Window:
    """The person, through the page. Also collects what the page has to show."""

    def __init__(self) -> None:
        self.events: list[dict[str, Any]] = []
        self.cards: dict[str, dict[str, Any]] = {}
        self._answers: dict[str, "queue.Queue[dict[str, Any]]"] = {}
        self._new = threading.Condition()
        self._nudges = 0

    def push(self, kind: str, **data: Any) -> None:
        with self._new:
            self.events.append({"n": len(self.events) + 1, "kind": kind, **data})
            self._new.notify_all()

    def listen(self, run: str, row: dict[str, Any]) -> None:
        if row["kind"] not in ("turn", "doing", "now", "paused"):
            self.push("row", run=run, row=slim(row))

    def since(self, n: int, wait: float) -> list[dict[str, Any]]:
        with self._new:
            if len(self.events) <= n:
                self._new.wait(wait)
            return self.events[n: n + 500]

    def nudge(self) -> None:
        """Something small changed that has no row of its own."""
        with self._new:
            self._nudges += 1
            self._new.notify_all()

    def wait(self, at: str, wait: float) -> str:
        """Until anything is new, then a mark for where things stand."""
        with self._new:
            if (now := f"{len(self.events)}.{self._nudges}") == at:
                self._new.wait(wait)
                now = f"{len(self.events)}.{self._nudges}"
            return now

    def _card(self, card: dict[str, Any]) -> dict[str, Any]:
        box: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self.cards[card["id"]], self._answers[card["id"]] = card, box
        self.push("card", card=card)
        got = box.get()
        self.cards.pop(card["id"], None)
        self._answers.pop(card["id"], None)
        self.push("card_done", id=card["id"], answer=got)
        return got

    def answer(self, card: str, got: dict[str, Any]) -> bool:
        box = self._answers.get(card)
        if box is None or not box.empty():
            return False
        box.put(got)
        return True

    def drop_all(self) -> None:
        for c in list(self._answers):
            self.answer(c, {"ok": False, "note": "the window was closed", "text": ""})

    def approve(self, a: Approval) -> Decision:
        got = self._card({"id": a.id, "type": "approve", "run": a.run, "summary": a.summary, "tool": a.tool, "why": a.why(), "details": a.details, "remember": a.can_remember, "pilot": a.pilot, "follows": not asks_anyway(a)})
        return Decision(bool(got.get("ok")), str(got.get("note", ""))[:2000], bool(got.get("remember")) and a.can_remember)

    def ask(self, run: str, question: str, options: list[str]) -> str:
        return str(self._card({"id": uuid.uuid4().hex[:8], "type": "ask", "run": run, "summary": question, "options": options}).get("text", ""))[:4000]


def slim(row: dict[str, Any]) -> dict[str, Any]:
    """A trace row without what the page doesn't show."""
    keep = {k: v for k, v in row.items() if k in ("n", "t", "kind", "text", "calls", "tool", "args", "ok", "result", "status", "answer", "steps", "goal", "name", "task", "lessons",
                                                   "ids", "by", "error", "question", "denied", "note", "usage", "problems", "run", "state", "holder", "seconds")}
    if "result" in keep:
        keep["result"] = keep["result"][:1500]
    if "args" in keep:
        keep["args"] = {k: (v if len(str(v)) < 300 else str(v)[:300] + "…") for k, v in keep["args"].items()}
    return keep


MOST_GIVEN = 300_000_000


def about(p: Path) -> dict[str, Any]:
    return {"path": str(p), "name": p.name or str(p), "size": 0 if p.is_dir() else p.stat().st_size}


class App:
    def __init__(self, cfg: Config, **kw: Any) -> None:
        self.window = Window()
        self.now = Now()
        self.session: list[str] = []                 # the jobs started or picked up since Aura was opened, oldest first
        self.aura = Aura(cfg, self.window, self._listen, **kw)
        self.aura.sandbox.find_out()
        self.aura.name_jobs = True
        self.secret = secrets.token_urlsafe(24)
        self.live: dict[str, Any] = {}
        self.pick_folder: Callable[[], str] | None = None      # asks the person for a folder; the program's own window can, a page in a browser can't
        self.pick_files: Callable[[], list[str]] | None = None
        self.saved: Path | None = None               # the file of steps saved last, so that it can be shown
        self.testing: dict[str, Any] = {}            # the lessons being tried now
        self._lab: Any = None
        self.idle: Callable[[], None] = lambda: None     # what to do once no job is at work: the bubble takes its outline away

    @staticmethod
    def handed(paths: Any) -> list[Path]:
        """The files a person handed over with a job. They were picked or dropped by hand, so the job may read them wherever they are."""
        out = []
        for p in (Path(str(x)) for x in paths or []):
            if not p.is_absolute() or not p.exists():
                raise ValueError(f"{p.name} isn't there any more.")
            out.append(p.resolve())
        return out

    def keep(self, name: str, size: int, body: Any) -> dict[str, Any]:
        """A file from a page that can't say where it is, like a browser or a pasted picture: a copy goes into Aura's folder."""
        if size > MOST_GIVEN:
            raise ValueError(f"That file is over {MOST_GIVEN // 1_000_000} MB. Say where it is instead, and I'll open it there.")
        name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(". ")[-120:] or "file"
        folder = self.aura.cfg.workspace / "Given to Aura"
        folder.mkdir(parents=True, exist_ok=True)
        p, n = folder / name, 2
        while p.exists():
            p, n = folder / f"{Path(name).stem} {n}{Path(name).suffix}", n + 1
        with p.open("xb") as f:
            left = size
            while left > 0 and (data := body.read(min(left, 1 << 20))):
                f.write(data)
                left -= len(data)
        return about(p)

    def _listen(self, run_id: str, row: dict[str, Any]) -> None:
        if self.now.see(self._run(run_id), run_id, row):
            self.window.nudge()
        self.window.listen(run_id, row)

    def _run(self, run_id: str) -> Any:
        for r in list(self.live.values()):
            if r.id == run_id:
                return r
            for c, _, _ in list(r.children.values()):
                if c.id == run_id:
                    return c
        return None

    def start(self, run: Any) -> str:
        self.live[run.id] = run
        self.session = [*(x for x in self.session if x != run.id), run.id]

        def go() -> None:
            run.execute()
            self.live.pop(run.id, None)
            if not self.live:
                self.idle()
            self.window.push("changed")
        threading.Thread(target=go, name=f"aura-run-{run.id}", daemon=True).start()
        return run.id

    def state(self) -> dict[str, Any]:
        st, at = self.aura.store, len(self.window.events)      # counted first, so nothing that happens meanwhile is missed
        try:
            model = self.aura.cfg.model_name() if not self.aura._models else self.aura.model().name
        except ModelError as e:
            model = f"none ({e})"
        return {"model": model, "live": list(self.live), "control": self.aura.control.state(), "background": [r.id for r in self.live.values() if r.background], "cards": self.cards(), "at": at,
                "runs": st.all("SELECT id,goal,CASE title WHEN '' THEN goal ELSE title END title,status,outcome,steps,cost,started FROM runs WHERE parent IS NULL ORDER BY started DESC LIMIT 40"),
                "tasks": st.all("SELECT * FROM tasks ORDER BY id DESC LIMIT 100"), "lessons": [
                    {**{k: x[k] for k in ("id", "situation", "advice", "status", "why", "goal", "created")}, "used": st.one("SELECT count(*) n FROM uses WHERE lesson=?", (x["id"],))["n"]} for x in self.aura.lessons.all(model)],       # type: ignore[index]
                "testing": self.testing, "setup": setup.view(self)}

    def cards(self) -> list[dict[str, Any]]:
        """The open questions, each with the job it belongs to: a helper's question is its job's."""
        out = []
        for c in list(self.window.cards.values()):
            run = self._run(c["run"])
            out.append({**c, "root": run.root_id if run is not None else c["run"]})
        return out

    def job(self, run_id: str) -> dict[str, Any]:
        """Everything the window shows about one job."""
        row = self.aura.store.get_run(run_id)
        if row is None:
            raise KeyError("there is no such job")
        rows = Trace(self.aura.cfg.home / "runs" / row["id"]).rows()
        j = next((x for x in view(self, [run_id])["jobs"]), {})
        run = self.live.get(run_id)
        spent = run.usage.cost if run else row["cost"] or 0
        folder = next((r["folder"] for r in rows if r["kind"] == "start" and r.get("folder")), "")
        ended = next((r["t"] for r in reversed(rows) if r["kind"] == "end"), None)
        return {**j, "steps": steps(rows), "files": [] if run else setup.made(rows), "folder": folder, "started": row["started"], "seconds": round((ended or time.time()) - row["started"]) if row["started"] else 0,
                "cost": spent, "count": run.steps if run else row["steps"] or 0, "model": row["model"], "note": row["note"] or "", "by": row["outcome_by"] or ""}

    def asking(self, run_id: str, mode: str, run: Any = None) -> None:
        """How much the person wants to be asked from now on. Only this window calls it, so only they can change it."""
        if mode not in MODES or mode == "task" and not run_id:
            raise ValueError("There is no such choice.")
        own = "task" if mode == "task" else ""
        if mode != "task":
            if not (self.aura.cfg.home / "config.toml").exists():
                raise ValueError("Connect a model first.")
            set_top(self.aura.cfg.home, "permission", mode)
            self.aura.reload()
        if run_id:
            self.aura.store.set_run(run_id, permission=own)
            if run is not None:
                run.root.permission = own
        if mode in ("task", "always"):               # what is waiting for a yes of that kind has it now
            for c in self.cards():
                if c.get("follows") and (mode == "always" or c["root"] == run_id):
                    self.window.answer(c["id"], {"ok": True})
        self.window.push("changed")

    # -- trying lessons ----------------------------------------------------------------------------------

    def test_lessons(self, sure: bool) -> dict[str, Any]:
        """Try the lessons nobody has tried yet, on practice jobs, with and without each. Stops by itself after 25 minutes."""
        from ..lab.run import Lab
        if self.testing.get("on"):
            return {}
        if self.live:
            raise ValueError("Wait until no job is at work: they would get in each other's way.")
        lab = Lab(self.aura, limit=self.aura.cfg.max_cost or 5.0, say=lambda s: self._tested(line=" ".join(s.split())))
        items = [x for x in self.aura.lessons.all(lab.model_name) if x["status"] in ("new", "unclear")]
        if not items:
            return {"nothing": True}
        if max(getattr(self.aura.model("main"), "price", (0, 0))) > 0 and not sure:
            return {"asks": f"This runs practice jobs on a paid model and can cost up to ${lab.limit:.2f}. Go on?"}
        self._lab, self.testing = lab, {"on": True, "line": "Getting ready", "done": 0, "of": len(items)}
        lab.until = time.monotonic() + 25 * 60

        def go() -> None:
            try:
                for n, x in enumerate(items):
                    if lab.stopping or not lab.time_for(60):
                        break
                    self._tested(lesson=x["id"], done=n)
                    lab.test(f"lesson:{x['id']}")
            except Exception as e:  # noqa: BLE001 - shown where the test was started
                self._tested(error=str(e))
            finally:
                self.testing = {**self.testing, "on": False, "line": ""}
                self._lab = None
                self.window.push("changed")
        threading.Thread(target=go, name="aura-lab", daemon=True).start()
        return {}

    def _tested(self, **d: Any) -> None:
        self.testing = {**self.testing, **d}
        self.window.nudge()

    def close(self) -> None:
        if self._lab:
            self._lab.stop()
        runs = list(self.live.values())
        for r in runs:
            r.stop()
        self.window.drop_all()
        end = time.monotonic() + 4                   # so that what they did is written down before the book is closed
        while self.live and time.monotonic() < end:
            self.window.drop_all()
            time.sleep(0.05)
        self.aura.close()

    def do(self, what: str, d: dict[str, Any]) -> dict[str, Any]:
        run = self.live.get(str(d.get("run", "")))
        if what == "run":
            files = self.handed(d.get("files"))
            goal = str(d.get("goal", "")).strip() or ("Tell me what is in " + ("this file." if len(files) == 1 else "these files.") if files else "")
            if not goal:
                return {"error": "Say what to do first."}
            if self.testing.get("on"):
                return {"error": "I'm trying out lessons. Stop that first, or wait for it."}
            self.aura.model("main")                  # a missing model or key shows at once
            new = self.aura.new_run(goal, background=bool(d.get("background")))
            new.given += files
            if d.get("asking") == "task":            # picked before the job began
                new.permission = "task"
            return {"run": self.start(new)}
        if what == "say":
            files = self.handed(d.get("files"))
            text = str(d.get("text", "")).strip() or ("Look at " + ("this file too." if len(files) == 1 else "these files too.") if files else "")
            if not text:
                return {"error": "Say what to do first."}
            if run:
                run.say(text, files)
                return {"run": run.id}
            return {"run": self.start(self.aura.resume(str(d["run"]), text, files))}
        if what == "pick_files":
            return {"files": [about(Path(p)) for p in (self.pick_files() if self.pick_files else [])]}
        if what == "stop":
            if run:
                run.stop()
                for c in list(self.window.cards.values()):
                    self.window.answer(c["id"], {"ok": False, "note": "the person stopped the job", "text": ""})
            return {}
        if what in ("pause", "go_on"):
            if run:
                run.pause(what == "pause")
            return {}
        if what == "asking":
            self.asking(str(d.get("run") or ""), str(d["mode"]), run)
            return {}
        if what == "control":                        # the person gives the mouse to this job
            if not run:
                return {"error": "That job isn't working now."}
            self.aura.control.give(run)
            return {}
        if what == "answer":
            return {"ok": self.window.answer(str(d["id"]), d)}
        if what == "verdict":
            rid, ok, note = str(d["run"]), bool(d["ok"]), str(d.get("note", ""))
            threading.Thread(target=lambda: (self.aura.verdict(rid, ok, note), self.window.push("changed")), daemon=True).start()
            return {}
        if what == "drop_lesson":
            self.aura.lessons.drop(int(d["id"]))
            self.window.push("changed")
            return {}
        if what == "change_lesson":                  # the person's own wording is a lesson of its own: it has to prove itself again
            old = self.aura.lessons.get(int(d["id"]))
            if old is None:
                return {"error": "That lesson is gone."}
            new = self.aura.lessons.change(old["id"], str(d["situation"]), str(d["advice"]))
            if new is None:
                return {"error": "I can't keep that as a lesson. It may be empty, or tell me to skip asking you."}
            self.window.push("changed")
            return {"id": new}
        if what == "test_lessons":
            return self.test_lessons(bool(d.get("sure")))
        if what == "stop_test":
            if self._lab:
                self._lab.stop()
            return {}
        if what in ("open", "show"):
            setup.open_file(str(d["path"]), Trace(self.aura.cfg.home / "runs" / self.aura.store.get_run(str(d["run"]))["id"]).rows(), what == "show")      # type: ignore[index]
            return {}
        if what == "export":
            from ..export import Export
            e = Export(self.aura, self.aura.store.get_run(str(d["run"]))["id"])       # type: ignore[index]
            if not d.get("save"):
                return e.about(bool(d.get("everything")))
            self.saved = e.save(bool(d.get("everything")))
            return {"path": str(self.saved), "name": self.saved.name, "folder": self.saved.parent.name}
        if what == "show_saved":
            if self.saved and self.saved.is_file():
                setup.show_file(str(self.saved))
            return {}
        if what == "find":
            return {"found": [{k: h[k] for k in ("kind", "ref", "title", "part", "at")} | {"bit": " ".join(h["bit"].split())[:240]} for h in self.aura.recall.find(str(d["words"])[:200], most=12)]}
        if what == "show_document":
            setup.show_document(self, str(d["path"]))
            return {}
        if what == "task":
            self.aura.store.set_task(int(d["id"]), str(d["status"]))
            return {}
        got = setup.do(self, what, d)
        return {"error": "unknown"} if got is None else got


def handler(app: App) -> type[http.server.BaseHTTPRequestHandler]:
    pages = {at: resources.files("aura").joinpath(f).read_text(encoding="utf-8") for at, f in (("/", "app/index.html"), ("/bubble", "bubble/page.html"))}

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _ok(self) -> bool:
            """This computer's own address, and the secret: against other sites and against names that lead here."""
            return self._here() and secrets.compare_digest((self.headers.get("X-Aura") or "").encode(), app.secret.encode())

        def _here(self) -> bool:
            return (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")

        def _send(self, code: int, data: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:")
            try:
                self.end_headers()
                self.wfile.write(data)
            except ConnectionError:                  # the page was closed or reloaded meanwhile
                self.close_connection = True

        def _json(self, d: Any, code: int = 200) -> None:
            self._send(code, json.dumps(d, default=str).encode(), "application/json")

        def do_GET(self) -> None:
            u = urlsplit(self.path)
            q = parse_qs(u.query)
            if u.path in pages and self._here():       # an empty page: the secret is after the #, which browsers don't send
                return self._send(200, pages[u.path].encode(), "text/html; charset=utf-8")
            if not self._ok():
                return self._json({"error": "no"}, 403)
            if u.path == "/api/state":
                return self._json(app.state())
            if u.path == "/api/bubble":
                mark = app.window.wait(q.get("at", [""])[0], 20)
                return self._json({**view(app), "mark": mark})
            if u.path == "/api/window":
                mark = app.window.wait(q.get("at", [""])[0], 20)
                rid = q.get("run", [""])[0]
                try:
                    j = app.job(rid) if rid else None
                except KeyError:
                    j = None
                return self._json({**app.state(), "job": j, "mark": mark})
            if u.path == "/api/events":
                return self._json(app.window.since(int(q.get("since", ["0"])[0]), 20))
            if u.path == "/api/run":
                row = app.aura.store.get_run(q.get("id", [""])[0])
                if row is None:
                    return self._json({"error": "no such run"}, 404)
                rows = [slim(r) for r in Trace(app.aura.cfg.home / "runs" / row["id"]).rows() if r["kind"] not in ("turn", "doing")]
                return self._json({"run": row, "rows": rows})
            self._json({"error": "no such page"}, 404)

        def do_POST(self) -> None:
            size = int(self.headers.get("Content-Length") or 0)
            if self.path == "/api/give":
                if not self._ok():
                    self.close_connection = True
                    return self._json({"error": "no"}, 403)
                try:
                    return self._json(app.keep(unquote(self.headers.get("X-Name") or "file"), size, self.rfile))
                except (ValueError, OSError) as e:
                    self.close_connection = True
                    return self._json({"error": str(e)}, 400)
            body = self.rfile.read(min(size, 2_000_000))
            if not self._ok():
                return self._json({"error": "no"}, 403)
            try:
                self._json(app.do(self.path.removeprefix("/api/"), json.loads(body or b"{}")))
            except (ModelError, KeyError, ValueError, ToolError) as e:
                self._json({"error": str(e.args[0] if e.args else e), "kind": getattr(e, "kind", "")}, 400)

        def log_message(self, *a: Any) -> None:
            pass
    return H


def start(app: App, port: int = 0) -> http.server.ThreadingHTTPServer:
    srv = LocalServer(("127.0.0.1", port), handler(app))
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="aura-window", daemon=True).start()
    return srv


def serve(cfg: Config, port: int = 0, open_it: bool = True) -> int:
    app = App(cfg)
    srv = start(app, port)
    url = f"http://127.0.0.1:{srv.server_port}/#{app.secret}"
    print(f"Aura's window: {url}\nKeep this address to yourself. Ctrl+C here closes Aura.")
    if open_it:
        webbrowser.open(url)
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\nClosing...")
    finally:
        app.close()
        srv.shutdown()
    return 0
