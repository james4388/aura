"""A spending limit that holds, however many jobs share it.

Before a call, the most it could cost is set aside. If that doesn't fit under
the limit, the answer's length is cut to what fits, and when nothing useful
fits the call isn't made. Afterwards the real cost takes its place.
"""

from __future__ import annotations

import copy
import json
import threading
from typing import Any

from .base import ModelError, Reply, ToolSpec, Turn, rough_tokens

SHORTEST = 1500      # an answer cut shorter than this helps nobody


class Meter:
    def __init__(self, limit: float) -> None:
        self.limit, self.spent, self._held = limit, 0.0, 0.0      # limit 0 = none
        self.full = False                                         # a call was turned away
        self._lock = threading.Lock()

    @property
    def left(self) -> float:
        return self.limit - self.spent - self._held if self.limit else float("inf")

    def hold(self, reading: float, per_token: float, want: int) -> tuple[int, float]:
        """Set money aside for one call. Gives the answer length it can afford, and how much is held."""
        with self._lock:
            if not self.limit or not (reading or per_token):
                return want, 0.0
            fits = int((self.left - reading) / per_token) if per_token else want
            if self.left < reading or fits < min(SHORTEST, want):
                self.full = True
                raise ModelError(f"the spending limit of ${self.limit:.2f} is reached (${self.spent:.2f} spent)", "limit")
            n = min(want, fits)
            held = reading + n * per_token
            self._held += held
            return n, held

    def settle(self, held: float, cost: float) -> None:
        with self._lock:
            self._held -= held
            self.spent += cost


class Metered:
    """A model whose calls count against a meter. Otherwise the same model."""

    def __init__(self, inner: Any, meter: Meter) -> None:
        self.inner, self.meter = inner, meter

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name == "inner":       # while it is being copied there is no inner one yet
            raise AttributeError(name)
        return getattr(self.inner, name)

    def complete(self, system: str, turns: list[Turn], tools: list[ToolSpec]) -> Reply:
        pin, pout = getattr(self.inner, "price", (0.0, 0.0))
        want = int(getattr(self.inner, "max_output", 0) or 32_000)
        # twice the quick estimate, at the dearest rate for reading: a guess here must never be too low
        size = 2 * (rough_tokens(system, turns) + sum(len(json.dumps([t.name, t.description, t.schema])) for t in tools) // 4) + 500
        n, held = self.meter.hold(size * pin * 1.25 * 1.25 / 1e6, pout * 1.25 / 1e6, want)
        model = self.inner
        if n < want:
            model = copy.copy(self.inner)
            model.max_output = n
        try:
            reply = model.complete(system, turns, tools)
        except ModelError as e:
            # turned away before any work was done: free. Anything else may have been charged, so it counts in full
            self.meter.settle(held, 0.0 if e.kind in ("auth", "not_found", "rate", "bad_request", "too_long") else held)
            raise
        except BaseException:
            self.meter.settle(held, held)
            raise
        self.meter.settle(held, reply.usage.cost)
        return reply


__all__ = ["Meter", "Metered"]
