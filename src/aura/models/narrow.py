"""A model that is treated as if it held less than it does, to see how Aura gets on when there isn't much room."""

from __future__ import annotations

from typing import Any


class Narrow:
    def __init__(self, inner: Any, context: int) -> None:
        self.inner, self.context = inner, min(context, int(inner.context))

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") or name == "inner":       # while it is being copied there is no inner one yet
            raise AttributeError(name)
        return getattr(self.inner, name)

    def complete(self, *a: Any) -> Any:
        return self.inner.complete(*a)
