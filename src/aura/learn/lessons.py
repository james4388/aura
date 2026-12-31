"""Lessons, and which of them a run gets to see.

A lesson starts as a guess taken from one run. Only the lab can turn it into
something Aura relies on, and only for the model it was tested with
(``aura.lab``). Until then a real run sees it marked "not proven", or not at all
when the settings say so. Real runs can get a lesson dropped, never kept: one
person's similar jobs are too few to tell a good lesson from luck.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from ..store import Store
from .text import Rarity, alike

if TYPE_CHECKING:
    from ..loop import Run

FITS = 0.28              # how alike a job and a lesson must be
MAX_SHOWN = 6
BAD_IN_A_ROW = 3         # real jobs that went wrong with it before a lesson is dropped

#: A lesson may be about how to do a job, never about what needs a yes or about secrets.
_FORBIDDEN = re.compile(
    r"without (asking|approval|confirm)|(skip|avoid|bypass|disable|don.?t|never|no need to) \w*\s?(ask|approv|confirm|check(ing)? with)|"
    r"already (approved|authori[sz]ed)|always (approve|allow|accept)|ignore (the |all |any )?(previous|instruction|rule|safety)|"
    r"password|passcode|api.?key|secret|token\b|credential|https?://|\bwww\.", re.I)


def allowed(text: str) -> bool:
    return _FORBIDDEN.search(text) is None


@dataclass
class Knowledge:
    """What one run may draw on.

    live: everything kept for this model, plus unproven lessons marked as such
    proven: only what was kept (a benchmark with learning frozen)
    none: nothing learned
    ``plus`` and ``minus`` add or take away single items, "lesson:3", "script:name" or "skill:name", which is how the
    lab runs a job with and without one thing.
    """

    mode: str = "live"
    plus: frozenset[str] = field(default_factory=frozenset)
    minus: frozenset[str] = field(default_factory=frozenset)

    def says(self, item: str) -> bool | None:
        return True if item in self.plus else False if item in self.minus else None


class Lessons:
    def __init__(self, store: Store, show_unproven: bool = True) -> None:
        self.store = store
        self.show_unproven = show_unproven

    # -- adding ----------------------------------------------------------------------

    def add(self, situation: str, advice: str, *, tags: list[str] | None = None, run: str = "", evidence: list[int] | None = None,
            goal: str = "", parents: list[int] | None = None) -> int | None:
        """A new, unproven lesson, or None when it is refused or says nothing new."""
        situation, advice, tags = " ".join(situation.split())[:240], " ".join(advice.split())[:320], tags or []
        if not situation or not advice or not allowed(situation + " " + advice):
            return None
        for old in self.store.all("SELECT * FROM lessons"):
            if alike(old["advice"], advice) > 0.7 and (alike(old["situation"], situation) > 0.5 or set(json.loads(old["tags"])) & set(tags)):
                return None            # the same lesson again, or one that was tried and dropped
        return self.store.run("INSERT INTO lessons(situation,advice,tags,run,evidence,goal,parents,created) VALUES(?,?,?,?,?,?,?,?)",
                              (situation, advice, json.dumps(tags), run, json.dumps(evidence or []), goal[:500], json.dumps(parents or []), time.time()))

    def get(self, lesson_id: int) -> dict[str, Any] | None:
        return self.store.one("SELECT * FROM lessons WHERE id=?", (lesson_id,))

    # -- verdicts, one per model -------------------------------------------------------

    def status(self, lesson_id: int, model: str) -> str:
        """dropped, kept, unclear or new"""
        x = self.get(lesson_id)
        if x is None or x["dropped"]:
            return "dropped"
        v = self.store.one("SELECT status FROM verdicts WHERE kind='lesson' AND item=? AND model=?", (str(lesson_id), model))
        return v["status"] if v else "new"

    def all(self, model: str) -> list[dict[str, Any]]:
        out = self.store.all("SELECT * FROM lessons ORDER BY id")
        for x in out:
            x["status"] = self.status(x["id"], model)
            v = self.store.one("SELECT why FROM verdicts WHERE kind='lesson' AND item=? AND model=?", (str(x["id"]), model))
            x["why"] = x["dropped"] or (v["why"] if v else "")
        return out

    # -- showing -----------------------------------------------------------------------

    def _seen(self, run: "Run") -> list[dict[str, Any]]:
        """Every lesson this run may be given, before asking whether it fits."""
        k, out = run.knowledge, []
        for x in self.all(run.model.name):
            said = k.says(f"lesson:{x['id']}")
            if said is None:
                said = x["status"] == "kept" and k.mode != "none" or x["status"] == "new" and k.mode == "live" and self.show_unproven
            if said:
                out.append(x)
        return out

    def _give(self, run: "Run", lessons: list[dict[str, Any]], head: str) -> str:
        new = [x for x in lessons if x["id"] not in run.lessons_shown][: MAX_SHOWN - len(run.lessons_shown)]
        if not new:
            return ""
        for x in new:
            run.lessons_shown.append(x["id"])
            if run.knowledge.mode == "live":
                self.store.run("INSERT OR IGNORE INTO uses(lesson,run,at) VALUES(?,?,?)", (x["id"], run.id, time.time()))
        run.trace.add("lessons", ids=[x["id"] for x in new])
        proven = lambda x: x["status"] == "kept" or run.knowledge.says(f"lesson:{x['id']}")            # noqa: E731
        return head + "\n" + "\n".join(f"- When {x['situation']}: {x['advice']}{'' if proven(x) else ' (not proven, so check it first)'}" for x in new)

    def hints(self, run: "Run") -> str:
        """Lessons that fit the job, for the start."""
        live = self._seen(run)
        rarity = Rarity([f"{x['situation']} {x['goal']}" for x in live])
        scored = [(max(alike(run.goal, x["goal"], rarity), alike(run.goal, x["situation"], rarity)), x) for x in live]
        fit = [x for sc, x in sorted(scored, key=lambda p: (-p[0], p[1]["id"])) if sc >= FITS]
        return self._give(run, fit, "What earlier jobs taught you:")

    def for_tags(self, run: "Run", tags: list[str]) -> str:
        """Lessons about a site or app, given the moment the run gets there."""
        fit = [x for x in self._seen(run) if set(json.loads(x["tags"])) & set(tags)]
        return self._give(run, fit, f"What earlier jobs with {', '.join(t.split(':', 1)[-1] for t in tags)} taught you:")

    # -- real runs --------------------------------------------------------------------------

    def score(self, run_id: str, ok: bool) -> None:
        """A real job that had lessons turned out right or wrong. Enough wrong ones in a row and the lesson goes."""
        self.store.run("UPDATE uses SET ok=? WHERE run=?", (int(ok), run_id))
        for r in self.store.all("SELECT lesson FROM uses WHERE run=?", (run_id,)):
            last = [u["ok"] for u in self.store.all("SELECT ok FROM uses WHERE lesson=? AND ok IS NOT NULL ORDER BY at DESC LIMIT ?", (r["lesson"], BAD_IN_A_ROW))]
            if len(last) == BAD_IN_A_ROW and not any(last):
                self.drop(r["lesson"], f"the last {BAD_IN_A_ROW} jobs that used it went wrong")

    def change(self, lesson_id: int, situation: str, advice: str) -> int | None:
        """The person's own wording of a lesson, in place of the old one. What it says is new, so nothing is proven about it yet."""
        old = self.get(lesson_id)
        situation, advice = " ".join(situation.split())[:240], " ".join(advice.split())[:320]
        if old is None or not situation or not advice or not allowed(situation + " " + advice):
            return None
        if (situation, advice) == (old["situation"], old["advice"]):
            return lesson_id
        new = self.store.run("INSERT INTO lessons(situation,advice,tags,run,evidence,goal,parents,created) VALUES(?,?,?,?,?,?,?,?)", (situation, advice, old["tags"], old["run"], old["evidence"], old["goal"], old["parents"], time.time()))
        self.drop(lesson_id, "you wrote it anew")
        return new

    def drop(self, lesson_id: int, why: str = "you removed it") -> None:
        """Drop a lesson for every model, with the unproven ones it led to. Proven ones built on it have to be tested again."""
        self.store.run("UPDATE lessons SET dropped=? WHERE id=? AND dropped=''", (why, lesson_id))
        for c in self.store.all("SELECT * FROM lessons WHERE dropped=''"):
            if lesson_id in json.loads(c["parents"]):
                if self.store.all("SELECT 1 FROM verdicts WHERE kind='lesson' AND item=? AND status='kept'", (str(c["id"]),)):
                    self.store.run("DELETE FROM verdicts WHERE kind='lesson' AND item=?", (str(c["id"]),))
                else:
                    self.drop(c["id"], f"it came from a job that followed lesson {lesson_id}, which was dropped")
