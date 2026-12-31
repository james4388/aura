"""Who has the mouse, the keyboard and the person's apps: one job at a time, on this whole computer.

Helpers never get them. A second job that was started beside the first waits its
turn, or works in the background without them. The person can hand them over.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

from .tools.base import ToolError, clip

if TYPE_CHECKING:
    from .loop import Run

HELPER = ("Helpers can't use the mouse, the keyboard or the apps on this computer: only the job you are helping has those. Finish what you can without them, "
          "and say in your answer exactly which step needs an app, so that job can do it.")
BACKGROUND = "This job works in the background, without the mouse, the keyboard or the apps on this computer. Do what you can without them, and say which steps are left."


class Control:
    def __init__(self, folder: Path) -> None:
        self.folder = folder                       # shared by every Aura of this person, so two windows of Terminal can't both drive
        self.holder: "Run | None" = None
        self.waiting: dict[str, str] = {}          # run id -> its job, for the ones that wait
        self._cond = threading.Condition()
        self._told: set[str] = set()
        self._file: IO[bytes] | None = None

    def state(self) -> dict[str, Any]:
        with self._cond:
            h = self.holder
            return {"holder": h.id if h else "", "elsewhere": "" if h else self._elsewhere() if self.waiting else "", "waiting": list(self.waiting)}

    def take(self, run: "Run") -> None:
        """Before every step in an app. Waits until it's this job's turn; refuses a helper."""
        if run.depth:
            raise ToolError(HELPER)
        if run.background:
            raise ToolError(BACKGROUND)
        with self._cond:
            if self.holder is run:
                return
        first = run.id not in self._told          # the first time it hears so soon, and can do its other parts meanwhile
        end = time.monotonic() + (3 if first else 1800)
        try:
            while not self._try(run):
                who = self.holder.goal if self.holder else self._elsewhere()
                if run.id not in self.waiting:
                    self.waiting[run.id] = run.goal
                    run.trace.add("control", state="waits", holder=clip(who, 200))
                if run.stop_event.is_set():
                    raise ToolError("stopped while waiting for the mouse")
                if time.monotonic() > end or not run.inbox.empty():
                    self._told.add(run.id)
                    raise ToolError(f'Another job has the mouse, the keyboard and the apps now: "{clip(who, 160)}". Do your parts that don\'t need them first. '
                                    "When only those are left, call this again and it waits until it's your turn.")
                with self._cond:
                    self._cond.wait(0.25)
        finally:
            self.waiting.pop(run.id, None)
        run.trace.add("control", state="has")

    def check(self, run: "Run") -> None:
        """The same rule for the hands themselves, which can't wait here."""
        if run.depth:
            raise ToolError(HELPER)
        if run.background:
            raise ToolError(BACKGROUND)
        if not self._try(run):
            raise ToolError("the mouse, the keyboard and the apps were just handed to another job. Do your other parts first, then try again")

    def give(self, run: "Run") -> None:
        """The person hands it to this job. The one that had it waits from its next step on."""
        if run.depth or run.background:
            raise ValueError("that job works in the background only")
        with self._cond:
            if self.holder is run:
                return
            if self.holder is None and not self._lock_file():
                raise ValueError("Aura is using the mouse from another window. Stop that job first")
            before, self.holder = self.holder, run
            self._note(run)
            self._cond.notify_all()
        if before is not None:
            before.trace.add("control", state="gave", holder=clip(run.goal, 200))
        run.trace.add("control", state="has")

    def release(self, run: "Run") -> None:
        with self._cond:
            self._told.discard(run.id)
            if self.holder is not run:
                return
            self.holder = None
            self._unlock_file()
            self._cond.notify_all()

    def _try(self, run: "Run") -> bool:
        with self._cond:
            if self.holder is None and self._lock_file():
                self.holder = run
                self._note(run)
            return self.holder is run

    # -- the same, between two Auras that run at once --------------------------------------------

    def _lock_file(self) -> bool:
        if self._file is not None:
            return True
        self.folder.mkdir(parents=True, exist_ok=True)
        f = open(self.folder / "control.lock", "a+b")
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            return False
        self._file = f                              # the system lets go of it by itself when this Aura ends, however it ends
        return True

    def _unlock_file(self) -> None:
        if self._file is not None:
            self._file.close()
            self._file = None

    def _note(self, run: "Run") -> None:
        try:
            (self.folder / "control.json").write_text(json.dumps({"job": clip(run.goal, 200), "at": time.time()}), encoding="utf-8")
        except OSError:
            pass

    def _elsewhere(self) -> str:
        try:
            return str(json.loads((self.folder / "control.json").read_text(encoding="utf-8"))["job"])
        except (OSError, ValueError, KeyError):
            return "a job in another window"
