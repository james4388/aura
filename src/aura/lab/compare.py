"""Models and versions of Aura side by side, on the jobs they all did. No single score: each measure stands by itself."""

from __future__ import annotations

import csv
import io
import json
from collections import Counter, defaultdict
from math import comb
from statistics import median
from typing import Any

from .stats import interval

FEW = 20        # fewer jobs in common than this can only show very large differences


def load(store: Any, sides: tuple[str, ...] = ("bench",)) -> list[dict[str, Any]]:
    """The raw rows, everything measured spread out into columns. Old rows simply have fewer."""
    out = []
    for r in store.all(f"SELECT * FROM lab_runs WHERE side IN ({','.join('?' * len(sides))}) ORDER BY id", sides):
        d = json.loads(r.pop("data") or "{}")
        named = r.pop("model")
        out.append({**d, **r, "connection": named, "model": d.get("served") or d.get("model") or named})
    return out


def who(r: dict[str, Any]) -> tuple[str, str]:
    """One line of the table: a model with its settings, and a version of Aura."""
    extra = [x for x in (r.get("quantization"), r.get("runner"), f"effort {r['effort']}" if r.get("effort") not in (None, "", "default") else "", f"{r['loaded_context'] // 1000}k context" if r.get("loaded_context") else "") if x]
    return r["model"] + (f" ({', '.join(map(str, extra))})" if extra else ""), f"{r.get('aura', '?')} {r.get('commit') or r.get('code') or ''}".strip()


def sign_test(wins: int, losses: int) -> float:
    """How often a coin would split this unevenly or worse. Only jobs where the two differ count."""
    n = wins + losses
    return min(1.0, 2 * sum(comb(n, k) for k in range(max(wins, losses), n + 1)) / 2 ** n) if n else 1.0


def table(rows: list[dict[str, Any]]) -> dict[str, Any]:
    counted = [r for r in rows if not r.get("void")]
    groups: dict[tuple[str, str], dict[tuple[str, int, int], dict[str, Any]]] = defaultdict(dict)
    for r in counted:
        groups[who(r)][(r["job"], r["seed"], r.get("rev") or 1)] = r            # done twice: the newer one
    if not groups:
        return {"rows": [], "common": 0, "notes": ["Nothing to compare yet. Run: aura lab bench"]}
    common = set.intersection(*(set(g) for g in groups.values()))
    notes = []
    if len(groups) > 1 and any(set(g) != common for g in groups.values()):
        notes.append(f"Only the {len(common)} jobs that all of them did are compared.")
    if len({(r["job"], r.get("rev") or 1) for r in counted}) > len({r["job"] for r in counted}):
        notes.append("A practice job changed since some of these runs. Results from before and after are not compared with each other.")
    if (lost := len(rows) - len(counted)):
        notes.append(f"{lost} runs don't count: the model's server failed or the spending limit was reached.")
    out = []
    for (m, v), g in groups.items():
        rs = [g[c] for c in sorted(common)]
        if not rs:
            continue
        ok, spent = sum(bool(r["ok"]) for r in rs), sum(r["cost"] or 0 for r in rs)
        mid = lambda k: median([r[k] for r in rs if r.get(k) is not None] or [0])                                   # noqa: B023, E731
        with_steps = [r["steps"] / r["tools_steps"] for r in rs if r.get("tools_steps") and r["steps"]]
        per_job: dict[str, list[int]] = {}
        for r in rs:
            x = per_job.setdefault(r["job"].split("/")[0], [0, 0])
            x[0] += bool(r["ok"])
            x[1] += 1
        out.append({"model": m, "aura": v, "right": ok, "of": len(rs), "range": interval(ok, len(rs)), "cost": spent, "cost_per_right": spent / ok if ok else None, "seconds": mid("seconds"),
                    "model_seconds": mid("model_seconds"), "tool_seconds": mid("tool_seconds"), "steps": mid("steps"), "steps_vs_tools": median(with_steps) if with_steps else None,
                    "input": mid("input"), "output": mid("output"), "tool_errors": sum(r.get("tool_errors") or 0 for r in rs), "bad_calls": sum(r.get("bad_calls") or 0 for r in rs),
                    "first_right": sum(bool(r.get("first_ok", r["ok"])) for r in rs), "false_done": sum(bool(r.get("false_done")) for r in rs), "gave_up": sum(bool(r.get("gave_up")) for r in rs), "blocked": sum(r.get("stopped") or 0 for r in rs),
                    "off": rs[0].get("off") or [], "faults": dict(Counter(r.get("blame") or "unclear" for r in rs if not r["ok"])), "jobs": per_job, "_ok": {c: bool(g[c]["ok"]) for c in common}})
    out.sort(key=lambda r: (-r["right"], r["cost_per_right"] or 0, r["seconds"]))
    n = len(common)
    if len(out) > 1:
        best = out[0]
        for r in out[1:]:
            w = sum(best["_ok"][c] and not r["_ok"][c] for c in common)
            lose = sum(r["_ok"][c] and not best["_ok"][c] for c in common)
            p = min(1.0, sign_test(w, lose) * (len(out) - 1))      # several comparisons with one best: each has to be clearer
            r["call"] = f"behind the first line: it lost {w} jobs the first got right and won {lose}" if p < 0.05 else f"can't be told from the first line yet ({w} jobs to {lose})"
        if n < FEW:
            notes.append(f"{n} jobs in common are too few to call anything but a very large difference. Use --repeats for more.")
    notes += patterns(counted)
    for r in out:
        r.pop("_ok")
    return {"rows": out, "common": n, "notes": notes}


def patterns(rows: list[dict[str, Any]]) -> list[str]:
    """The same failure in the same place with different models points at what they share: Aura's own words and tools."""
    where: dict[str, dict[str, int]] = defaultdict(Counter)
    tried: dict[tuple[str, str], int] = Counter()
    for r in rows:
        tried[r["job"].split("/")[0], r["model"]] += 1
        if not r["ok"] and r.get("place") and r.get("blame") != "tool":
            where[r["place"]][r["model"]] += 1
    out = []
    for place, by in sorted(where.items()):
        often = [m for m, n in by.items() if n >= 2 and n * 2 >= tried[place.split(":")[0], m]]
        if len(often) >= 2:
            out.append(f"{len(often)} models fail in the same place ({place}). That points to Aura's instructions, not to the models: look there first.")
    return out


def text(t: dict[str, Any]) -> str:
    if not t["rows"]:
        return "\n".join(t["notes"])
    head = ["", "model", "Aura", "right", "true rate", "$ per right", "seconds", "of it tools", "steps", "x tools", "right before second look", "said done, wasn't", "gave up", "stopped", "fault"]
    body = []
    for n, r in enumerate(t["rows"], 1):
        lo, hi = r["range"]
        body.append([str(n), r["model"], r["aura"], f"{r['right']} of {r['of']}", f"{lo:.0%}-{hi:.0%}", "-" if r["cost_per_right"] is None else "free" if not r["cost"] else f"{r['cost_per_right']:.3f}", f"{r['seconds']:.0f}",
                     f"{r['tool_seconds']:.0f}", f"{r['steps']:g}", f"{r['steps_vs_tools']:.1f}" if r["steps_vs_tools"] else "-", str(r["first_right"]), str(r["false_done"]), str(r["gave_up"]), str(r["blocked"]),
                     ", ".join(f"{k} {v}" for k, v in sorted(r["faults"].items())) or "-"])
    wide = [max(len(x[c]) for x in [head, *body]) for c in range(len(head))]
    lines = ["  ".join(x[c].ljust(wide[c]) for c in range(len(head))).rstrip() for x in [head, *body]]
    jobs = sorted({j for r in t["rows"] for j in r["jobs"]})
    lines += ["", "Right, by kind of job:"] + [f"  {j:<14} " + "   ".join(f"{n}: {r['jobs'][j][0]} of {r['jobs'][j][1]}" for n, r in enumerate(t["rows"], 1) if j in r["jobs"]) for j in jobs]
    lines += [""] + [f"{n}. {r['model']}: {r['call']}." for n, r in enumerate(t["rows"], 1) if r.get("call")] + t["notes"]
    return "\n".join(lines)


def as_csv(rows: list[dict[str, Any]]) -> str:
    cols = list(dict.fromkeys(k for r in rows for k in r))
    out = io.StringIO()
    w = csv.DictWriter(out, cols, lineterminator="\n")
    w.writeheader()
    w.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v for k, v in r.items()} for r in rows)
    return out.getvalue()


__all__ = ["as_csv", "load", "patterns", "sign_test", "table", "text", "who"]
