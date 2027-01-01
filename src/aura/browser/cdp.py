"""A small client for the protocol Chrome's own developer tools use."""

from __future__ import annotations

import itertools
import json
import queue
import threading
import time
from typing import Any, Callable

from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.sync.client import connect


class CDPError(RuntimeError):
    pass


class CDP:
    def __init__(self, url: str, wait: float = 15) -> None:
        self._ws = connect(url, max_size=None, open_timeout=wait, proxy=None, compression=None).__enter__()
        self.url = url
        self._ids = itertools.count(1)
        self._wait: dict[int, "queue.Queue[dict[str, Any]]"] = {}
        self._on: list[Callable[[str, dict[str, Any], str], None]] = []
        self._late: dict[int, Callable[[dict[str, Any]], None]] = {}       # what to do with an answer nobody waits for any more
        self._answers = threading.Lock()             # an answer goes to who waits for it or to ``_late``, never in between
        self._send_lock = threading.Lock()
        self.closed = False
        self._events: "queue.Queue[tuple[Any, dict[str, Any], str] | None]" = queue.Queue()
        threading.Thread(target=self._read, name="aura-cdp", daemon=True).start()
        threading.Thread(target=self._dispatch, name="aura-cdp-events", daemon=True).start()

    def listen(self, fn: Callable[[str, dict[str, Any], str], None]) -> None:
        self._on.append(fn)

    def _read(self) -> None:
        try:
            for raw in self._ws:
                m = json.loads(raw)
                if "id" in m:
                    with self._answers:
                        if (q := self._wait.get(m["id"])):
                            q.put(m)
                        elif (fn := self._late.pop(m["id"], None)) and "result" in m:
                            self._events.put((fn, m["result"], ""))
                else:
                    self._events.put((m["method"], m.get("params", {}), m.get("sessionId", "")))
        except (ConnectionClosed, OSError, ValueError):
            pass
        self.closed = True
        self._events.put(None)
        for q in list(self._wait.values()):
            q.put({"error": {"message": "the browser was closed"}})

    def _dispatch(self) -> None:
        """Handlers may make calls of their own, so they run off the reading thread."""
        while (e := self._events.get()) is not None:
            for fn in [lambda *e: e[0](e[1])] if callable(e[0]) else list(self._on):
                try:
                    fn(*e)
                except CDPError:
                    pass

    def call(self, method: str, params: dict[str, Any] | None = None, session: str = "", timeout: float = 30,
             until: Callable[[], Any] | None = None, late: Callable[[dict[str, Any]], None] | None = None) -> dict[str, Any]:
        """Ask and wait for the answer. ``until`` gives up waiting early once it is true:
        a click that opens a question box isn't answered before the box is. ``late`` gets an answer that comes after all."""
        if self.closed:
            raise CDPError("the browser was closed")
        n = next(self._ids)
        q: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self._wait[n] = q
        m: dict[str, Any] = {"id": n, "method": method, "params": params or {}}
        if session:
            m["sessionId"] = session
        try:
            with self._send_lock:
                self._ws.send(json.dumps(m))
            if until is None:
                got = q.get(timeout=timeout)
            else:
                end = time.monotonic() + timeout
                while True:
                    try:
                        got = q.get(timeout=0.02)
                        break
                    except queue.Empty:
                        if until():
                            return {}
                        if time.monotonic() > end:
                            raise
        except queue.Empty:
            if late is not None:
                with self._answers:
                    if q.empty():
                        self._late[n] = late
                        self._wait.pop(n, None)
                    elif "result" in (got := q.get()):       # it came in that very moment
                        return got["result"]
            raise CDPError(f"the browser didn't answer {method} within {timeout:.0f} s") from None
        except (ConnectionClosed, OSError) as e:
            raise CDPError("the browser was closed") from e
        finally:
            self._wait.pop(n, None)
        if "error" in got:
            raise CDPError(got["error"].get("message", "unknown browser error"))
        return got.get("result", {})

    def tell(self, method: str) -> None:
        """Something that gets no answer."""
        with self._send_lock:
            self._ws.send(json.dumps({"method": method}))

    def close(self) -> None:
        self.closed = True
        try:
            self._ws.close()
        except (ConnectionClosed, OSError):
            pass
