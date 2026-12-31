"""Looking back: earlier jobs, and documents opened before."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import TYPE_CHECKING

from ..recall import there
from .base import Tool, ToolError, clip, s

if TYPE_CHECKING:
    from ..loop import Run


def _day(at: float) -> str:
    return time.strftime("%B %d, %Y", time.localtime(at))


def look_back(run: "Run", words: str = "", job: str = "") -> str:
    if job:
        return _job(run, job.strip())
    if not words.strip():
        raise ToolError("say what to look for, as words, or which job to read")
    hits = run.aura.recall.find(words, but=run.root_id)
    if not hits:
        return "Nothing from before has any of these words. Try others that could stand there: a name, a place, another word for the same thing."
    jobs, docs = [], []
    for h in hits:
        bit = " ".join(h["bit"].split())
        if h["kind"] == "job":
            jobs.append(f"- {_day(h['at'])}, job {h['ref']}: \"{clip(h['title'], 160)}\"\n  {bit}")
        else:
            p = Path(h["ref"])
            where = h["part"] + (f", also {', '.join(h['also'])}" if h["also"] else "")
            gone = "" if (left := there(p)) and (left == p or left.is_file()) else " (its disk isn't there now)"
            docs.append(f"- {h['ref']}{gone}" + (f", {where}" if where else "") + f", read on {_day(h['at'])}\n  {bit}")
    out = (["Earlier jobs:", *jobs] if jobs else []) + (["Documents opened before:", *docs] if docs else [])
    return run.outside("what you did and read before", "\n".join(out)) + "\nThis is how it was then. For all of a job, use look_back with job; for a document, read_file with the part, because it may have changed."


def _job(run: "Run", ref: str) -> str:
    row = run.store.get_run(ref)
    if row is None or row["parent"]:
        raise ToolError(f"there is no earlier job {ref}. Look for it with words first")
    from ..trace import Trace
    rows = Trace(run.cfg.home / "runs" / ref).rows()
    did = [f"- {r['tool']} {clip(json.dumps(r['args'], ensure_ascii=False), 200)}" + ("" if r["ok"] else " (didn't work)") for r in rows if r["kind"] == "tool"]
    said = [f"The person said: {r['text']}" for r in rows if r["kind"] == "said"] + [f"You asked: {r['question']} They said: {r['answer']}" for r in rows if r["kind"] == "question"]
    how = {"ok": "It was right.", "bad": "It was wrong." + (f" The person said: {row['note']}" if row["note"] else "")}.get(row["outcome"] or "", "")
    text = "\n".join(x for x in (f"Asked on {_day(row['started'])}: {row['goal']}", *said, f"It ended as {row['status']}. {how}", f"The answer:\n{row['answer']}", "What was done:" if did else "", *did[:60], f"(and {len(did) - 60} more steps)" if len(did) > 60 else "") if x)
    return run.outside(f"job {ref}", clip(text, 14_000))


TOOLS = [
    Tool("look_back", "Find something from earlier jobs or from documents you opened before, by words: what was decided, where a file went, how much it was. For anything the person says you did, saw or were told before.",
         {"words": s("Words that should be in it, not a question"), "job": s("Instead of words: the number of an earlier job, to read all of it")}, look_back, reads=True),
]
