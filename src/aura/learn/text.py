"""Finding what is alike in short texts, with nothing but words. No model, no index to keep in step."""

from __future__ import annotations

import math
import re
from collections import Counter

_STOP = set("a an the of to in on at for and or but with from by as is are was be been it its this that these those i me my you your "
            "we our he she they them do does did done can could should would will just please then than so if when into out up all any "
            "each some not no have has had get make".split())


def words(text: str) -> list[str]:
    out = []
    for w in re.findall(r"\d+(?:[.,:\-/]\d+)+|[^\W_]+", text.lower()):
        if w in _STOP or len(w) == 1 and not w.isdigit():
            continue
        for end in ("ing", "ies", "ed", "es", "s"):
            if len(w) > len(end) + 3 and w.endswith(end) and w.isalpha():
                w = w[: -len(end)] + ("y" if end == "ies" else "")
                break
        out.append(w)
    return out


class Rarity:
    """How telling each word is: one that shows up everywhere says little."""

    def __init__(self, texts: list[str]) -> None:
        self.n = len(texts)
        self.df: Counter[str] = Counter(w for t in texts for w in set(words(t)))

    def weight(self, w: str) -> float:
        return math.log(1 + (self.n + 1) / (1 + max(self.df[w], 1)))     # a word no lesson has says nothing against one


def alike(a: str, b: str, rarity: Rarity | None = None) -> float:
    """0 (nothing shared) to 1 (the same words), rare words counting for more."""
    x, y = set(words(a)), set(words(b))
    if not x or not y:
        return 0.0
    w = rarity.weight if rarity else (lambda _w: 1.0)
    both = sum(w(t) for t in x & y)
    return both / math.sqrt(sum(w(t) for t in x) * sum(w(t) for t in y))
