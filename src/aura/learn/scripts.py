"""Saved scripts: a kind of job done right twice becomes steps that replay without a model.

Two accepted runs with the same steps are laid over each other. Where they
differ, the difference has to come from the wording of the job itself (a file
name, a city); then it becomes a blank to fill in. Anything else that differs
means the job needs thinking, and no script is made.

A replay goes through the same gate as any step. When a step fails, the script
is set aside and the model takes over from there.
"""

from __future__ import annotations

import difflib
import json
import re
import time
from typing import TYPE_CHECKING, Any

from ..models import Call
from ..store import Store
from ..tools.base import Out, Tool, ToolError, clip, s
from .text import alike

if TYPE_CHECKING:
    from ..loop import Run

#: Tools whose steps can't be replayed as they were.
_NOT = {"start_agents", "new_sandbox", "end_sandbox", "save_skill", "run_script", "edit_file"}
_REFS = ("ref", "to_ref")


def steps_of(rows: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The steps that changed something, ready to replay. None when this run can't become a script."""
    out = []
    for r in rows:
        if r["kind"] == "question" or r["kind"] == "said" or r.get("denied"):
            return None                       # the person was needed along the way
        if r["kind"] != "tool" or not r["ok"] or not r.get("effect"):
            continue
        if r["tool"] in _NOT or r["tool"].startswith("mcp_"):
            return None
        if r["tool"] in ("browser_fill", "desktop_fill"):           # one step for the model, several to find again on another day
            t = r.get("target") or {}
            if len(t.get("fields") or []) != len(r["args"]["fields"]) or None in t["fields"] or bool(r["args"].get("click")) != bool(t.get("click")):
                return None
            on = r["tool"].split("_")[0]
            out += [{"tool": f"{on}_type", "args": {"text": str(f["text"])}, "target": x} for f, x in zip(r["args"]["fields"], t["fields"])]
            out += [{"tool": f"{on}_click", "args": {}, "target": t["click"]}] if t.get("click") else []
            continue
        args = {k: v for k, v in r["args"].items() if k not in _REFS}
        if any(k in r["args"] for k in _REFS) and not r.get("target"):
            return None                       # no lasting way to find that control again
        out.append({"tool": r["tool"], "args": args, "target": r.get("target")})
    return out if 0 < len(out) <= 40 else None


def _tokens(text: str) -> list[str]:
    return re.findall(r"\s+|[^\s\"'“”‘’,;:!?()]+|[\"'“”‘’,;:!?()]", text)


def blanks(a: str, b: str) -> list[tuple[str, str]] | None:
    """What differs between two wordings of the same job, as pairs. None when they are too different."""
    x, y = _tokens(a), _tokens(b)
    m = difflib.SequenceMatcher(None, x, y, autojunk=False)
    if m.ratio() < 0.6:
        return None
    pairs = []
    for op, i1, i2, j1, j2 in m.get_opcodes():
        if op == "equal":
            continue
        p, q = "".join(x[i1:i2]).strip(), "".join(y[j1:j2]).strip()
        if not p or not q:
            return None                       # a word more or less is a different job
        p, q = p.rstrip("."), q.rstrip(".")
        if (p, q) not in pairs:
            pairs.append((p, q))
    return pairs if len(pairs) <= 6 else None


def _fill(value: Any, swaps: list[tuple[str, str]]) -> Any:
    if isinstance(value, str):
        for old, new in swaps:
            value = value.replace(old, new)
        return value
    if isinstance(value, list):
        return [_fill(v, swaps) for v in value]
    if isinstance(value, dict):
        return {k: _fill(v, swaps) for k, v in value.items()}
    return value


def merge(goal_a: str, steps_a: list[dict[str, Any]], goal_b: str, steps_b: list[dict[str, Any]]) -> dict[str, Any] | None:
    """One script from two runs, or None."""
    if [x["tool"] for x in steps_a] != [x["tool"] for x in steps_b]:
        return None
    pairs = blanks(goal_a, goal_b)
    if pairs is None:
        return None
    order = sorted(range(len(pairs)), key=lambda n: -len(pairs[n][0]))
    into_a = [(pairs[n][0], f"{{{{{n + 1}}}}}") for n in order]
    into_b = [(pairs[n][1], f"{{{{{n + 1}}}}}") for n in sorted(range(len(pairs)), key=lambda n: -len(pairs[n][1]))]
    a, b = _fill(steps_a, into_a), _fill(steps_b, into_b)
    if a != b:
        return None                           # something differs that the job's wording doesn't explain
    return {"goal": _fill(goal_a, into_a), "params": [str(n + 1) for n in range(len(pairs))], "steps": a}


def _pattern(goal: str) -> re.Pattern[str]:
    out = ""
    seen: set[str] = set()
    for bit in re.split(r"(\{\{\d+\}\}|\s+)", goal.strip().rstrip(".")):
        m = re.fullmatch(r"\{\{(\d+)\}\}", bit)
        if m:
            out += f"(?P=p{m[1]})" if m[1] in seen else f"(?P<p{m[1]}>.+?)"
            seen.add(m[1])
        else:
            out += r"\s+" if bit.isspace() else re.escape(bit)
    return re.compile(out + r"\.?", re.I | re.S)


class Scripts:
    def __init__(self, store: Store) -> None:
        self.store = store

    def all(self, live: bool = True) -> list[dict[str, Any]]:
        rows = self.store.all("SELECT * FROM scripts" + (" WHERE status!='broken'" if live else "") + " ORDER BY id")
        for r in rows:
            r["params"], r["steps"], r["runs"] = json.loads(r["params"]), json.loads(r["steps"]), json.loads(r["runs"])
        return rows

    # -- making one -------------------------------------------------------------------

    def consider(self, run: "Run") -> str | None:
        """Look for an earlier accepted run with the same steps. Gives back the new script's name."""
        if run.used_script or run.children:
            return None
        mine = steps_of(run.trace.rows())
        if mine is None or any(_pattern(x["goal"]).fullmatch(run.goal) for x in self.all()):
            return None
        for old in self.store.all("SELECT * FROM runs WHERE outcome='ok' AND id!=? AND parent IS NULL ORDER BY started DESC LIMIT 60", (run.id,)):
            if alike(old["goal"], run.goal) < 0.4:
                continue
            from ..trace import Trace
            theirs = steps_of(Trace(run.cfg.home / "runs" / old["id"]).rows())
            if theirs is None:
                continue
            made = merge(old["goal"], theirs, run.goal, mine)
            if made is None:
                continue
            name = "-".join(re.findall(r"[a-z0-9]+", re.sub(r"\{\{\d+\}\}", "", made["goal"].lower()))[:6]) or "script"
            while self.store.one("SELECT id FROM scripts WHERE name=?", (name,)):
                name += "-2"
            self.store.run("INSERT INTO scripts(name,goal,params,steps,runs,created) VALUES(?,?,?,?,?,?)",
                           (name, made["goal"], json.dumps(made["params"]), json.dumps(made["steps"]), json.dumps([old["id"], run.id]), time.time()))
            run.trace.add("script_made", name=name, goal=made["goal"], steps=len(made["steps"]))
            return name
        return None

    # -- using one ----------------------------------------------------------------------

    def usable(self, run: "Run") -> list[dict[str, Any]]:
        """Scripts this run may use: any that isn't broken, or in a lab run just the ones it was given."""
        k = run.knowledge
        out = []
        for x in self.all():
            said = k.says(f"script:{x['name']}")
            v = self.store.one("SELECT status FROM verdicts WHERE kind='script' AND item=? AND model=?", (x["name"], run.model.name))
            if said is None:
                said = k.mode == "live" and (v is None or v["status"] != "dropped") or k.mode == "proven" and v is not None and v["status"] == "kept"
            if said:
                out.append(x)
        return out

    def match(self, run: "Run") -> tuple[dict[str, Any], dict[str, str]] | None:
        goal = run.goal
        for x in self.usable(run):
            m = _pattern(x["goal"]).fullmatch(goal.strip())
            if m:
                return x, {k[1:]: v.strip() for k, v in m.groupdict().items()}
        return None

    def replay(self, run: "Run", script: dict[str, Any], values: dict[str, str]) -> tuple[bool, str]:
        """Do the steps through the gate. Stops at the first one that fails."""
        steps = _fill(script["steps"], [(f"{{{{{k}}}}}", v) for k, v in values.items()])
        said = []
        for n, st in enumerate(steps, 1):
            args = dict(st["args"])
            if st["target"]:
                try:
                    args["ref"] = run.find_again(st["tool"], st["target"])
                except ToolError as e:
                    return False, "\n".join([*said, f"{n}. {st['tool']}: could not find {st['target'].get('role')} {st['target'].get('name')!r}: {e}"])
            r = run._one(Call(f"script-{n}", st["tool"], args))
            said.append(f"{n}. {st['tool']} {clip(json.dumps(st['args'], ensure_ascii=False), 200)}: {'worked' if r.ok else 'FAILED'}: {clip(r.text, 600)}")
            if not r.ok:
                return False, "\n".join(said)
        return True, "\n".join(said)

    def try_exact(self, run: "Run") -> tuple[str, str] | None:
        """Start a job with its script. Gives a finished result only for a script that has proved itself."""
        got = self.match(run)
        if got is None:
            return None
        script, values = got
        run.used_script = script["name"]
        worked, bad = self.score(script["name"])
        ok, log = self.replay(run, script, values)
        if run.knowledge.mode == "live":
            self._note(script["name"], run.id, broke=not ok)
        run.trace.add("script", name=script["name"], ok=ok)
        if ok and worked >= 3 and not bad:
            from ..loop import Outcome
            run.outcome = Outcome(run.id, "done", "", ok=True, by="script")
            return "done", f"Done with the saved script {script['name']!r}, which has worked {worked} times before.\n{log}"
        if ok:
            run.script_note = (f"A saved script has just done these steps for you:\n{log}\n\nCheck that the result is really there and is what was asked for. "
                               "Then report. Do only what is missing.")
        else:
            run.script_note = (f"A saved script tried this job first and stopped part way:\n{log}\n\nThe steps that worked have been done, so look at how things "
                               "are now and carry on from there. Don't repeat them.")
        return None

    def hints(self, run: "Run") -> str:
        if run.used_script:
            return ""
        near = [x for x in self.usable(run) if x["status"] == "ready" and alike(re.sub(r"\{\{\d+\}\}", "", x["goal"]), run.goal) > 0.5]
        if not near:
            return ""
        return "Saved scripts that may fit (use run_script, with a value for each numbered blank):\n" + "\n".join(f"- {x['name']}: {x['goal']}" for x in near[:3])

    # -- keeping score ---------------------------------------------------------------------

    def _note(self, script: str, run_id: str, broke: bool) -> None:
        self.store.run("INSERT OR REPLACE INTO replays(run,script,broke,ok,at) VALUES(?,?,?,?,?)",
                       (run_id, script, int(broke), 0 if broke else None, time.time()))
        self._review(script)

    def settle(self, run_id: str, ok: bool) -> None:
        """A run that replayed a script turned out right or wrong. A replay that broke stays a failure, whoever fixed it after."""
        row = self.store.one("SELECT * FROM replays WHERE run=?", (run_id,))
        if row is not None and not row["broke"]:
            self.store.run("UPDATE replays SET ok=? WHERE run=?", (int(ok), run_id))
            self._review(row["script"])

    def score(self, script: str) -> tuple[int, int]:
        """How often it worked, and how many times in a row it has failed since."""
        rows = [r["ok"] for r in self.store.all("SELECT ok FROM replays WHERE script=? AND ok IS NOT NULL ORDER BY at", (script,))]
        streak = 0
        while streak < len(rows) and not rows[-1 - streak]:
            streak += 1
        return sum(rows), streak

    def _review(self, script: str) -> None:
        ok, bad = self.score(script)
        status = "broken" if bad >= 2 or (bad and not ok) else "ready" if ok else "new"
        self.store.run("UPDATE scripts SET status=? WHERE name=?", (status, script))

    # -- the model's own way in ---------------------------------------------------------------

    def tool(self) -> Tool:
        def run_script(run: "Run", name: str, values: list[str] | None = None) -> Out | str:
            x = next((x for x in self.all() if x["name"] == name), None)
            if x is None:
                raise ToolError(f"there is no saved script {name!r}")
            if len(values or []) != len(x["params"]):
                raise ToolError(f"{name} needs {len(x['params'])} value(s), for the blanks in: {x['goal']}")
            ok, log = self.replay(run, x, dict(zip(x["params"], values or [])))
            if run.knowledge.mode == "live":
                self._note(name, run.id, broke=not ok)
            if not ok:
                raise ToolError(f"the script stopped part way. Steps marked worked have been done:\n{log}")
            return log + "\n\nCheck that the result is right."

        return Tool("run_script", "Run a script saved from earlier runs of the same kind of job.",
                    {"name": s("Script name"), "values": {"type": "array", "items": {"type": "string"}, "description": "Values for the numbered blanks, in order"}},
                    run_script, ["name"])
