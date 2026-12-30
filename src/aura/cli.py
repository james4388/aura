"""The ``aura`` command."""

from __future__ import annotations

import argparse
import json
import os
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .agent import Aura
from .config import PRESETS, Config, home, save_key, write_config
from .gate import Approval, Decision
from .models import ModelError

BOLD, DIM, RED, GREEN, OFF = ("\033[1m", "\033[2m", "\033[31m", "\033[32m", "\033[0m") if sys.stdout.isatty() and os.environ.get("NO_COLOR") is None else ("",) * 5


class Terminal:
    """The person, at a terminal. Runs work in the background; questions come to the main thread."""

    def __init__(self) -> None:
        self.asks: "queue.Queue[tuple[Callable[[], Any], queue.Queue[Any]]]" = queue.Queue()

    def _main(self, fn: Callable[[], Any]) -> Any:
        box: "queue.Queue[Any]" = queue.Queue()
        self.asks.put((fn, box))
        return box.get()

    def approve(self, a: Approval) -> Decision:
        def show() -> Decision:
            print(f"\n{BOLD}Aura wants to: {a.summary}{OFF}\n  It {a.why()}.")
            if a.details.strip():
                print("\n".join("  | " + x for x in a.details.strip().splitlines()[:15]))
            more = ", a = yes and don't ask again for this in this job" if a.can_remember else ""
            got = input(f"  y = yes, n = no{more}, or type a note: ").strip()
            low = got.lower()
            if low in ("y", "yes"):
                return Decision(True)
            if low in ("a", "always") and a.can_remember:
                return Decision(True, remember=True)
            if low in ("n", "no", "", "a"):
                return Decision(False)
            ok = input("  Go ahead with that note? y or n: ").strip().lower() in ("y", "yes")
            return Decision(ok, note=got)
        return self._main(show)

    def ask(self, run: str, question: str, options: list[str]) -> str:
        def show() -> str:
            print(f"\n{BOLD}{question}{OFF}")
            for n, o in enumerate(options, 1):
                print(f"  {n}. {o}")
            got = input("  > ").strip()
            return options[int(got) - 1] if got.isdigit() and 1 <= int(got) <= len(options) else got
        return self._main(show)

    def watch(self, thread: threading.Thread, stop: Callable[[], None], say: Callable[[str], None]) -> None:
        """Answer questions until the run is over. Ctrl+C offers to say something or stop."""
        stopping = False
        while thread.is_alive():
            try:
                try:
                    fn, box = self.asks.get(timeout=0.2)
                except queue.Empty:
                    continue
                try:
                    box.put(fn())
                except EOFError:
                    box.put(Decision(False, "nobody is here to approve this", by="nobody") if fn.__qualname__.startswith("Terminal.approve") else "")
            except KeyboardInterrupt:
                if stopping:
                    raise
                try:
                    text = input("\nPaused for you. Type something to tell Aura, or press Enter to stop it: ").strip()
                except (EOFError, KeyboardInterrupt):
                    text = ""
                if text:
                    say(text)
                else:
                    stopping = True
                    stop()
                    print("Stopping...")


def _short(args: dict[str, Any]) -> str:
    text = ", ".join(str(v) for v in args.values() if v not in (None, "", False))
    text = " ".join(text.split())
    return text if len(text) < 100 else text[:99] + "…"


def show(run: str, r: dict[str, Any]) -> None:
    k = r["kind"]
    if k == "think" and r["text"] and r["calls"]:
        print(f"{DIM}{r['text']}{OFF}")
    elif k == "doing":
        pass
    elif k == "tool":
        mark = f"{GREEN}✓{OFF}" if r["ok"] else f"{RED}✗{OFF}"
        print(f"  {mark} {r['tool']} {DIM}{_short(r['args'])}{OFF}" + ("" if r["ok"] else f"\n    {r['result'].splitlines()[0][:200] if r['result'] else ''}"))
    elif k == "lessons":
        print(f"{DIM}  (using {len(r['ids'])} lesson{'s' if len(r['ids']) != 1 else ''} from earlier jobs){OFF}")
    elif k == "learned" and r["lessons"]:
        for x in r["lessons"]:
            print(f"{DIM}  Something to remember, not proven yet: when {x['when']}: {x['do']}{OFF}")
    elif k == "script_made":
        print(f"{DIM}  Saved the steps as a script: {r['name']}{OFF}")
    elif k == "helper":
        print(f"  + helper {r['name']}: {_short({'t': r['task']})}")


def _go(aura: Aura, person: Terminal, run: Any) -> int:
    out: list[Any] = []
    t = threading.Thread(target=lambda: out.append(run.execute()), daemon=True)
    t.start()
    person.watch(t, run.stop, run.say)
    o = out[0]
    cost = f", ${o.usage.cost:.2f}" if o.usage.cost else ""
    print(f"\n{o.answer}\n\n{DIM}{o.status} after {o.steps} steps, {o.usage.input + o.usage.output:,} tokens{cost}. Run {o.run}{OFF}")
    if o.status == "done":
        print(f"{DIM}Was it right? aura good, or: aura bad \"what was wrong\"{OFF}")
    return 0 if o.status == "done" else 1


# -- commands -------------------------------------------------------------------------------------------


def cmd_setup(a: argparse.Namespace) -> int:
    h = home()
    print(f"Aura {__version__}. Settings go in {h}.\n\nWhich model should do the work?")
    names = list(PRESETS)
    about = {"claude": "Claude, paid by use", "openai": "OpenAI, paid by use", "ollama": "a model on this computer, through Ollama", "lmstudio": "a model on this computer, through LM Studio",
             "vllm": "your own server (vLLM and others)", "openrouter": "many models, paid by use", "gemini": "Google Gemini"}
    for n, x in enumerate(names, 1):
        print(f"  {n}. {x}: {about[x]}")
    got = a.model or input("> ").strip() or "1"
    kind = names[int(got) - 1] if got.isdigit() and 1 <= int(got) <= len(names) else got
    if kind not in PRESETS:
        print(f"I don't know {kind!r}. Pick one of: {', '.join(names)}")
        return 2
    d = dict(PRESETS[kind])
    if not a.yes:
        d["model"] = input(f"Model name [{d['model']}]: ").strip() or d["model"]
        if kind in ("vllm", "lmstudio", "ollama"):
            d["base_url"] = input(f"Address [{d['base_url']}]: ").strip() or d["base_url"]
            d["vision"] = input("Can it see pictures? y or n [n]: ").strip().lower().startswith("y")
        ws = input(f"Folder it may work in freely [{Path.home() / 'Aura'}]: ").strip()
    else:
        ws = ""
    if d.get("key_env") and not os.environ.get(d["key_env"]) and not a.yes:
        import getpass
        key = getpass.getpass(f"Your {d['key_env']} (it isn't shown; Enter to add it later): ").strip()
        if key:
            save_key(h, d["key_env"], key)
    f = write_config(h, Path(ws).expanduser() if ws else Path.home() / "Aura", {kind: d}, {"main": kind})
    print(f"\nWritten: {f}\nNext: aura check, then: aura run \"your first job\", or aura app for the window.")
    return 0


def _aura(person: Any = None, listener: Any = None) -> Aura:
    return Aura(Config.load(), person, listener)


def cmd_run(a: argparse.Namespace) -> int:
    p = Terminal()
    aura = _aura(p, show)
    try:
        goal = " ".join(a.goal) or sys.stdin.read()
        return _go(aura, p, aura.new_run(goal, **({"folder": Path(a.folder).resolve()} if a.folder else {})))
    finally:
        aura.close()


def cmd_chat(a: argparse.Namespace) -> int:
    p = Terminal()
    aura = _aura(p, show)
    last = ""
    print("Tell Aura what to do. Start with + to go on from the last job. Ctrl+D ends.")
    try:
        while True:
            try:
                text = input(f"\n{BOLD}>{OFF} ").strip()
            except (EOFError, KeyboardInterrupt):
                print()
                return 0
            if not text:
                continue
            run = aura.resume(last, text[1:].strip()) if text.startswith("+") and last else aura.new_run(text)
            last = run.id
            _go(aura, p, run)
    finally:
        aura.close()


def _last(aura: Aura, given: str | None) -> str:
    row = aura.store.get_run(given) if given else aura.store.one("SELECT * FROM runs WHERE parent IS NULL ORDER BY started DESC")
    if row is None:
        raise SystemExit(f"There is no run {given}." if given else "No runs yet.")
    return row["id"]


def cmd_resume(a: argparse.Namespace) -> int:
    p = Terminal()
    aura = _aura(p, show)
    try:
        return _go(aura, p, aura.resume(_last(aura, a.run), " ".join(a.say)))
    finally:
        aura.close()


def cmd_runs(a: argparse.Namespace) -> int:
    aura = _aura()
    for r in aura.store.all("SELECT * FROM runs WHERE parent IS NULL ORDER BY started DESC LIMIT ?", (a.n,)):
        ok = {"ok": f"{GREEN}right{OFF}", "bad": f"{RED}wrong{OFF}"}.get(r["outcome"], "")
        print(f"{r['id']}  {r['status']:<8} {ok:<5} {r['steps'] or 0:>3} steps  {_short({'g': r['goal']})}")
    return 0


def cmd_show(a: argparse.Namespace) -> int:
    from .trace import Trace
    aura = _aura()
    rid = _last(aura, a.run)
    print(f"{BOLD}{aura.store.get_run(rid)['goal']}{OFF}")                                # type: ignore[index]
    for r in Trace(aura.cfg.home / "runs" / rid).rows():
        show(rid, r)
        if a.full and r["kind"] == "tool":
            print("\n".join("      " + x for x in r["result"].splitlines()[:40]))
        if r["kind"] == "end":
            print("\n" + r["answer"])
    return 0


def cmd_verdict(a: argparse.Namespace) -> int:
    aura = _aura()
    rid, note = _last(aura, a.run), " ".join(getattr(a, "what", []) or [])
    aura.verdict(rid, a.ok, note)
    print("Noted." if a.ok else "Noted, and I'll learn from it." if note else "Noted. Tell me what was wrong and I can learn from it: aura bad \"...\"")
    for x in aura.store.all("SELECT * FROM lessons WHERE run=? AND dropped='' ORDER BY id DESC LIMIT 3", (rid,)) if not a.ok else []:
        print(f"  Not proven yet: when {x['situation']}: {x['advice']}")
    aura.close()
    return 0


def cmd_tasks(a: argparse.Namespace) -> int:
    from .store import task_lines
    print(task_lines(_aura().store.tasks(open_only=not a.all)))
    return 0


def _model_name(aura: Aura) -> str:
    try:
        return aura.cfg.model_name()
    except ModelError:
        return ""


def cmd_lessons(a: argparse.Namespace) -> int:
    aura = _aura()
    if a.drop:
        aura.lessons.drop(a.drop)
        print(f"Dropped lesson {a.drop}.")
        return 0
    name = _model_name(aura)
    word = {"kept": f"{GREEN}proven{OFF}", "dropped": f"{RED}dropped{OFF}", "unclear": "not enough evidence", "new": "not tested"}
    rows = aura.lessons.all(name)
    for x in rows:
        if x["status"] != "dropped" or a.all:
            print(f"{x['id']}. [{word[x['status']]}] When {x['situation']}: {x['advice']}" + (f"\n   {DIM}{x['why']}{OFF}" if x["why"] else ""))
    print(f"\n{len(rows)} lessons; the marks are for {name or 'no model yet'}. Test them with: aura lab test" if rows else "No lessons yet.")
    return 0


def cmd_scripts(a: argparse.Namespace) -> int:
    aura = _aura()
    if a.drop:
        aura.store.run("UPDATE scripts SET status='broken' WHERE name=?", (a.drop,))
        print(f"Dropped the script {a.drop}.")
        return 0
    for x in aura.scripts.all(live=False):
        ok, bad = aura.scripts.score(x["name"])
        print(f"{x['name']} [{x['status']}] worked {ok} times{f', failed the last {bad}' if bad else ''}: {x['goal']}")
    return 0


def cmd_skills(a: argparse.Namespace) -> int:
    aura = _aura()
    print(aura.skills.catalog() or f"No skills yet. Put a folder with a SKILL.md in {aura.cfg.home / 'skills'}.")
    for p in aura.skills.problems:
        print(f"{RED}{p}{OFF}")
    return 0


def _money_ok(lab: Any, runs: tuple[int, int], yes: bool) -> bool:
    """Say what it may cost, and get a yes before spending anything."""
    each, known = lab.per_run()
    lo, hi = runs
    many = f"{lo}" if lo == hi else f"{lo} to {hi}"
    if not each:
        print(f"{many} practice runs with {lab.model_name}. It costs nothing per run.")
        return True
    top = min(hi * each, lab.limit)
    print(f"{many} practice runs with {lab.model_name}, about ${each:.2f} each ({'from earlier runs' if known else 'a rough guess'}): ${min(lo * each, lab.limit):.2f} to ${top:.2f}. "
          f"It stops by itself at ${lab.limit:.2f} (change with --limit).")
    return yes or input("Go on? y or n: ").strip().lower() in ("y", "yes")


def cmd_lab(a: argparse.Namespace) -> int:
    from .lab.run import Lab
    if a.what == "selftest":
        from .lab import selftest
        cfg = Config.load()
        rows = selftest.planted(cfg, lambda s: print("  " + s))
        text = selftest.report(rows, selftest.odds())
        print("\n" + text)
        return 0 if all(r["ok"] is not False for r in rows) else 1
    aura = _aura()
    try:
        if a.what == "save":
            from .lab.mine import save
            f = save(aura, _last(aura, a.item[0] if a.item else None), a.name or "", a.set)
            print(f"Saved as a practice job: {f}")
            return 0
        kw: dict[str, Any] = {}
        if a.standin:
            from .lab.standin import StandIn
            kw = {"make_model": lambda j, s, k: StandIn(f"{j.name}/{s}/{sorted(k.plus)}"), "model_name": "stand-in", "standin": True}
            print("Using the stand-in program. These results say nothing about a real model.")
            aura._models = {"main": StandIn(0)}
        lab = Lab(aura, limit=a.limit, workers=a.workers, say=print, **kw)
        if a.family:
            lab.jobs = [j for j in lab.jobs if j.family in a.family]
        if a.what == "jobs":
            for j in lab.jobs:
                print(f"{j.name:<22} {j.kind:<8} {j.about.splitlines()[0] if j.about and not j.mine else 'yours' if j.mine else ''}")
            return 0
        if a.what == "practice":
            if not _money_ok(lab, lab.estimate("practice", repeats=a.repeats), a.yes):
                return 1
            new, got = lab.practice(a.repeats)
            print(f"\nRight in {sum(r.ok for r in got)} of {len(got)}. New lessons to test: {', '.join(map(str, new)) or 'none'}. ${lab.spent:.2f} spent.")
            return 0
        if a.what == "test":
            items = [x if ":" in x else f"lesson:{x}" for x in a.item] or [f"lesson:{x['id']}" for x in aura.lessons.all(lab.model_name) if x["status"] in ("new", "unclear")]
            if not items:
                print("Nothing waits to be tested.")
                return 0
            if not _money_ok(lab, lab.estimate("test", items=len(items)), a.yes):
                return 1
            for it in items:
                print(f"\n{BOLD}{it}{OFF}")
                status, why, _ = lab.test(it)
                print({"kept": "Kept", "dropped": "Dropped", "unclear": "Can't tell yet", "untested": "Not tested"}[status] + f": {why}")
            print(f"\n${lab.spent:.2f} spent.")
            return 0
        if a.what == "score":
            if not _money_ok(lab, lab.estimate("score", repeats=a.repeats), a.yes):
                return 1
            s = lab.score(a.repeats)
            pc = lambda r: f"{r[0]:.0%} to {r[1]:.0%}"                                               # noqa: E731
            print(f"\nExam jobs, {s['pairs']} pairs, {s['model']}{' (a stand-in, not a model)' if s['standin'] else ''}")
            print(f"  with what it learned: right in {s['with']} (true rate likely {pc(s['with_range'])}), {s['tokens_with']:,} tokens each")
            print(f"  with nothing learned: right in {s['without']} (true rate likely {pc(s['without_range'])}), {s['tokens_without']:,} tokens each")
            for n, (w, o, k) in sorted(s["jobs"].items()):
                print(f"    {n:<20} {w} and {o} of {k}")
            print({"kept": "The learning helps.", "dropped": "The learning makes it worse.", "unclear": "Not enough evidence yet that the learning helps or hurts."}[s["verdict"]] + f" ${s['cost']:.2f} spent.")
            f = aura.cfg.home / "scores.jsonl"
            with f.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"at": time.strftime("%Y-%m-%d %H:%M"), **s}) + "\n")
            return 0
    finally:
        aura.close()
    return 2


def cmd_check(a: argparse.Namespace) -> int:
    from .check import Check, write
    if a.permissions:
        from .desktop.hands import open_desktop
        missing = open_desktop(strict=True).sys.ask()
        print("\n".join(missing) if missing else "Aura has the permissions it needs.")
        return 3 if missing else 0
    cfg = Config.load()
    print("Checking this computer. A small practice window and a hidden browser will open and close. Please leave the mouse alone for a minute or two.\n")
    rep = Check(cfg).run()
    f = write(rep, Path(a.report).resolve() if a.report else cfg.home / "check-report.json")
    print(f"\n{rep['passed']} passed, {rep['failed']} failed. The report is in {f}")
    return 0 if not rep["failed"] else 1


def cmd_app(a: argparse.Namespace) -> int:
    from .app.server import serve
    return serve(Config.load(), port=a.port, open_it=not a.no_open)


def main(argv: list[str] | None = None) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")       # older Windows consoles
    p = argparse.ArgumentParser(prog="aura", description="Aura: an agent that works on your own computer.")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd")

    def add(name: str, fn: Callable[[argparse.Namespace], int], text: str) -> argparse.ArgumentParser:
        c = sub.add_parser(name, help=text, description=text)
        c.set_defaults(fn=fn)
        return c

    c = add("setup", cmd_setup, "Pick a model and a folder to work in.")
    c.add_argument("--model", help="One of: " + ", ".join(PRESETS))
    c.add_argument("--yes", action="store_true", help="Take the defaults and ask nothing")
    c = add("run", cmd_run, "Do one job.")
    c.add_argument("goal", nargs="*")
    c.add_argument("--folder", help="Work in this folder instead of the workspace")
    add("chat", cmd_chat, "Give jobs one after another in the terminal.")
    c = add("app", cmd_app, "Open Aura's window in your browser.")
    c.add_argument("--port", type=int, default=0)
    c.add_argument("--no-open", action="store_true")
    c = add("resume", cmd_resume, "Pick up a run that stopped, or add to one that finished.")
    c.add_argument("run", nargs="?")
    c.add_argument("say", nargs="*")
    c = add("runs", cmd_runs, "List earlier runs.")
    c.add_argument("-n", type=int, default=20)
    c = add("show", cmd_show, "Show what a run did.")
    c.add_argument("run", nargs="?")
    c.add_argument("--full", action="store_true")
    c = add("good", cmd_verdict, "Say a run did what you asked.")
    c.add_argument("run", nargs="?")
    c.set_defaults(ok=True)
    c = add("bad", cmd_verdict, "Say what a run got wrong. Aura learns from it.")
    c.add_argument("what", nargs="*")
    c.add_argument("--run")
    c.set_defaults(ok=False)
    c = add("tasks", cmd_tasks, "Show the task list.")
    c.add_argument("--all", action="store_true")
    c = add("lessons", cmd_lessons, "Show what Aura learned, and whether it is proven.")
    c.add_argument("--drop", type=int)
    c.add_argument("--all", action="store_true")
    c = add("scripts", cmd_scripts, "Show saved scripts.")
    c.add_argument("--drop")
    add("skills", cmd_skills, "Show skills.")
    c = add("lab", cmd_lab, "The test lab: practice, test lessons with and without, score.")
    c.add_argument("what", choices=["jobs", "selftest", "practice", "test", "score", "save"])
    c.add_argument("item", nargs="*", help="test: lesson numbers, script:NAME or skill:NAME. save: a run")
    c.add_argument("--limit", type=float, default=5.0, help="Most dollars to spend, default 5")
    c.add_argument("--repeats", type=int, default=3)
    c.add_argument("--workers", type=int, default=1, help="Jobs at the same time, default 1")
    c.add_argument("--family", action="append", help="Only this kind of job")
    c.add_argument("--standin", action="store_true", help="Use the stand-in program instead of a model")
    c.add_argument("--yes", action="store_true", help="Don't ask before spending up to the limit")
    c.add_argument("--name", help="save: what to call the job")
    c.add_argument("--set", default="trial", choices=["practice", "trial", "exam"])
    c = add("check", cmd_check, "See whether Aura works on this computer. No model needed.")
    c.add_argument("--permissions", action="store_true", help="on a Mac: have macOS ask for the permissions still missing, and stop there")
    c.add_argument("--report", help="Where to write the report")
    a = p.parse_args(argv)
    if not a.cmd:
        if not Config.load().models:
            p.print_help()
            print("\nStart with: aura setup")
            return 0
        a = p.parse_args(["app"])
    try:
        return a.fn(a)
    except (ModelError, ValueError, KeyError) as e:
        print(f"{RED}{e.args[0] if e.args else e}{OFF}", file=sys.stderr)
        return 1




