"""What a tool is, and what every tool can reach."""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from ..models import Image, ToolSpec

if TYPE_CHECKING:
    from ..loop import Run

#: Folders nobody wants to see in a listing.
SKIP = {".git", "node_modules", "__pycache__", ".venv", ".aura-trash"}


class ToolError(Exception):
    """A step that didn't work. The message goes to the model, so it says what to do next."""


@dataclass
class Out:
    """A tool's answer."""

    text: str
    images: list[Image] = field(default_factory=list)
    #: How to find the thing this step touched again on a later run (role, name, nearby label).
    #: Refs change between runs; these don't.
    target: dict[str, Any] | None = None


@dataclass
class Tool:
    name: str
    description: str
    params: dict[str, Any]                       # JSON schema properties
    fn: Callable[..., Any]                       # fn(run, **args) -> str | Out
    required: list[str] = field(default_factory=list)
    #: reads only: may run beside other reads, and is left out of saved scripts
    reads: bool = False
    #: "ui" steps stop the rest of their batch when one fails
    group: str = ""
    #: args -> (what it will do, risks, details)
    risk: Callable[["Run", dict[str, Any]], tuple[str, set[str], str]] | None = None

    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, {
            "type": "object", "properties": self.params, "required": self.required, "additionalProperties": False})


S, I, B = {"type": "string"}, {"type": "integer"}, {"type": "boolean"}


def s(text: str, **kw: Any) -> dict[str, Any]:
    return {"type": "string", "description": text, **kw}


def i(text: str) -> dict[str, Any]:
    return {"type": "integer", "description": text}


def b(text: str) -> dict[str, Any]:
    return {"type": "boolean", "description": text}


_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "array": list, "object": dict}


def fix_args(tool: Tool, args: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Check arguments against the schema, forgiving the slips small models make ("5" for 5)."""
    out: dict[str, Any] = {}
    for k, v in args.items():
        p = tool.params.get(k)
        if p is None:
            return args, f"{tool.name} has no argument {k!r}. It takes: {', '.join(tool.params) or 'nothing'}"
        if v is None:
            continue
        want = p.get("type")
        if want in ("integer", "number") and isinstance(v, str):
            try:
                v = int(v) if want == "integer" else float(v)
            except ValueError:
                pass
        elif want == "integer" and isinstance(v, float) and v.is_integer():
            v = int(v)
        elif want == "boolean" and isinstance(v, str) and v.lower() in ("true", "false"):
            v = v.lower() == "true"
        elif want == "string" and isinstance(v, (int, float)) and not isinstance(v, bool):
            v = str(v)
        elif want == "array" and isinstance(v, (str, dict)):
            try:
                v = json.loads(v) if isinstance(v, str) and v.lstrip().startswith("[") else [v]
            except ValueError:
                v = [v]
        if want and (not isinstance(v, _TYPES[want]) or (want in ("integer", "number") and isinstance(v, bool))):
            return args, f"{k!r} must be {want}, not {type(v).__name__}"
        if "enum" in p and v not in p["enum"]:
            return args, f"{k!r} must be one of: {', '.join(map(str, p['enum']))}"
        out[k] = v
    missing = [r for r in tool.required if r not in out]
    if missing:
        return args, f"{tool.name} also needs: {', '.join(missing)}"
    return out, ""


def gist(text: str, limit: int = 140) -> str:
    """What a report comes to, for one line in a list: its first plain sentence, without headings, tables and marks."""
    text = re.sub(r"```.*?(```|$)", "\n", text, flags=re.S)
    lines = [x.strip() for x in text.splitlines()]
    plain = [x for x in lines if x and not re.match(r"(#|\||[-=*_]{3,}$|\|?[\s:|-]+$)", x) and not re.fullmatch(r"\*\*[^*]+\*\*:?", x)]
    said = " ".join(plain) or " ".join(x.strip("#|*- ") for x in lines if x.strip("#|*-_ :"))
    said = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", said)
    said = " ".join(re.sub(r"[*`]+|(?:(?<=\s)|^)(?:[-•>]|\d+[.)])\s", " ", said).split())
    first = re.match(r".{12,}?[.!?](?=\s|$)", said)
    out = first[0] if first else said
    return out if len(out) <= limit else out[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def short_title(text: str) -> str:
    """A name for a job out of what a model wrote, or nothing when it isn't one."""
    line = next((x.strip() for x in str(text).splitlines() if x.strip()), "")
    line = re.sub(r"^(title|name|job)\s*:\s*", "", line.strip("#*_`\"'“”‘’ "), flags=re.I).strip("#*_`\"'“”‘’ .")
    return line if 3 <= len(line) <= 70 and len(line.split()) <= 10 and "://" not in line else ""


def _number(x: str) -> float | None:
    x = re.sub(r"[\s'’$€£¥₫%]+|\b[A-Z]{3}\b", "", x)
    if re.fullmatch(r"[-+]?\d{1,3}(\.\d{3})*,\d{1,2}|[-+]?\d+,\d{1,2}|[-+]?\d{1,3}(\.\d{3}){2,}", x):
        x = x.replace(".", "").replace(",", ".")     # 1.200,50
    elif re.fullmatch(r"[-+]?\d{1,3}(,\d{3})+(\.\d+)?", x):
        x = x.replace(",", "")
    return float(x) if re.fullmatch(r"[-+]?(\d+(\.\d*)?|\.\d+)", x) else None


def alike(now: str, text: str) -> bool:
    """Is that what was typed? A page or program may write it a little differently, like 1,000 for 1000. It has to stay the same number, though."""
    if (n := _number(text)) is not None and (m := _number(now)) is not None:
        return abs(n - m) < 1e-9
    bare = lambda x: re.sub(r"[\W_]+", "", x).casefold()                                                       # noqa: E731
    return bare(now) == bare(text) if bare(text) else now.strip() == text.strip()


def fields_of(fields: Any) -> list[tuple[str, str]]:
    """The boxes of a form to fill in: which, and with what."""
    out = []
    for f in fields:
        if not isinstance(f, dict) or not isinstance(f.get("ref"), str) or isinstance(f.get("text"), (dict, list, type(None))):
            raise ToolError('each of the fields needs a ref and a text, like {"ref": "e12", "text": "Ann"}')
        out.append((f["ref"], str(f["text"])))
    if not out:
        raise ToolError("fields is empty: give a ref and a text for each box")
    return out


def clip(text: str, limit: int = 12_000, *, saved: str = "") -> str:
    """Keep the start and the end, and say what was left out."""
    if len(text) <= limit:
        return text
    head, tail = text[: limit * 2 // 3], text[-limit // 3:]
    where = f" The whole text is in {saved}." if saved else ""
    return f"{head}\n\n[... {len(text) - len(head) - len(tail):,} characters left out.{where}]\n\n{tail}"


class Shared:
    """Things one run tree shares: the desktop can only have one driver at a time."""

    def __init__(self) -> None:
        self.desktop_lock = threading.RLock()
        self.desktop_owner = ""


def rel(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix() or "."
    except ValueError:
        return str(path)
