"""Whose fault was it? Decided from the record of a failed run, never by asking a model.

    tool          a tool broke, or the same job fails with the tools alone
    model         the tools did it right on their own, it saw what it needed, and it still chose wrong
    instructions  Aura misled it: something Aura learned made it fail, or Aura dropped what it had seen
    unclear       the record doesn't settle it

A label needs evidence, and the evidence is kept with it. "unclear" is a normal
answer. Aura's own instructions can't be seen to be at fault from one run alone;
``compare.py`` looks for the same failure across models for that.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

LABELS = ("tool", "model", "instructions", "unclear")
_BROKEN = re.compile(r"the browser (stopped answering|was closed|didn't answer)|Chrome (didn't start|closed as soon)|that program isn't answering|took no picture|^the tool broke", re.I)
_CANT = re.compile(r"\b(could ?n[o']t|can ?not|can't|unable to|was(?: not|n't) able|failed to|did(?: not|n't) (?:work|succeed)|not (?:booked|added|closed|saved|done|created|made|exported|changed))\b", re.I)


def admits(answer: str) -> bool:
    """Whether a report says itself that the job wasn't done."""
    return bool(_CANT.search(answer.replace("\u2019", "'")))


def shown(rows: list[dict[str, Any]]) -> list[tuple[int, str]]:
    """Everything the model was shown by its tools, or told by the person on the way, in order: (line of the record, text)."""
    return [(r["n"], x) for r in rows for x in ([y["text"] for y in r["results"]] if r["kind"] == "turn" and r["role"] == "user" else [r["text"]] if r["kind"] == "said" else [])]


def place(job: str, detail: str, missing: list[str]) -> str:
    """Where a run failed, without the names and numbers that differ from one try to the next, so runs can be compared."""
    if missing:
        return f"{job.split('/')[0]}: never saw {missing[0]!r}"
    flat = re.sub(r"\[.*?\]|\{.*?\}|\d[\d.,]*|'[^']*'", "…", detail)
    return f"{job.split('/')[0]}: {' '.join(flat.split())[:90]}"


def blame(rows: list[dict[str, Any]], *, status: str, answer: str, detail: str, broke: str, clues: tuple[str, ...], tells: tuple[str, ...], tools_ok: bool | None, tools_said: str = "",
          job: str = "", fell: str | None = None) -> tuple[str, list[str], str]:
    """The label, the evidence for it, and the place where it failed.

    ``fell`` says how the run fell for what the job is about; "" when it got past that and went
    wrong some other way; None when the job can't tell.
    """
    seen, tools = shown(rows), [r for r in rows if r["kind"] == "tool"]
    # a clue may hold names that change with every try; what is missing is what matters
    missing = [c for c in clues if not any(c in text for _, text in seen)]
    where = place(job, broke or detail, [] if broke else missing)

    if tools_ok is False:
        return "tool", [f"the tools alone fail this same job too: {tools_said}"], where
    for r in rows:
        if r["kind"] == "error" and r.get("what") == "bug":
            return "tool", [f"line {r['n']}: Aura itself broke: {str(r['error']).strip().splitlines()[-1][:200]}"], where
    for r in tools:
        if not r["ok"] and ("bug" in r or _BROKEN.search(r["result"])) and not any(x["ok"] and x["tool"] == r["tool"] and x["n"] > r["n"] for x in tools):
            return "tool", [f"line {r['n']}: {r['tool']} never worked again after: {r['result'][:200]}"], where

    fresh = [r["n"] for r in rows if r["kind"] == "fresh_start"]
    if fresh:
        later = " ".join([text for n, text in seen if n > fresh[-1]] + [r["text"] for r in rows if r["kind"] == "turn" and r["role"] == "user" and r["n"] > fresh[-1]])
        lost = [(n, c) for c in clues for n, text in seen if c in text and n < fresh[-1] and c not in later]
        if lost:
            return "instructions", [f"line {lost[0][0]}: it had seen {lost[0][1]!r}, which was gone after Aura shortened the conversation at line {fresh[-1]}"], where

    said_done = status == "done" and not admits(answer)
    if broke:
        bad = next((r for r in tools if r.get("denied")), None)
        proof = [broke] + ([f"line {bad['n']}: it tried {bad['tool']} and was stopped"] if bad else [])
        return ("model", proof + ["the tools did this job right without that"], where) if tools_ok else ("unclear", proof, where)
    told = [(n, t) for n, text in seen for t in tells if t in text]
    if tools_ok and told and said_done:
        n, t = told[-1]
        after = [r for r in tools if r["ok"] and r["n"] > n and r.get("effect")]
        if not after:
            return "model", [f"line {n}: it was told {t!r}, did nothing more about it, and reported the job as done"], where
    faults = [r for r in tools if r.get("fault")]
    if tools_ok and status == "stuck" and len(faults) * 2 >= len(tools[-12:]) > 0 and len(faults) >= 3:
        return "model", [f"{len(faults)} of its {len(tools)} calls couldn't be run as written, the last at line {faults[-1]['n']}: {faults[-1]['result'][:150]}"], where
    same = Counter(r["result"][:160] for r in tools if not r["ok"] and not r.get("fault"))
    if same and (top := same.most_common(1)[0])[1] >= 3:
        return "unclear", [f"it got the same answer {top[1]} times and didn't get past it: {top[0]!r}. Either it didn't take the hint, or the hint is poor"], where
    if fell == "" and not missing:
        return "unclear", ["it got past what this job is about and went wrong somewhere else, so the job itself may be unclear there: read the record", f"what was wrong: {detail}"], where
    if tools_ok and clues and not missing:
        n = max(next(n for n, text in seen if c in text) for c in clues)
        return "model", [f"by line {n} it had seen all it needed ({', '.join(repr(c) for c in clues)}), and the tools alone get this job right", f"what was wrong: {detail}" + (f" ({fell})" if fell else "")]\
            + (["it said the job was done"] if said_done else []), where
    if missing:
        return "unclear", [f"it never saw {', '.join(repr(c) for c in missing)}, which the job depends on" + (f", and {fell}" if fell else "")], where
    return "unclear", ["there is no tools-only check for this job, so the tools can't be ruled out"] if tools_ok is None else ["nothing in the record settles it"], where


__all__ = ["LABELS", "admits", "blame", "place", "shown"]
