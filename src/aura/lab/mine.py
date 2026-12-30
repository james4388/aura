"""Your own practice jobs: a ``.toml`` file each in ``~/.aura/jobs``, with an optional folder of files to start from.

    goal = "Make summary.txt with the total of sales.csv"
    files = "sales"                 # a folder next to this file, copied fresh for every run
    set = "trial"                   # practice, trial or exam

    [[check]]
    file = "summary.txt"
    has = "1,204"                   # or: is = "exact text", same_as = "a file in the expected folder", gone = true

    [[check]]
    answer_has = "1,204"            # what the report must say

``aura lab save RUN`` writes one from a job you accepted, when everything it
touched was files in its own folder.
"""

from __future__ import annotations

import json
import re
import shutil
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ..config import _toml
from ..trace import Trace
from .jobs import SPLITS, Job, Task, World

if TYPE_CHECKING:
    from ..agent import Aura


def _flat(text: str) -> str:
    return "\n".join(x.rstrip() for x in text.replace("\r\n", "\n").strip().split("\n"))


def _wrong(folder: Path, base: Path, c: dict[str, Any], answer: str) -> str:
    if "answer_has" in c:
        return "" if str(c["answer_has"]).lower() in answer.lower() else f"the report doesn't say {c['answer_has']!r}"
    p = folder / c["file"]
    if c.get("gone"):
        return "" if not p.exists() else f"{c['file']} is still there"
    if not p.is_file():
        return f"there is no {c['file']}"
    if "same_as" in c:
        a, b = p.read_bytes(), (base / c["same_as"]).read_bytes()
        try:
            return "" if _flat(a.decode()) == _flat(b.decode()) else f"{c['file']} isn't as expected"
        except UnicodeDecodeError:
            return "" if a == b else f"{c['file']} isn't as expected"
    text = p.read_text(encoding="utf-8", errors="replace")
    if "is" in c:
        return "" if _flat(text) == _flat(str(c["is"])) else f"{c['file']} isn't as expected"
    return "" if str(c.get("has", "")).lower() in text.lower() else f"{c['file']} doesn't have {c['has']!r}"


def load(f: Path) -> Job:
    d = tomllib.loads(f.read_text(encoding="utf-8"))
    if not d.get("goal") or not d.get("check"):
        raise ValueError(f"{f.name} needs a goal and at least one [[check]]")
    if d.get("set", "trial") not in SPLITS:
        raise ValueError(f"{f.name}: set must be one of {', '.join(SPLITS)}")

    def build(w: World, split: str) -> Task:
        if d.get("files"):
            shutil.copytree(f.parent / d["files"], w.folder, dirs_exist_ok=True)
        return Task(d["goal"], lambda answer: next((x for c in d["check"] if (x := _wrong(w.folder, f.parent, c, answer))), ""), allow=frozenset(d.get("allow", ["delete"])))
    return Job(f.stem, d.get("set", "trial"), "files", build, tuple(d.get("tags", [])), mine=True, fixed=True, about=d.get("run", ""),
               steps=json.loads((f.parent / d["steps"]).read_text(encoding="utf-8")) if d.get("steps") else None)


def my_jobs(folder: Path) -> list[Job]:
    return [load(f) for f in sorted(folder.glob("*.toml"))] if folder.is_dir() else []


def save(aura: "Aura", run_id: str, name: str = "", split: str = "trial") -> Path:
    """Turn an accepted run into a practice job that can be done again from the same start."""
    row = aura.store.get_run(run_id)
    if row is None:
        raise ValueError(f"there is no run {run_id}")
    if row["outcome"] != "ok" or row["outcome_by"] not in ("person", "you"):
        raise ValueError("say first that this run did what you asked (aura good RUN), so the lab knows what right looks like")
    home = aura.cfg.home / "runs" / run_id
    rows = Trace(home).rows()
    start = next(r for r in rows if r["kind"] == "start")
    base = Path(start["folder"])
    used = {r["tool"] for r in rows if r["kind"] == "tool" and r["ok"]}
    if (outside := {t for t in used if t.startswith(("browser_", "desktop_", "mcp_")) or t in ("fetch_page", "hand_over")}):
        raise ValueError(f"this run used {', '.join(sorted(outside))}, and a real site or app can't be put back to how it was. Only jobs on files can be saved")
    end = next((r for r in reversed(rows) if r["kind"] == "files"), None)
    if end is None:
        raise ValueError("this run has no record of the files it started from")
    slug = re.sub(r"[^a-z0-9]+", "-", (name or row["goal"])[:50].lower()).strip("-") or "job"
    folder = aura.cfg.home / "jobs"
    dst, k = folder / slug, 2
    while dst.exists():
        dst, k = folder / f"{slug}-{k}", k + 1
    shutil.copytree(home / "before", dst / "start") if (home / "before").exists() else (dst / "start").mkdir(parents=True)
    checks = []
    for rel in end["changed"]:
        now = base / rel
        if not now.exists():
            checks.append({"file": rel, "gone": True})
            continue
        (dst / "expected" / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(now, dst / "expected" / rel)
        checks.append({"file": rel, "same_as": f"{dst.name}/expected/{rel}"})
    if not checks:
        raise ValueError("this run changed no files, so there is nothing to check a new try against. Write the job by hand with answer_has")
    # the calls that did it, so the tools can be tried alone later
    steps = [[r["tool"], {k: v.replace(str(base), "{folder}") if isinstance(v, str) else v for k, v in r["args"].items()}] for r in rows if r["kind"] == "tool" and r["ok"]]
    (dst / "steps.json").write_text(json.dumps(steps, ensure_ascii=False, indent=1), encoding="utf-8")
    text = [f"goal = {_toml(row['goal'])}", f"files = {_toml(dst.name + '/start')}", f"set = {_toml(split)}", f"run = {_toml(run_id)}", f"steps = {_toml(dst.name + '/steps.json')}", ""]
    for c in checks:
        text += ["[[check]]", *(f"{k} = {_toml(v)}" for k, v in c.items()), ""]
    f = folder / f"{dst.name}.toml"
    f.write_text("\n".join(text), encoding="utf-8")
    return f


def records(lab: Any, to: Path, *more: Path, most: int = 300) -> int:
    """The records of this model's lab runs in one zip, for someone else to read: what the jobs showed and what the model did, and nothing about whose computer it was."""
    import gzip
    import zipfile

    from ..check import scrub
    from ..trace import redact
    rows = lab.store.all("SELECT id, trial, side, job, seed, ok, detail, data FROM lab_runs WHERE model=? AND side!='tools' ORDER BY id DESC LIMIT ?", (lab.model_name, most))
    n = 0
    with zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED) as z:
        index = []
        for r in rows:
            d = json.loads(r.pop("data") or "{}")
            f = lab.cfg.home / "lab" / str(d.get("record") or "none")
            index.append({**r, **{k: v for k, v in d.items() if k != "machine"}})
            if f.is_file():
                with gzip.open(f, "rt", encoding="utf-8") as fh:
                    z.writestr(f"runs/{f.name.removesuffix('.gz')}", redact(scrub(fh.read())))
                n += 1
        z.writestr("runs.json", redact(scrub(json.dumps(index, indent=1, ensure_ascii=False, default=str))))
        for p in more:
            z.write(p, p.name)
    return n

