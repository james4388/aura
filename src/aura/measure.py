"""What is measured about a run, on any computer and with any model.

Everything here is worked out from the run's own record, so a new measure can
be added later and applied to old runs. Nothing in it says who or where: no
names, no folders, no addresses.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import __version__
from .models.openai import near
from .prompts import os_name

if TYPE_CHECKING:
    from .loop import Run


def _said(cmd: list[str], cwd: Path | None = None) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=10, cwd=cwd, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


@lru_cache(maxsize=1)
def code() -> dict[str, str]:
    """Which Aura this is: its version, a fingerprint of its files, and the commit when it runs from a git folder."""
    here = Path(__file__).parent
    h = hashlib.sha256()
    for p in sorted(here.rglob("*")):
        if p.is_file() and p.suffix in (".py", ".js", ".json", ".ps1"):
            h.update(p.relative_to(here).as_posix().encode() + b"\0" + p.read_bytes().replace(b"\r\n", b"\n"))
    commit = ""
    top = here.parents[1]
    if (top / ".git").exists() and (top / "pyproject.toml").exists():
        commit = _said(["git", "rev-parse", "--short=8", "HEAD"], top)
        if commit and _said(["git", "status", "--porcelain", "--", "src"], top):
            commit += "+changes"
    return {"aura": __version__, "code": h.hexdigest()[:8], "commit": commit}


@lru_cache(maxsize=1)
def machine() -> dict[str, Any]:
    """The kind of computer, never which one."""
    kind = os.environ.get("PROCESSOR_ARCHITECTURE", "") if sys.platform == "win32" else platform.machine()      # platform would ask Windows' management service, which can take many seconds
    chip, ram = os.environ.get("PROCESSOR_IDENTIFIER", kind) if sys.platform == "win32" else platform.processor() or kind, 0
    if sys.platform == "darwin":
        chip = _said(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"]) or chip
        ram = int(_said(["/usr/sbin/sysctl", "-n", "hw.memsize"]) or 0)
    elif hasattr(os, "sysconf"):
        try:
            ram = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
        except (ValueError, OSError):
            pass
    system = f"macOS {platform.mac_ver()[0]}" if sys.platform == "darwin" else os_name() if sys.platform == "win32" else f"{platform.system()} {platform.release()}"
    return {"os": system, "machine": f"{kind}, {chip}", "memory_gb": round(ram / 2 ** 30), "python": platform.python_version()}


def prompt_version(run: "Run") -> str:
    """A fingerprint of everything Aura says to the model before the job: its instructions and the tools' descriptions."""
    from .prompts import HANDOVER, instructions
    text = json.dumps([instructions(run.without), HANDOVER, [[t.name, t.description, t.params, t.required] for t in run.tools.values()]], sort_keys=True, default=str)
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def describe(model: Any) -> dict[str, Any]:
    """The model and its settings, as far as they can change a result."""
    m = getattr(model, "inner", model)
    base = str(getattr(getattr(m, "http", None), "base", "") or "")
    where = "Anthropic" if getattr(m, "kind", "") == "claude" and not getattr(m, "azure", False) else near(base) or re.sub(r"^https?://", "", base).split("/")[0].rsplit(":", 1)[0]
    if getattr(m, "azure", False) or where.endswith(".azure.com"):
        where = "Azure"                              # the rest of that address is the person's own
    out = {"model": getattr(m, "model", "") or getattr(m, "name", ""), "provider": where, "api": getattr(m, "kind", ""), "effort": getattr(m, "effort", "") or "default",
           "max_output": getattr(m, "max_output", 0), "context": getattr(m, "context", 0), "vision": bool(getattr(m, "vision", False)), "tool_mode": getattr(m, "tool_mode", "native")}
    if getattr(m, "extra", None):
        out["extra"] = {k: v for k, v in m.extra.items() if isinstance(v, (int, float, bool, str))}
    out.update(getattr(m, "about", None) or {})      # for a local model: its quantization, and the context it was loaded with
    return out


def family(run: "Run") -> list["Run"]:
    """A run and its helpers."""
    return [run, *(r for child, _, _ in run.children.values() for r in family(child))]


def facts(run: "Run") -> dict[str, Any]:
    """Everything measured about one run and its helpers."""
    rows = [r for x in family(run) for r in x.trace.rows()]
    tools = [r for r in rows if r["kind"] == "tool"]
    calls = [r for r in rows if r["kind"] in ("think", "model_call")]
    good = [c for c in calls if not c.get("error")]
    use = lambda k: sum((c.get("usage") or {}).get(k) or 0 for c in calls)                                    # noqa: E731
    faults = [r.get("fault") for r in tools]
    served = sorted({c["served"] for c in good if c.get("served")})
    roles: dict[str, dict[str, Any]] = {}            # who did how much of it, when several models share a job
    for c in good:
        r = roles.setdefault(c.get("role") or "work", {"calls": 0, "input": 0, "output": 0, "seconds": 0.0, "cost": 0.0})
        u = c.get("usage") or {}
        r["calls"] += 1
        for k in ("input", "output", "cost"):
            r[k] = round(r[k] + (u.get(k) or 0), 6)
        r["seconds"] = round(r["seconds"] + (c.get("seconds") or 0), 2)
    known = [c.get("retries") for c in good if c.get("retries") is not None]
    again = sum(1 for a, b in zip(tools, tools[1:]) if not a["ok"] and b["tool"] == a["tool"])
    return {
        **code(), "prompt": prompt_version(run), **machine(), **describe(run.model), "served": ", ".join(served),
        "input": use("input"), "output": use("output"), "cached": use("cached"), "written": use("written"), "cost": round(use("cost"), 6), "roles": roles,
        "steps": sum(x.steps for x in family(run)), "model_calls": len(good), "model_errors": len(calls) - len(good), "model_retries": sum(known) if known else None,
        "model_seconds": round(sum(c.get("seconds") or 0 for c in calls), 2), "tool_seconds": round(max(0.0, sum(r.get("seconds") or 0 for r in tools) - run.gate.waited), 2),
        "waited_seconds": round(run.gate.waited, 2),
        "tool_calls": len(tools), "tool_errors": sum(not r["ok"] and not r.get("denied") for r in tools), "tool_retries": again, "tool_bugs": sum("bug" in r for r in tools),
        "bad_calls": sum(bool(f) for f in faults), "unreadable_calls": faults.count("unreadable"), "unknown_tools": faults.count("unknown tool"), "wrong_arguments": faults.count("wrong arguments"),
        "peak_context": max((int((c.get("usage") or {}).get("input") or 0) for c in good), default=0), "fresh_starts": sum(r["kind"] == "fresh_start" for r in rows),
        "pictures": sum(r.get("pictures") or 0 for r in tools), "helpers": len(family(run)) - 1,
        "asked": run.gate.asked, "reviews": run.gate.reviews, "review_seconds": round(run.gate.review_seconds, 2), "asking": run.gate.mode(), "risky": sum(bool(r.get("risks")) for r in tools), "blocked": sum(bool(r.get("denied")) for r in tools),
        "lessons": len(run.lessons_shown), "skills": len(run.used_skills), "script": run.used_script, "off": sorted(run.cfg.off), "without": sorted(run.without),
    }


__all__ = ["code", "describe", "facts", "family", "machine", "prompt_version"]
