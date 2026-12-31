"""The one shape every model connection speaks.

A conversation is a list of ``Turn`` objects and is **append-only**: a turn is
never edited or removed once it has been sent. That keeps the provider's
prompt cache warm, and newer Claude models reject a history whose earlier
turns changed. When a conversation gets long, Aura starts a new one from a
written hand-over instead (see ``loop.py``).
"""

from __future__ import annotations

import base64
import copy
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol


@dataclass
class Image:
    """A picture for the model. ``data`` is raw bytes."""

    data: bytes
    mime: str = "image/png"

    def b64(self) -> str:
        return base64.b64encode(self.data).decode("ascii")

    def data_url(self) -> str:
        return f"data:{self.mime};base64,{self.b64()}"


@dataclass
class ToolSpec:
    name: str
    description: str
    schema: dict[str, Any]


@dataclass
class Call:
    """One tool call the model asked for."""

    id: str
    name: str
    args: dict[str, Any]
    error: str = ""   # set when the arguments could not be read as JSON


@dataclass
class Result:
    """What came back from one tool call."""

    call_id: str
    text: str
    ok: bool = True
    images: list[Image] = field(default_factory=list)
    denied: bool = field(default=False, compare=False)      # the person, or a rule, said no


@dataclass
class Usage:
    input: int = 0        # tokens read, cached ones included
    output: int = 0
    cached: int = 0       # of those, read from the provider's cache
    cost: float = 0.0     # US dollars, 0 when the model has no price set
    written: int = 0      # of those, newly put in the cache

    def add(self, other: "Usage") -> None:
        self.input += other.input
        self.output += other.output
        self.cached += other.cached
        self.cost += other.cost
        self.written += other.written

    def dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Turn:
    """One entry of a conversation.

    ``user``: text (and images) from the person or the harness, and/or tool results.
    ``model``: what the model said and which tools it called. ``raw`` holds the
    provider's own blocks (thinking, reasoning items), replayed unchanged to the
    same provider.
    """

    role: str                                   # "user" or "model"
    text: str = ""
    images: list[Image] = field(default_factory=list)
    calls: list[Call] = field(default_factory=list)
    results: list[Result] = field(default_factory=list)
    raw: Any = None
    raw_kind: str = ""                          # which connection wrote ``raw``


@dataclass
class Reply:
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    stop: str = "end"                           # end, tools, length, refusal
    detail: str = ""
    usage: Usage = field(default_factory=Usage)
    raw: Any = None
    raw_kind: str = ""
    served: str = ""                            # the exact model that answered, as the server names it
    retries: int | None = 0                     # calls that failed first; None when it can't be known

    def turn(self) -> Turn:
        return Turn("model", self.text, calls=self.calls, raw=self.raw, raw_kind=self.raw_kind)


class ModelError(RuntimeError):
    """A model call failed. ``kind`` says what to do about it.

    kinds: auth, not_found, rate, server, network, too_long, bad_request, limit
    """

    def __init__(self, message: str, kind: str = "server") -> None:
        super().__init__(message)
        self.kind = kind


class Model(Protocol):
    name: str
    context: int
    vision: bool

    def complete(self, system: str, turns: list[Turn], tools: list[ToolSpec]) -> Reply: ...


def thinking(model: Any, think: bool | None = None, keep: bool | None = None) -> Any:
    """The same model, told whether to think before it answers and whether it gets its thoughts back during a job.
    A model where that can't be set stays as it is."""
    inner = getattr(model, "inner", None)
    if inner is not None:
        other = thinking(inner, think, keep)
        if other is inner:
            return model
        out = copy.copy(model)
        out.inner = other
        return out
    if not (getattr(model, "about", None) or {}).get("thinks"):
        return model
    out = copy.copy(model)
    if think is False:
        out.effort = "none"
    if keep is not None:
        out.keep_thoughts = keep
    return out


def rough_tokens(system: str, turns: list[Turn]) -> int:
    """A quick size estimate: about 4 characters a token, 1,400 tokens a picture."""
    chars, pics = len(system), 0
    for t in turns:
        chars += len(t.text) + sum(len(str(c.args)) + 20 for c in t.calls) + sum(len(r.text) for r in t.results)
        pics += len(t.images) + sum(len(r.images) for r in t.results)
    return chars // 4 + pics * 1400
