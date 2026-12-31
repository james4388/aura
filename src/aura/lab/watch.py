"""A line that says what is being done and for how long, so that a slow model doesn't look like a stuck one."""

from __future__ import annotations

import shutil
import signal
import sys
import threading
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Iterator

if TYPE_CHECKING:
    from .run import Lab

LONG = 60.0         # seconds after which a wait for the model is compared with its longest so far


def span(seconds: float) -> str:
    s = int(seconds)
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02} s" if s < 3600 else f"{s // 3600} h {s % 3600 // 60:02} min"


class Watch:
    """In a terminal, one line at the bottom that is kept up to date. Anywhere else, a line a minute while nothing else is said."""

    def __init__(self, out: Any = None, every: float = 1.0, quiet: float = 60.0) -> None:
        self.out = out or sys.stdout
        self.live = bool(getattr(self.out, "isatty", lambda: False)())
        self.every, self.quiet = every if self.live else min(quiet, 5.0), quiet
        self._lock = threading.RLock()
        self._shown, self._last = False, time.monotonic()

    def say(self, text: str) -> None:
        with self._lock:
            self._clear()
            print(text, file=self.out, flush=True)
            self._last = time.monotonic()

    def _clear(self) -> None:
        if self._shown:
            self.out.write("\r\x1b[K")
            self._shown = False

    def line(self, lab: "Lab") -> str:
        now, said = time.monotonic(), []
        for note, run, since in list(lab.now.values()):
            began = run.waiting                  # read once: the answer may come at any moment
            wait = now - began if began else 0.0
            longest = max(lab.longest, run.longest)
            said.append(f"{note}: {span(now - since)}, step {run.steps + 1}" + (f", waiting {span(wait)} for the model" if wait >= 2 else "")
                        + (f" (its longest answer so far took {span(longest)})" if wait >= LONG and longest else ""))
        left = lab.left if not lab.until else min(lab.left, max(0.0, lab.until - now)) if lab.left else 0.0
        return "; ".join(said) + (f". About {max(1, round(left / 60))} min to go" if left and said else "")

    def _show(self, lab: "Lab") -> None:
        with self._lock:
            text = self.line(lab)
            if self.live:
                self._clear()
                if text:
                    self.out.write(f"  ... {text}"[:max(shutil.get_terminal_size().columns - 1, 20)])
                    self._shown = True
                self.out.flush()
            elif text and time.monotonic() - self._last >= self.quiet:
                self.say(f"  ... {text}")

    @contextmanager
    def over(self, lab: "Lab") -> Iterator[None]:
        """Watch the lab while it works. The first Ctrl+C ends what is running and lets the lab finish tidily; a second one doesn't wait."""
        done = threading.Event()

        def tick() -> None:
            while not done.wait(self.every):
                self._show(lab)

        def stop(*_: Any) -> None:
            if lab.stopping:
                raise KeyboardInterrupt
            lab.stopping = True

            def tell() -> None:                  # not in here: a print or a lock may be half done
                lab.stop()
                self.say("  Stopping. What is done is kept. (Ctrl+C again to end without tidying up.)")
            threading.Thread(target=tell, daemon=True).start()

        mine = threading.current_thread() is threading.main_thread()
        before = signal.signal(signal.SIGINT, stop) if mine else None
        t = threading.Thread(target=tick, name="aura-watch", daemon=True)
        t.start()
        try:
            yield
        finally:
            done.set()
            t.join(timeout=5)
            with self._lock:
                self._clear()
                self.out.flush()
            if mine:
                signal.signal(signal.SIGINT, before or signal.default_int_handler)


__all__ = ["Watch", "span"]
