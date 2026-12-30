"""Telling a real gain from luck.

Each pair runs the same job twice, with and without one lesson. Pairs that end
the same say nothing about the lesson; only pairs that differ do. If the lesson
is useless, a differing pair is a coin flip. The evidence value below measures
how badly the results fit that coin:

    evidence = average over p from 1/2 to 1 of (2p)^wins * (2(1-p))^losses

It has one property that matters here: for a useless lesson, the chance that it
*ever* reaches 20 is at most 1 in 20, however often you look and whenever you
stop. So the lab can check after every pair and stop as soon as it knows,
without fooling itself. (An ordinary p-value checked over and over can't do
that.) Seven wins and no losses is enough; ten to two is too.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

KEEP = 20.0      # a useless lesson gets here at most 1 time in 20
DROP = 5.0       # being quick to drop costs little: a harmless lesson goes at most 1 time in 5
_GRID = 400


@lru_cache(maxsize=None)
def evidence(wins: int, losses: int) -> float:
    """How strongly the pairs say "better than a coin". 1 means nothing either way."""
    total = 0.0
    for k in range(_GRID):
        p = 0.5 + 0.5 * (k + 0.5) / _GRID
        total += (2 * p) ** wins * (2 * (1 - p)) ** losses
    return total / _GRID


@dataclass
class Tally:
    """The pairs of one trial so far."""

    wins: int = 0            # right only with it
    losses: int = 0          # right only without it
    both: int = 0
    neither: int = 0
    cheaper: int = 0         # both right, and clearly less work with it
    dearer: int = 0
    pairs: list[tuple[bool, bool]] = field(default_factory=list)

    def add(self, with_ok: bool, without_ok: bool, with_work: float = 0, without_work: float = 0) -> None:
        self.pairs.append((with_ok, without_ok))
        if with_ok and without_ok:
            self.both += 1
            if with_work and without_work:
                self.cheaper += with_work < 0.9 * without_work
                self.dearer += without_work < 0.9 * with_work
        elif with_ok:
            self.wins += 1
        elif without_ok:
            self.losses += 1
        else:
            self.neither += 1

    @property
    def n(self) -> int:
        return len(self.pairs)

    @property
    def good(self) -> float:
        """Evidence that it helps: getting jobs right counts for three quarters, less work for a quarter.
        An average of such values keeps the 1 in 20 promise."""
        return 0.75 * evidence(self.wins, self.losses) + 0.25 * evidence(self.cheaper, self.dearer)

    @property
    def bad(self) -> float:
        return 0.75 * evidence(self.losses, self.wins) + 0.25 * evidence(self.dearer, self.cheaper)

    def verdict(self) -> str:
        """kept, dropped, or "" while it can't be told."""
        if self.good >= KEEP and self.wins >= self.losses:
            return "kept"
        if self.bad >= DROP and self.losses >= self.wins:
            return "dropped"
        return ""

    def words(self) -> str:
        with_, without = sum(a for a, _ in self.pairs), sum(b for _, b in self.pairs)
        out = f"right in {with_} of {self.n} jobs with it and {without} of {self.n} without"
        if self.cheaper or self.dearer:
            out += f"; when both were right it took less work {self.cheaper} times and more {self.dearer} times"
        return out


def interval(ok: int, n: int) -> tuple[float, float]:
    """A 95% range for a success rate (Wilson)."""
    if not n:
        return 0.0, 1.0
    z, p = 1.96, ok / n
    mid, half = (p + z * z / (2 * n)) / (1 + z * z / n), z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5 / (1 + z * z / n)
    return max(0.0, mid - half), min(1.0, mid + half)
