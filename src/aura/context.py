"""Keeps a long job inside what its model can hold.

First what can be had again is put away: old thoughts, old pictures, old copies
of pages and windows, then long results, which go to a file the model can read
back. That happens in one go and not bit by bit, because a paid model reads an
unchanged start of a conversation from its cache at a fraction of the price. If
that isn't enough, the job carries on in a new conversation from a hand-over.

What the person said is never left to a summary. Their words, their answers and
each yes and no are taken from the record by code, word for word, and every yes
says that it was for that one step.
"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from .models import Result, Turn
from .models.base import rough_tokens
from .tools.base import clip

if TYPE_CHECKING:
    from .loop import Run

#: Of what the model can hold: from here on things are put away, down to there. With more than that left, a new conversation is the better way.
FULL, DOWN_TO, STILL_TOO_MUCH = 0.75, 0.45, 0.6
MAX_PICTURES = 60
#: So many of the newest results, page copies and pictures stay as they are, if they fit.
FRESH = 3
LONG = 1200
#: So many characters of a thought stay beside the result it was about.
NOTE = 320
#: What these brought can be had again by asking again.
AGAIN = {"read_file": "read_file it again", "list_files": "list_files again", "use_skill": "use_skill opens it again", "desktop_windows": "desktop_windows again"}
#: Never put away: the person's own answers.
THEIRS = {"ask_person", "hand_over"}
_OUTSIDE = re.compile(r'<outside source="([^"]*)">\n(.*)\n</outside>', re.S)


def _thoughts(t: Turn) -> int:
    """How many characters of a turn are the model's earlier thoughts, where those are sent back as text."""
    return sum(len(v) for k, v in t.raw.items() if isinstance(v, str)) if isinstance(t.raw, dict) else 0


class Room:
    """What a run's model can hold, and how much of that is taken. Learns from what the server counts."""

    def __init__(self, run: "Run") -> None:
        self.run = run
        self.fixed = 0                               # the tools and the instructions, once the server has counted them
        self.ratio = 1.0                             # this conversation's tokens for each one of the rough count
        self.limit = 0                               # what the model turned out to hold, where that is less than its settings say
        self.noted: dict[str, str] = {}              # by call: what the model thought right after it saw the result
        self.drops = False                           # the server leaves out thoughts from before the last message of ours
        self._seen: list[tuple[int, int]] = []       # the last few guesses, with what the server counted
        self._wrong = 0                              # how often it turned out to hold more than was thought

    def holds(self) -> int:
        """Tokens for the conversation: what the model holds, less room for its answer."""
        m = self.run.model
        whole = min(int(m.context), self.limit or int(m.context))
        return whole - min(int(getattr(m, "max_output", 0) or 4000), whole // 4)

    def _rough(self, turns: list[Turn]) -> int:
        keeps = getattr(self.run._worker, "keep_thoughts", False) or getattr(getattr(self.run._worker, "inner", None), "keep_thoughts", False)
        if not keeps:
            return rough_tokens(self.run._system, turns)
        since = max((n for n, t in enumerate(turns) if t.role == "user" and (not t.results or t.images or any(r.images for r in t.results))), default=0) if self.drops else 0
        return rough_tokens(self.run._system, turns) + sum(_thoughts(t) for t in turns[since:]) // 4

    def size(self, turns: list[Turn]) -> int:
        return self.fixed + int(self._rough(turns) * self.ratio)

    def learn(self, turns: list[Turn], counted: int) -> None:
        """Compare a guess with what the server counted for the same turns."""
        if counted <= 0:
            return
        if self.limit and counted > self.limit * 1.1 and self._wrong < 5:
            # It read more than it was thought to hold, so that was a mistake. After a second one, only as much more as it showed.
            self._wrong += 1
            self.limit = 0 if self._wrong == 1 else int(counted / 0.95)
            self.run.trace.add("room", holds_more=counted)
        rough = self._rough(turns)
        self._seen = [*self._seen[-2:], (rough, counted)]
        old, had = self._seen[0]
        if len(self._seen) == 3 and min(c for _, c in self._seen) >= 2000 and rough > old * 1.2 and counted < had * 1.03:
            sent, self._seen = self.fixed + int(rough * self.ratio), []
            if not self.drops:
                self.drops = True
                less = self._rough(turns)
                if counted >= 0.75 * (self.fixed + less * min(self.ratio, 1.0)) and (rough - less) * self.ratio > 0.4 * (sent - counted):        # Gemma's and others' templates do that with every message that isn't a tool's answer
                    self.run.trace.add("room", drops_thoughts=counted, sent=sent)
                    return
                self.drops = False
            self.limit = max(2000, int(counted * 0.95))      # more was sent and less was read: this server cuts the start off without a word
            self.run.trace.add("room", cut_at=counted, sent=sent)
        elif not self.fixed:
            self.fixed = max(0, counted - rough)
        elif rough > 3000:
            self.ratio = min(4.0, max(0.7, (counted - self.fixed) / rough))

    def refused(self, turns: list[Turn]) -> None:
        """The server said it is too long."""
        self.limit = max(2000, int(min(self.size(turns), self.run.model.context) * 0.8))

    def full(self, turns: list[Turn]) -> bool:
        return len(turns) > 4 and (self.size(turns) > FULL * self.holds() or _pictures(turns) > MAX_PICTURES)

    def started_over(self) -> None:
        self._seen = []


def _note(run: "Run", room: Room, turns: list[Turn]) -> None:
    """Before thoughts go: what the model made of each result stays beside it. Its findings are often written down nowhere else, and it would read the same thing again."""
    for t, after in zip(turns, turns[1:]):
        if t.results and after.role == "model" and t.results[-1].call_id not in room.noted and isinstance(after.raw, dict):
            said = " ".join(" ".join(v for v in after.raw.values() if isinstance(v, str)).split())
            if said:
                room.noted[t.results[-1].call_id] = said if len(said) <= NOTE else said[:NOTE].rsplit(" ", 1)[0] + "…"


def _pictures(turns: list[Turn]) -> int:
    return sum(len(t.images) + sum(len(r.images) for r in t.results) for t in turns)


def put_away(run: "Run", room: Room, turns: list[Turn], want: int) -> tuple[list[Turn], dict[str, int]]:
    """The same conversation with what can be had again put away, oldest first, until it is small enough. The record keeps everything."""
    out = list(turns)
    _note(run, room, turns)
    calls = {c.id: c for t in turns for c in t.calls}
    done: dict[str, int] = {}
    first = [len(out)]                               # the first turn that changed

    def small() -> bool:
        return room.size(out) <= want and _pictures(out) <= MAX_PICTURES // 3

    def swap(n: int, new: Turn, what: str) -> None:
        out[n] = new
        done[what] = done.get(what, 0) + 1
        first[0] = min(first[0], n)

    def results(kind: Any, fresh: int) -> list[tuple[int, int]]:
        found = [(n, k) for n, t in enumerate(out) for k, r in enumerate(t.results) if kind(r)]
        return found[:-fresh]

    def change(n: int, k: int, new: Result, what: str) -> None:
        if (mine := room.noted.get(new.call_id)) and "Your thought when you saw it" not in new.text:
            new = replace(new, text=f"{new.text}\n[Your thought when you saw it: {mine}]")
        rs = list(out[n].results)
        rs[k] = new
        swap(n, replace(out[n], results=rs), what)

    def tool(r: Result) -> str:
        return calls[r.call_id].name if r.call_id in calls else ""

    for fresh in (FRESH, 1):                         # the newest few stay, or only the very newest where even those are too much
        mine = [n for n, t in enumerate(out) if _thoughts(t)]
        for n in mine[:-fresh]:
            if small():
                break
            swap(n, replace(out[n], raw=None), "thoughts")
        for n, k in results(lambda r: r.images, fresh):
            if small():
                break
            r = out[n].results[k]
            change(n, k, replace(r, images=[], text=r.text + "\n[The picture is put away to save room. Take a new one if you need it.]"), "pictures")

        for n, k in results(lambda r: tool(r).startswith(("browser_", "desktop_")) and len(r.text) > 400 and not _gone(r.text), fresh):
            if small():
                break
            r = out[n].results[k]
            change(n, k, replace(r, text=_page_note(r.text)), "pages")
        for n, k in results(lambda r: len(r.text) > LONG and tool(r) not in THEIRS and not tool(r).startswith(("browser_", "desktop_")) and not _gone(r.text), fresh):
            if small():
                break
            r = out[n].results[k]
            change(n, k, replace(r, text=_long_note(run, tool(r), r)), "results")
        asked = [n for n, t in enumerate(out) if any(isinstance(v, str) and len(v) > LONG for c in t.calls for v in c.args.values())]
        for n in asked[:-fresh]:
            if small():
                break
            short = [replace(c, args={k: f"{v[:200]}… (put away to save room; it was sent whole, all {len(v):,} characters)" if isinstance(v, str) and len(v) > LONG else v for k, v in c.args.items()}) for c in out[n].calls]
            swap(n, replace(out[n], calls=short), "calls")
    # Thoughts that a provider signs only hold for the very conversation they came from: after the first change they go too.
    for n in range(first[0], len(out)):
        if out[n].raw is not None and not isinstance(out[n].raw, dict):
            out[n] = replace(out[n], raw=None)
    return out, done


def _gone(text: str) -> bool:
    return "put away to save room" in text.split("\n[Your thought when you saw it: ")[0].replace("The picture is put away", "")[-400:]


def _head(text: str) -> str:
    """What the person added to their yes stays, whatever else goes."""
    line, _, _ = text.partition("\n")
    return line + "\n" if line.startswith("(The person") else ""


def _page_note(text: str) -> str:
    m = _OUTSIDE.search(text)
    if not m:
        return clip(text, 300) + "\n[The rest is put away to save room. Look again if you need it.]"
    said = text[:m.start()].strip()
    return "\n".join(x for x in (clip(said, 400), f'[What "{m[1]}" showed then is put away to save room. It may have changed since: look again if you need it.]') if x)


def _long_note(run: "Run", tool: str, r: Result) -> str:
    keep = _head(r.text)
    if tool in AGAIN:
        return f"{keep}[This was {len(r.text):,} characters, put away to save room. If you need it, {AGAIN[tool]}.]"
    folder = run.kept()
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / f"{tool or 'result'}-{len(list(folder.iterdir())) + 1}.txt"
    f.write_text(r.text, encoding="utf-8")
    m = _OUTSIDE.search(r.text)
    start = clip(m[2] if m else r.text[len(keep):], 400)
    start = f'<outside source="{m[1]}">\n{start}\n</outside>' if m else start
    return f"{keep}{start}\n[The rest is put away to save room. All of it, {len(r.text):,} characters, is in {f}: use read_file or find_text on that.]"


def persons_words(rows: list[dict[str, Any]]) -> str:
    """What the person said during a run, word for word, from the record."""
    said, asked = [], []
    for r in rows:
        if r["kind"] == "said":
            said.append(f'- They said: "{r["text"]}"')
        elif r["kind"] == "question":
            said.append(f'- You asked: "{r["question"]}" They answered: "{r["answer"]}"')
        elif r["kind"] == "tool" and r.get("approved_by") == "you":
            asked.append(f"- Yes to this one step: {_step(r)}")
        elif r["kind"] == "tool" and r.get("denied"):
            asked.append(f"- NO to {_step(r)}: {r['denied']}")
    out = []
    if said:
        out.append("What the person said since, word for word. It still holds; where two things differ, the later one does:\n" + "\n".join(said))
    if asked:
        more = f"- ({len(asked) - 30} earlier ones are in the record)\n" if len(asked) > 30 else ""
        out.append("What they said yes and no to. Each yes was for that one step and is used up; it covers nothing else:\n" + more + "\n".join(asked[-30:]))
    return "\n\n".join(out)


def _step(r: dict[str, Any]) -> str:
    return f"{r['tool']} {clip(json.dumps(r['args'], ensure_ascii=False), 200)}"
