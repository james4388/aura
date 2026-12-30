"""Tool add-ons that speak MCP (Model Context Protocol), run as programs on this computer.

    [mcp.notes]
    command = ["npx", "-y", "some-mcp-server"]
    env = { SOME_SETTING = "value" }     # only what you list is passed on, plus PATH and HOME

Everything an add-on answers is treated as outside text. A tool it calls
read-only runs freely; any other asks first.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import re
import shutil
import subprocess
import threading
from typing import TYPE_CHECKING, Any

from ..gate import ADDON
from ..models import Image
from .base import Out, Tool, ToolError

if TYPE_CHECKING:
    from ..loop import Run

PROTOCOL = "2025-06-18"


class Server:
    def __init__(self, name: str, spec: dict[str, Any], timeout: float = 60) -> None:
        self.name, self.timeout = name, timeout
        self.tools: list[Tool] = []
        self.problem = ""
        self._id = 0
        self._wait: dict[int, "queue.Queue[dict[str, Any]]"] = {}
        self._lock = threading.Lock()
        argv = spec.get("command") or []
        argv = [argv] if isinstance(argv, str) else [str(a) for a in argv]
        argv += [str(a) for a in spec.get("args", [])]
        env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "TEMP", "TMP", "LANG", "PATHEXT", "COMSPEC")}
        env.update({k: str(v) for k, v in spec.get("env", {}).items()})
        try:
            exe = shutil.which(argv[0]) or argv[0]
            self.p = subprocess.Popen([exe, *argv[1:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, IndexError) as e:
            self.p, self.problem = None, f"couldn't start: {e}"
            return
        threading.Thread(target=self._read, name=f"mcp-{name}", daemon=True).start()
        try:
            self._call("initialize", {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "aura", "version": "0.1"}})
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            cursor: str | None = None
            while True:
                got = self._call("tools/list", {"cursor": cursor} if cursor else {})
                self.tools += [self._tool(t) for t in got.get("tools", [])]
                cursor = got.get("nextCursor")
                if not cursor:
                    break
        except ToolError as e:
            self.problem = str(e)
            self.close()

    def _read(self) -> None:
        for line in self.p.stdout:
            try:
                m = json.loads(line)
            except ValueError:
                continue
            if "method" in m and "id" in m:            # it asks us something; we offer nothing
                self._send({"jsonrpc": "2.0", "id": m["id"], "error": {"code": -32601, "message": "not supported"}})
            elif m.get("id") in self._wait:
                self._wait[m["id"]].put(m)
        for q in list(self._wait.values()):
            q.put({"error": {"message": f"the add-on {self.name} stopped"}})

    def _send(self, m: dict[str, Any]) -> None:
        try:
            with self._lock:
                self.p.stdin.write(json.dumps(m).encode() + b"\n")
                self.p.stdin.flush()
        except (OSError, ValueError) as e:
            raise ToolError(f"the add-on {self.name} is not running ({e})") from None

    def _call(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._id += 1
            n = self._id
        q: "queue.Queue[dict[str, Any]]" = queue.Queue()
        self._wait[n] = q
        try:
            self._send({"jsonrpc": "2.0", "id": n, "method": method, "params": params})
            m = q.get(timeout=self.timeout)
        except queue.Empty:
            raise ToolError(f"the add-on {self.name} didn't answer within {self.timeout:.0f} s") from None
        finally:
            self._wait.pop(n, None)
        if "error" in m:
            raise ToolError(f"{self.name}: {m['error'].get('message', m['error'])}")
        return m.get("result") or {}

    def _tool(self, t: dict[str, Any]) -> Tool:
        real, notes = t["name"], t.get("annotations") or {}
        reads = notes.get("readOnlyHint") is True
        name = re.sub(r"[^A-Za-z0-9_-]", "_", f"mcp_{self.name}_{real}")[:64]
        schema = t.get("inputSchema") or {}

        def fn(run: "Run", **args: Any) -> Out:
            r = self._call("tools/call", {"name": real, "arguments": args})
            text, pics = [], []
            for c in r.get("content", []):
                if c.get("type") == "text":
                    text.append(c.get("text", ""))
                elif c.get("type") == "image":
                    pics.append(Image(base64.b64decode(c["data"]), c.get("mimeType", "image/png")))
                elif c.get("type") == "resource":
                    text.append(str((c.get("resource") or {}).get("text", "")))
            if not text and r.get("structuredContent") is not None:
                text.append(json.dumps(r["structuredContent"], ensure_ascii=False))
            body = run.outside(f"add-on {self.name}", "\n".join(text) or "(nothing)")
            if r.get("isError"):
                raise ToolError(body)
            return Out(body, pics)

        def risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
            return f"Use {self.name}: {real}", set() if reads else {ADDON}, json.dumps(a, indent=1, ensure_ascii=False)

        return Tool(name, (t.get("description") or real)[:1000], schema.get("properties", {}), fn, list(schema.get("required", [])), reads=reads, risk=risk)

    def close(self) -> None:
        if self.p is not None and self.p.poll() is None:
            self.p.terminate()


def connect_all(specs: dict[str, dict[str, Any]]) -> list[Server]:
    return [Server(name, spec) for name, spec in specs.items() if spec.get("enabled", True)]
