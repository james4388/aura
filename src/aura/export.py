"""What a job did, step by step, in one file for whoever looks for a fault in Aura.

By default it says how each step went and nothing of what it was about: no page
text, typed words, addresses, names, amounts, pictures, nor the job itself. That
isn't done by looking for private things, which would miss some. It is the other
way round: only words that Aura's own code is made of get through, and every other
word becomes "…". The whole record is a second choice, and says so.

Nothing here sends anything. The file is saved on this computer.
"""

from __future__ import annotations

import json
import re
import shutil
import sys
import zipfile
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .measure import code, machine
from .trace import Trace

if TYPE_CHECKING:
    from .agent import Aura

#: Fields that are Aura's own words or a number, whatever kind of row they are in.
_PLAIN = ("n", "t", "kind", "step", "seconds", "stop", "served", "tool", "ok", "status", "steps", "usage", "retries", "role", "what", "pictures", "denied", "fault", "risks", "count", "code", "off", "line", "waits",
          "state", "background", "stuck", "approved_by", "by", "before", "after", "holds", "sent", "cut_at", "drops_thoughts", "holds_more", "browser", "own_window", "times", "waited")
_REF = re.compile(r"[ed]\d{1,6}$")
_MADE = {"run_python", "run_command", "run_steps", "new_tool", "read_process", "start_process"}
_HARMLESS = {"button", "times", "seconds", "screens", "part", "nth", "depth", "network", "enter", "append", "right", "mouse", "new_tab", "up", "whole_screen", "gone", "full", "id", "status", "timeout"}


@lru_cache(maxsize=1)
def _own_words() -> frozenset[str]:
    """Every word in Aura's own code."""
    here, out = Path(__file__).parent, set()
    for p in here.rglob("*.py"):
        if "lab" not in p.relative_to(here).parts:   # its practice jobs are about people and shops
            out |= {w.lower() for w in re.findall(r"[A-Za-z]{2,}", p.read_text(encoding="utf-8"))}
    return frozenset(out)


def scrub(text: str, lines: int = 1, most: int = 400) -> str:
    """Aura's own words out of a result: nothing from outside, nothing in quotes, no address, path, name or longer number."""
    text = str(text).split("<outside", 1)[0]
    text = "\n".join([x for x in text.splitlines() if x.strip()][:lines])
    text = re.sub(r"\S+://\S+|\S+@\S+|[^\s\"']*[/\\][^\s\"']*|\b[\w-]+(?:\.[\w-]+)+\b(?::\d+)?", "…", text)      # addresses, mail, paths, hosts and files
    text = re.sub(r'"[^"\n]*"?|“[^”\n]*”?|\'[^\'\n]*\'(?!\w)|(?<!\w)\'[^\'\n]*$', '"…"', re.sub(r"(?<=\w)'(?=\w)", "’", text))
    text = re.sub(r"\d+(?:[.,:/-]\d+)+", "…", text)   # amounts, dates and times
    text = re.sub(r"\[?\b([ed]\d{1,6})\b\]?", r"<\1>", text)
    own = _own_words()

    def word(m: re.Match[str]) -> str:
        w = m[0]
        if w[0] == "<":
            return w[1:-1]
        return w if w.isdigit() and len(w) < 4 or w.replace("’", "'").split("'")[0].lower() in own or len(w) == 1 and w.isascii() and w.isalpha() else "…"
    text = re.sub(r"<[ed]\d+>|[^\W_]+(?:’\w+)?", word, text)
    return re.sub(r"(…[\s,.;:]*){2,}", "… ", text).strip()[:most]


def _size(v: Any) -> Any:
    if isinstance(v, bool) or v is None:
        return v
    if isinstance(v, (int, float)):
        return "a number"
    return f"{len(v)} {'letters' if isinstance(v, str) else 'entries'}"


def _args(tool: str, args: dict[str, Any]) -> dict[str, Any]:
    from .desktop.system import parse_keys
    out: dict[str, Any] = {}
    for k, v in args.items():
        if isinstance(v, str) and _REF.match(v):
            out[k] = v
        elif k in _HARMLESS and (isinstance(v, (bool, int)) or v in ("todo", "doing", "done", "blocked", "left", "right", "middle")):
            out[k] = v
        elif k == "keys" and isinstance(v, str):
            try:
                mods, key = parse_keys(v)
                out[k] = v if mods or len(key) > 1 else "a letter"
            except ValueError:
                out[k] = _size(v)
        else:
            out[k if k.lower() in _own_words() or "_" in k else "…"] = _size(v)
    if tool in _MADE:
        told = " ".join(str(v) for v in args.values())
        uses = sorted({m for x in re.findall(r"^\s*(?:from|import)\s+([\w, .]+)", told, re.M) for m in re.findall(r"\w+", x) if m in sys.stdlib_module_names or m.lower() in _own_words()} |
                      {w for w in re.findall(r"[a-z][a-z0-9_-]{2,20}", told) if w != "import" and (Path("/usr/bin") / w).is_file()})
        if uses:
            out["uses"] = uses[:30]
    return out


def _went_wrong(text: str) -> str:
    """The end of what a program said when it failed: that is where the reason is."""
    said = [x for x in str(text).splitlines() if x.strip()][-3:]
    kinds = re.findall(r"\b[A-Z]\w*(?:Error|Exception|Warning)\b", str(text))
    return " / ".join(dict.fromkeys([*(scrub(x) for x in said), *kinds[-3:]]))


def _bug(text: str) -> str:
    """Where in Aura's own code it broke."""
    at = [f"{Path(f.replace(chr(92), '/')).name}:{n} {fn}" for f, n, fn in re.findall(r'File "([^"]+)", line (\d+), in (\S+)', text)]
    last = (text.strip().splitlines() or [""])[-1]
    kind, _, why = last.partition(":")
    return " > ".join(at[-8:]) + f" > {kind if re.fullmatch(r'[\w.]+', kind) else ''}: {scrub(why)}"


def clean(r: dict[str, Any], helpers: dict[str, str] | None = None) -> dict[str, Any] | None:
    """One row of the record without anything of the person's, or None for a row that would hold nothing else."""
    k = r["kind"]
    if k == "turn":
        return None                                  # what was said in full; how much that was stands in the step's usage
    out = {x: r[x] for x in _PLAIN if x in r and r[x] not in (None, "", [])}
    if "by" in out and out["by"] not in ("person", "check", "nobody", "code"):
        out.pop("by")
    if k == "start":
        out["files"] = len(r.get("given") or [])
    if isinstance(r.get("args"), dict):
        out["args"] = _args(str(r.get("tool")), r["args"])
    if k == "tool":
        tool, text = str(r["tool"]), str(r.get("result") or "")
        if tool.startswith(("browser_", "desktop_")) or not r["ok"] and tool not in _MADE and "__" not in tool:
            out["said"] = scrub(text, 3)
        elif not r["ok"] and tool in _MADE:
            out["said"] = _went_wrong(text)
        out["letters"] = len(text)
        if "__" in tool and tool.split("__")[0].lower() not in _own_words():
            out["tool"] = "a tool of another program"
        if r.get("bug"):
            out["bug"] = _bug(str(r["bug"]))
    elif "error" in r:
        out["error"] = _bug(str(r["error"])) if "Traceback" in str(r["error"]) else scrub(str(r["error"]), 2)
    elif k == "note":
        out["said"] = scrub(str(r.get("text", "")))
    elif k in ("think", "said", "end", "question", "fresh_start"):
        out["letters"] = {x: len(str(r[x])) for x in ("text", "answer", "question", "note") if r.get(x)}
        out["calls"] = [c if "__" not in c else "another program" for c in r.get("calls") or []]
    elif k in ("helper", "helper_done") and helpers is not None:
        out["helper"] = helpers.setdefault(str(r.get("name")), f"helper {len(helpers) + 1}")
    elif k == "review":                              # Autopilot looked at a step
        out["said"] = str(r.get("answer"))
        if "__" in str(r.get("tool")):
            out["tool"] = "a tool of another program"
    elif k == "check":
        out["problems"] = len(r.get("problems") or [])
    return {a: b for a, b in out.items() if b not in ([], {}, "")}


class Export:
    """The file for one job and its helpers."""

    def __init__(self, aura: "Aura", run_id: str) -> None:
        self.aura, self.id = aura, run_id
        self.runs: list[tuple[str, list[dict[str, Any]]]] = []
        self._read(run_id)

    def _read(self, run_id: str) -> None:
        rows = Trace(self.aura.cfg.home / "runs" / run_id).rows()
        self.runs.append((run_id, rows))
        for r in rows:
            if r["kind"] == "helper" and all(r["run"] != x for x, _ in self.runs):
                self._read(r["run"])

    def head(self) -> dict[str, Any]:
        cfg = self.aura.cfg
        rows = [r for _, x in self.runs for r in x]
        tools = [r for r in rows if r["kind"] == "tool"]
        kinds = {n: m.get("kind") for n, m in cfg.models.items()}
        return {"kind": "about", **code(), **machine(), "model": sorted({r["served"] for r in rows if r.get("served")}) or cfg.models.get(next((r.get("model") for r in rows if r["kind"] == "start"), ""), {}).get("model", ""), "api": sorted({str(k) for k in kinds.values()}),
                "browser": next((r.get("browser") for r in rows if r.get("browser")), ""), "wall": self.aura.sandbox.kind if hasattr(self.aura, "sandbox") else "",
                "steps_limit": cfg.max_steps, "dollars_limit": cfg.max_cost, "changes_on": sorted(cfg.on), "changes_off": sorted(cfg.off),
                "steps": sum(r["kind"] == "think" for r in rows), "helpers": len(self.runs) - 1, "failed": sum(not r["ok"] for r in tools), "crashes": sum(r["kind"] == "crash" for r in rows),
                "tools": dict(Counter(t if "__" not in t else "another program" for t in (r["tool"] for r in tools)).most_common())}

    def text(self) -> str:
        """The cleaned steps, one line each."""
        lines, names = [self.head()], {}
        for n, (_, rows) in enumerate(self.runs):
            if n:
                lines.append({"kind": "a helper's steps", "helper": n})
            lines += [c for r in rows if (c := clean(r, names))]
        return "\n".join(json.dumps(x, ensure_ascii=False, default=str) for x in lines) + "\n"

    def pictures(self) -> list[Path]:
        return [p for rid, _ in self.runs for p in sorted((self.aura.cfg.home / "runs" / rid).glob("shot-*"))]

    def about(self, everything: bool = False) -> dict[str, Any]:
        """What the file would hold, in plain words, for a look before it is saved."""
        h = self.head()
        some = lambda n, one, more="": f"{n} {one if n == 1 else more or one + 's'}"                 # noqa: E731
        what = [some(h["steps"], "step") + (f" and {some(h['helpers'], 'helper')}" if h["helpers"] else ""), "how long each took, and whether it worked",
                "Aura's version, the model and the kind of computer"] + ([f"{some(h['crashes'], 'crash', 'crashes')} of a page, with Chrome's reason"] if h["crashes"] else [])
        if everything:
            return {"holds": [*what[:1], "the job in your own words, and everything Aura and you said", "the text of every page, app and file it read", "everything it typed, and every address",
                              *([some(len(self.pictures()), "picture") + " of your screen or pages"] if self.pictures() else [])], "leaves_out": ["passwords, which Aura never types or reads"], "sample": ""}
        return {"holds": what, "leaves_out": ["the job itself, and what was said", "page text and what was typed", "addresses, names and files", "pictures"], "sample": self.text()[:6000]}

    def save(self, everything: bool = False, to: Path | None = None) -> Path:
        name = f"aura-steps-{self.id}" + ("-everything.zip" if everything else ".txt")
        folder = Path.home() / "Downloads"
        to = to or (folder if folder.is_dir() else self.aura.cfg.workspace) / name
        if to.is_dir():
            to = to / name
        if not everything:
            to.write_text(self.text(), encoding="utf-8")
            return to
        part = to.with_name(to.name + ".part")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("steps.txt", self.text())
            for rid, _ in self.runs:
                for p in sorted((self.aura.cfg.home / "runs" / rid).iterdir()):
                    if p.name == "trace.jsonl" or p.name.startswith("shot-"):
                        z.write(p, f"{rid}/{p.name}")
        shutil.move(part, to)
        return to

