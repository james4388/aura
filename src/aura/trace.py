"""The record of a run: every step as it happened, one JSON line each.

This is the ground truth. Lessons and scripts are built from it and can be
rebuilt; nothing ever edits it. Pictures sit beside it as files.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from .models import Call, Image, Result, Turn

_SECRET = re.compile(r"(sk-[A-Za-z0-9_\-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|xox[baprs]-[A-Za-z0-9\-]{10,}|"
                     r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----)", re.S)


def redact(text: str) -> str:
    return _SECRET.sub("[secret removed]", text)


def new_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:5]


class Trace:
    def __init__(self, folder: Path, listener: Callable[[str, dict[str, Any]], None] | None = None) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.path = folder / "trace.jsonl"
        self._lock = threading.Lock()
        self._listener = listener
        self.count = sum(1 for _ in self.path.open(encoding="utf-8")) if self.path.exists() else 0

    @property
    def run_id(self) -> str:
        return self.folder.name

    def add(self, kind: str, **data: Any) -> dict[str, Any]:
        with self._lock:
            self.count += 1
            row = {"n": self.count, "t": round(time.time(), 3), "kind": kind, **data}
            line = redact(json.dumps(row, ensure_ascii=False, default=str))
            with self.path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        if self._listener:
            self._listener(self.run_id, json.loads(line))
        return row

    def tell(self, kind: str, **data: Any) -> None:
        """Something for whoever is watching right now. It isn't part of the record."""
        if self._listener:
            self._listener(self.run_id, json.loads(redact(json.dumps({"n": self.count, "t": round(time.time(), 3), "kind": kind, **data}, ensure_ascii=False, default=str))))

    def save_image(self, im: Image) -> str:
        name = f"shot-{uuid.uuid4().hex[:8]}.{'jpg' if 'jpeg' in im.mime else 'png'}"
        (self.folder / name).write_bytes(im.data)
        return name

    def rows(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue                 # the last line of a run that was killed mid-write
        return out

    # -- turns, for picking a run up again ----------------------------------------

    def add_turn(self, t: Turn) -> None:
        self.add("turn", role=t.role, text=t.text, images=[self.save_image(i) for i in t.images],
                 calls=[vars(c) for c in t.calls],
                 results=[{"call_id": r.call_id, "text": r.text, "ok": r.ok,
                           "images": [self.save_image(i) for i in r.images]} for r in t.results],
                 raw=t.raw, raw_kind=t.raw_kind)

    def _image(self, name: str) -> Image:
        return Image((self.folder / name).read_bytes(), "image/jpeg" if name.endswith("jpg") else "image/png")

    def turns(self) -> list[Turn]:
        """The current conversation: everything since the last fresh start."""
        out: list[Turn] = []
        for r in self.rows():
            if r["kind"] == "fresh_start":
                out = []
            elif r["kind"] == "turn":
                out.append(Turn(r["role"], r["text"], [self._image(i) for i in r["images"]],
                                [Call(**c) for c in r["calls"]],
                                [Result(x["call_id"], x["text"], x["ok"], [self._image(i) for i in x["images"]])
                                 for x in r["results"]], r["raw"], r["raw_kind"]))
        return out
