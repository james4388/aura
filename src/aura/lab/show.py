"""A page on which the person can watch a test run: a live picture of Aura's browser, each step, and how far the run is.

It only listens. The picture comes over a line of its own to the browser without a window in which the web jobs are done, so
nothing comes to the front, no click of the person's can get into a job, and the model is never told that someone watches.
"""

from __future__ import annotations

import http.server
import json
import secrets
import threading
import time
import webbrowser
from importlib import resources
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import parse_qs, urlsplit

from websockets.exceptions import WebSocketException

from ..app.now import Now, steps
from ..browser.cdp import CDP, CDPError
from ..local_server import LocalServer
from ..tools.base import clip

if TYPE_CHECKING:
    from ..agent import Aura
    from .jobs import Job
    from .run import Lab, Result

GAP = 0.12              # seconds between two pictures of something that keeps moving, at least, so that watching it costs little
PICTURES = 60           # of so many finished jobs the last picture is kept
#: The rows that change nothing anyone sees.
QUIET = ("turn", "doing")


def _shown(row: dict[str, Any]) -> dict[str, Any]:
    """What a step was made of and what came of it: a command and its output, a file and what went in."""
    a = row.get("args") or {}
    said = [str(v) if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str) for v in a.values() if v not in (None, "", [], {})]
    return {"with": clip("\n".join(said), 2500), "got": clip(str(row.get("denied") or row.get("result") or ""), 2500), "ok": bool(row.get("ok"))}


class Camera(threading.Thread):
    """Pictures of the tab a job works in, over a connection of its own. It asks nothing of the page and presses nothing."""

    def __init__(self, seat: "Seat", mini: "Aura", run: str) -> None:
        super().__init__(name="aura-camera", daemon=True)
        self.seat, self.mini, self.run_id = seat, mini, run
        self.off = threading.Event()
        self.cdp: CDP | None = None
        self.at = self.session = ""                  # the tab it looks at now
        self.seen, self.many, self.behind = 0.0, 0, False      # when the last picture came, how many came close together, and whether one may have been left out

    def _tab(self) -> tuple[str, str]:
        """Where the browser listens, and the tab in use: the job's own, or a helper's while it has none."""
        b = self.mini._browser
        if b is None or b._cdp is None or b._cdp.closed:
            return "", ""
        pages = dict(b.pages)
        for tabs in [pages.get(self.run_id) or [], *pages.values()]:
            if (p := next((p for p in reversed(list(tabs)) if not p.gone), None)) is not None:
                return b._cdp.url, p.target
        return "", ""

    def run(self) -> None:
        while not self.off.wait(0.1):
            try:
                url, tab = self._tab()
                if self.behind and self.cdp is not None and time.monotonic() - self.seen > 3 * GAP:
                    self.behind = False              # it stopped moving: start over, which brings a picture of how it is now
                    self.cdp.call("Page.stopScreencast", session=self.session, timeout=5)
                    self._roll()
                if not tab or tab == self.at and self.cdp is not None and not self.cdp.closed:
                    continue
                if self.cdp is None or self.cdp.closed or self.cdp.url != url:
                    self.cdp = CDP(url, 5)
                    self.cdp.listen(self._event)
                elif self.session:
                    self._leave()
                self.session = self.cdp.call("Target.attachToTarget", {"targetId": tab, "flatten": True}, timeout=5)["sessionId"]
                self.at = tab
                self.cdp.call("Page.enable", session=self.session, timeout=5)
                self._roll()
            except (CDPError, OSError, TimeoutError, WebSocketException, RuntimeError, KeyError):
                self.at = self.session = ""          # the browser closed, or the tab did: look again
        if self.cdp is not None:
            self.cdp.close()

    def _roll(self) -> None:
        assert self.cdp is not None
        self.cdp.call("Page.startScreencast", {"format": "jpeg", "quality": 60, "maxWidth": 1280, "maxHeight": 860}, self.session, timeout=5)

    def _leave(self) -> None:
        assert self.cdp is not None
        try:
            self.cdp.call("Target.detachFromTarget", {"sessionId": self.session}, timeout=5)
        except CDPError:
            pass

    def _event(self, method: str, p: dict[str, Any], session: str) -> None:
        if method != "Page.screencastFrame" or session != self.session or self.cdp is None:
            return
        m = p.get("metadata") or {}
        self.seat.picture(p["data"], m.get("deviceWidth") or 0, m.get("deviceHeight") or 0)
        now = time.monotonic()
        self.many, self.seen = self.many + 1 if now - self.seen < GAP else 0, now
        if self.many > 8:                            # Chrome leaves out what comes before the last picture is acknowledged
            self.behind = True
            self.off.wait(GAP)
        self.cdp.call("Page.screencastFrameAck", {"sessionId": p["sessionId"]}, session, timeout=5)


class Seat:
    """One job, as it is shown."""

    def __init__(self, show: "Show", key: int, job: "Job", note: str, alone: bool) -> None:
        self.show, self.key, self.job, self.note, self.alone = show, key, job, note, alone
        self.began, self.goal, self.run_id = time.time(), "", ""
        self.run: Any = None
        self.rows: list[dict[str, Any]] = []
        self.now = Now()
        self.last: list[dict[str, Any]] = []         # the newest steps, with what they were made of
        self.pic, self.size, self.pics = "", (0, 0), 0
        self.spot: tuple[float, float, int] | None = None
        self.camera: Camera | None = None
        self.screen = False                          # its pictures are of a whole desktop

    def take(self, mini: "Aura", run: Any) -> None:
        """The job's world is there, and its run is about to start."""
        self.run, self.goal, self.run_id = run, run.goal, run.id
        if self.job.kind == "browser":
            mini.browser.show = self._point
            self.camera = Camera(self, mini, run.id)
            self.camera.start()
        elif (film := getattr(mini.elsewhere, "film", None)) is not None:          # a desktop somewhere else, which has a picture of its own
            self.screen = True
            threading.Thread(target=self._film, args=(film, run), name="aura-camera", daemon=True).start()
        self.show.changed()

    def _film(self, film: Any, run: Any) -> None:
        try:
            with film() as shot:
                while self.show.live.get(self.key) is self and not run.stop_event.wait(0.4):
                    self.picture(*shot())
        except Exception:  # noqa: BLE001 - the desktop went away
            pass

    def hear(self, rid: str, row: dict[str, Any]) -> None:
        try:
            self._hear(rid, row)
        except Exception:  # noqa: BLE001 - whoever watches must not be able to break a job
            pass

    def _hear(self, rid: str, row: dict[str, Any]) -> None:
        self.now.see(self.run if rid == self.run_id else None, rid, row)
        if rid == self.run_id and row["kind"] not in ("now", *QUIET):
            self.rows.append({k: v for k, v in row.items() if k != "result"})
            if row["kind"] == "tool" and row["tool"] not in ("add_tasks", "set_task"):
                one = steps([{**row, "target": row.get("target")}])
                self.last = [*self.last[-2:], {**_shown(row), "line": one[0]["line"] if one else row["tool"], "kind": one[0]["kind"] if one else "think"}]
        if row["kind"] not in QUIET:
            self.show.changed()

    def _point(self, page: Any, x: float | None = None, y: float | None = None) -> None:
        if x is not None and y is not None:
            self.spot = (x, y, (self.spot[2] if self.spot else 0) + 1)
            self.show.changed()

    def picture(self, data: str, w: int, h: int) -> None:
        self.pic, self.size, self.pics = data, (w, h), self.pics + 1
        self.show.seen()

    def view(self) -> dict[str, Any]:
        at = dict(self.now.at)
        mine = at.get(self.run_id) or {"line": "", "kind": "think", "busy": False, "since": self.began}
        return {"key": self.key, "job": self.job.name, "note": self.note, "kind": "browser" if self.screen else self.job.kind, "alone": self.alone, "goal": self.goal, "began": self.began, "ready": bool(self.run_id),
                "line": mine["line"], "icon": mine["kind"], "busy": mine["busy"], "since": mine["since"],
                "helpers": [n["line"] for rid, n in at.items() if rid != self.run_id and n["line"]], "steps": steps(self.rows), "last": self.last, "spot": self.spot}

    def end(self, r: "Result | None") -> None:
        if self.camera is not None:
            self.camera.off.set()
        try:
            self.show.ended(self, r)
        except Exception:  # noqa: BLE001 - the same
            pass


class Show:
    """Everything the page shows, and the small server behind it, which only this computer can reach and which takes no orders."""

    def __init__(self, title: str) -> None:
        self.title, self.secret = title, secrets.token_urlsafe(24)
        self.live: dict[int, Seat] = {}
        self.past: list[dict[str, Any]] = []
        self.pictures: dict[int, dict[str, Any]] = {}
        self.part: dict[str, Any] = {"name": "Getting ready", "of": 0}
        self.says = ""                               # a question that waits in the Terminal, or how it ended
        self.over = False
        self.lab: Lab | None = None
        self._n = self._mark = self._frames = self._told = 0
        self._lock = threading.Condition(threading.RLock())
        self.srv = LocalServer(("127.0.0.1", 0), _handler(self))
        threading.Thread(target=self.srv.serve_forever, name="aura-show", daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}/#{self.secret}"

    # -- told by the lab -------------------------------------------------------------------------------

    def begin(self, job: "Job", note: str, alone: bool) -> Seat:
        with self._lock:
            self._n += 1
            s = self.live[self._n] = Seat(self, self._n, job, note, alone)
        self.changed()
        return s

    def ended(self, s: Seat, r: "Result | None") -> None:
        with self._lock:
            self.live.pop(s.key, None)
            if r is not None:
                v = s.view()
                self.past.append({**{k: v[k] for k in ("key", "job", "note", "kind", "alone", "goal", "steps", "last")}, "ok": r.ok, "void": r.void, "why": r.broke or r.detail, "fault": r.blame, "count": r.steps,
                                  "seconds": round(r.seconds, 1), "cost": r.cost, "pic": bool(s.pic), "part": self.part["name"]})
                if s.pic:
                    self.pictures[s.key] = {"data": s.pic, "size": s.size, "at": s.pics}
                    for k in list(self.pictures)[:-PICTURES]:
                        del self.pictures[k]
        self.changed()

    def stage(self, name: str, of: int = 0, had: int = 0, right: int = 0, *, alone: bool = False, most: bool = False) -> None:
        """A new part of the run begins: ``of`` runs in all, or at ``most``, with ``had`` of them done on an earlier day."""
        with self._lock:
            self.part, self.says = {"name": name, "of": of, "had": had, "right": right, "alone": alone, "most": most, "from": len(self.past)}, ""
        self.changed()

    def tell(self, text: str) -> None:
        self.says = text
        self.changed()

    def changed(self) -> None:
        with self._lock:
            self._mark += 1
            self._lock.notify_all()

    def seen(self) -> None:
        with self._lock:
            self._frames += 1
            self._lock.notify_all()

    def open(self) -> bool:
        try:
            return webbrowser.open(self.url)
        except (webbrowser.Error, OSError):
            return False

    def close(self, text: str = "") -> None:
        """The run is over. The page gets a moment to fetch the last of it, and keeps what it has."""
        if self.over:
            return
        with self._lock:
            self.over, self.says = True, text or self.says
            heard = self._told > 0
            self.changed()
            if heard:
                self._lock.wait_for(lambda: self._told >= self._mark, timeout=3)
        if heard:
            time.sleep(0.5)                          # and the last pictures
        self.srv.shutdown()
        self.srv.server_close()

    # -- asked by the page -----------------------------------------------------------------------------

    def _until(self, fn: Callable[[], bool], wait: float) -> None:
        with self._lock:
            self._lock.wait_for(fn, timeout=wait)

    def state(self, at: int, past: int, wait: float = 20) -> dict[str, Any]:
        self._until(lambda: self._mark != at, wait)
        with self._lock:
            mark, done = self._mark, self.past[past:]
            lab, p = self.lab, self.part
            mine = [x for x in self.past[p.get("from", 0):] if not x["void"] and x["alone"] == p.get("alone", False)]
            out = {"title": self.title, "part": {**p, "done": p.get("had", 0) + len(mine), "right": p.get("right", 0) + sum(x["ok"] for x in mine)}, "says": self.says, "over": self.over, "now": time.time(),
                   "left": lab.left if lab else 0, "spent": lab.spent if lab else 0, "live": [s.view() for s in self.live.values()], "past": done, "mark": mark}
            self._told = mark
            self._lock.notify_all()
        return out

    def frame(self, key: int, at: int, wait: float = 20) -> dict[str, Any]:
        """The next picture of a job after ``at``, or the last one of a job that is over."""
        s = self.live.get(key)
        if s is not None:
            self._until(lambda: s.pics > at or key not in self.live, wait)
            if s.pics > at:
                return {"data": s.pic, "size": s.size, "at": s.pics}
        return self.pictures.get(key) or {"data": "", "at": at, "over": key not in self.live}


def _handler(show: Show) -> type[http.server.BaseHTTPRequestHandler]:
    page = resources.files("aura").joinpath("lab/show.html").read_text(encoding="utf-8").encode()

    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, code: int, data: bytes, kind: str) -> None:
            self.send_response(code)
            for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY"),
                         ("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:")):
                self.send_header(k, v)
            try:
                self.end_headers()
                self.wfile.write(data)
            except ConnectionError:
                self.close_connection = True

        def do_GET(self) -> None:
            u = urlsplit(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            here = (self.headers.get("Host") or "").rsplit(":", 1)[0] in ("127.0.0.1", "localhost")
            if u.path == "/" and here:               # an empty page: the secret is after the #, which browsers don't send
                return self._send(200, page, "text/html; charset=utf-8")
            if not here or not secrets.compare_digest((self.headers.get("X-Aura") or "").encode(), show.secret.encode()):
                return self._send(403, b"{}", "application/json")
            try:
                got = show.state(int(q.get("at", -1)), int(q.get("past", 0))) if u.path == "/state" else show.frame(int(q.get("key", 0)), int(q.get("at", 0))) if u.path == "/picture" else None
            except ValueError:
                got = None
            self._send(404 if got is None else 200, json.dumps(got, default=str).encode(), "application/json")

        def log_message(self, *a: Any) -> None:
            pass
    return H


__all__ = ["Show"]
