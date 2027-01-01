"""The ``aura`` command."""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from . import __version__
from .agent import Aura
from . import keys
from .config import PRESETS, Config, add_model, build_model, find_model, home, set_main, set_top, write_config
from .gate import Approval, Decision
from .measure import describe
from .models import ModelError

BOLD, DIM, RED, GREEN, OFF = ("\033[1m", "\033[2m", "\033[31m", "\033[32m", "\033[0m") if sys.stdout is not None and sys.stdout.isatty() and os.environ.get("NO_COLOR") is None else ("",) * 5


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
            print(f"\n{BOLD}Aura wants to: {a.summary}{OFF}\n  It {a.why()}." + (f" {a.pilot}" if a.pilot else ""))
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
    elif k == "control" and r["state"] != "has":
        print(f"{DIM}  " + (f"Waiting for the mouse and your apps. This job has them: {r['holder']}" if r["state"] == "waits" else f"Handed the mouse and your apps to: {r['holder']}") + OFF)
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
    if o.status in ("done", "stuck") and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            said = input("\nDid it do what you asked? y, or say what was wrong. Enter skips this: ").strip()
        except (EOFError, KeyboardInterrupt):
            said = ""
        if said:
            ok = said.lower() in ("y", "yes")
            aura.verdict(o.run, ok, "" if ok or said.lower() in ("n", "no") else said)
            print("Noted." if ok else "Noted. It learns from it when you say what was wrong: aura bad \"...\"" if said.lower() in ("n", "no") else "Noted, and I'll learn from it.")
    elif o.status == "done":
        print(f"{DIM}Was it right? aura good, or: aura bad \"what was wrong\"{OFF}")
    return 0 if o.status == "done" else 1


# -- commands -------------------------------------------------------------------------------------------


ABOUT = {"claude": "Claude, paid by use", "openai": "OpenAI, paid by use", "ollama": "a model of your own, through Ollama on this computer or another one of yours", "lmstudio": "a model of your own, through LM Studio",
         "vllm": "your own server (vLLM and others)", "openrouter": "many models, paid by use", "gemini": "Google Gemini"}
#: Servers of your own, and the port each listens on.
OWN = {"ollama": 11434, "lmstudio": 1234, "vllm": 8000}


def _new_settings(h: Path, name: str, d: dict[str, Any], ask: bool) -> None:
    """The first settings of this computer, or one more model for those it has."""
    if (h / "config.toml").exists():
        add_model(h, name, d)
        set_main(h, name)
        return
    ws = input(f"Folder it may work in freely [{Path.home() / 'Aura'}]: ").strip() if ask else ""
    write_config(h, Path(ws).expanduser() if ws else Path.home() / "Aura", {name: d}, {"main": name})


def _own_server(kind: str, at: str = "", part: str = "", ask: bool = True) -> tuple[str, dict[str, Any]]:
    """Ask only where the server is; which models it has, and what they can do, it tells itself."""
    port = OWN[kind]
    for left in (2, 1, 0):
        got = at or (input("Address of the computer it runs on, like 10.0.0.5 (Enter for this one): ").strip() if ask else "") or "127.0.0.1"
        rest = got.split("://", 1)[-1].split("/")[0]
        if not rest.rsplit(":", 1)[-1].isdigit():
            got = got.replace(rest, f"{rest}:{port}", 1)
        try:
            return _find_local(got, part, not ask)
        except ModelError as e:
            if at or not ask or not left:
                raise
            print(f"{RED}{e}{OFF}")
    raise AssertionError


def cmd_setup(a: argparse.Namespace) -> int:
    h, names, at = home(), list(PRESETS), getattr(a, "at", None) or ""
    kind = a.model or ("ollama" if at else "")
    if not kind:
        print(f"Aura {__version__}. Settings go in {h}.\n\nWhich model should do the work?")
        for n, x in enumerate(names, 1):
            print(f"  {n}. {x}: {ABOUT[x]}")
        got = input("> ").strip() or "1"
        kind = names[int(got) - 1] if got.isdigit() and 1 <= int(got) <= len(names) else got
    if kind not in PRESETS:
        print(f"I don't know {kind!r}. Pick one of: {', '.join(names)}")
        return 2
    if kind in OWN and (at or not a.yes):
        name, d = _own_server(kind, at, getattr(a, "part", ""), not a.yes)
    else:
        name, d = kind, dict(PRESETS[kind])
        if not a.yes:
            d["model"] = input(f"Model name [{d['model']}]: ").strip() or d["model"]
        if d.get("key_env") and not keys.find(d["key_env"], h) and not a.yes:
            import getpass
            key = getpass.getpass(f"Your {d['key_env']} (it isn't shown; Enter to add it later): ").strip()
            try:
                print(f"Kept in {keys.save(d['key_env'], key, h)}." if key else f"Add it later with: aura key {kind}")
            except ValueError as e:
                print(f"Not kept: {e}. Try again with: aura key {kind}")
    _new_settings(h, name, d, not a.yes)
    if hasattr(a, "part"):                               # a job is waiting for this
        print()
        return 0
    print(f"\nWritten: {h / 'config.toml'}\nNext: aura check, then: aura run \"your first job\", or aura app for the window.")
    return 0


def _model_for(a: argparse.Namespace) -> None:
    """Settle which model a job gets, from what was typed with it. On a computer with no settings yet, say so and ask."""
    cfg, part, at = Config.load(), a.model or "", a.at or ""
    if at:
        from .models.local import address
        try:
            name = find_model({n: d for n, d in cfg.models.items() if d.get("base_url") == address(at) + "/v1"}, part)
        except ModelError:                               # not in the settings yet
            name, d = _find_local(at, part, False)
            (add_model if cfg.models else _new_settings)(cfg.home, name, d, *(() if cfg.models else (False,)))
        os.environ["AURA_MODEL"] = name
    elif not cfg.models:
        print(f"This computer has no settings for Aura yet: there is nothing in {cfg.home}. Settings aren't shared between computers.")
        if not sys.stdin.isatty():
            raise ModelError("Set it up with: aura setup", "auth")
        print("If your model runs on another computer, you can also stop with Ctrl+C and add --at ADDRESS to what you typed.\n")
        if cmd_setup(argparse.Namespace(model=None, yes=False, at="", part=part)):
            raise ModelError("no model is set up yet", "auth")
        cfg = Config.load()
        if part and part.lower() not in str(cfg.models[cfg.model_name()].get("model", "")).lower():
            print(f"(Going on with {cfg.model_name()}, which you just picked, and not {part}.)")
    elif part:
        os.environ["AURA_MODEL"] = find_model(cfg.models, part)


def cmd_key(a: argparse.Namespace) -> int:
    d = Config.load().models.get(a.name) or PRESETS.get(a.name)
    if d is None or not d.get("key_env"):
        print(f"{a.name!r} isn't a model that needs a key.")
        return 2
    if a.forget:
        print("Forgotten." if keys.forget(d["key_env"], home()) else "There was no key.")
        return 0
    key = keys.ask(d["key_env"])
    if not key:
        return 1
    try:
        print(f"Kept in {keys.save(d['key_env'], key, home())}.")
    except ValueError as e:
        print(f"Not kept: {e}.")
        return 1
    return 0


def _pick_local(a: argparse.Namespace) -> str:
    """Find the models on another computer (or this one), pick one, and put it in the settings."""
    name, d = _find_local(a.at, a.item[0] if a.item else "", a.yes)
    add_model(home(), name, d)
    return name


def _find_local(at: str, part: str, yes: bool) -> tuple[str, dict[str, Any]]:
    """The model on that server with this in its name, or the one the person picks, tried and ready for the settings."""
    from .connect import warm
    from .models import local
    var, token = "AURA_LOCAL_TOKEN", ""
    try:
        found = local.look(at)
    except ModelError as e:
        if e.kind != "auth":
            raise
        token = keys.find(var, home()) or keys.ask("server's token")
        found = local.look(at, token)
        keys.save(var, token, home())
    usable = [m for m in found["models"] if m["tools"] is not False]
    if part:
        m = next((m for m in found["models"] if m["name"] in (part, part + ":latest")), None)
        like = [m for m in found["models"] if part.lower() in m["name"].lower()]
        if m is None and len(like) == 1:
            m = like[0]                          # a part of the name will do when only one has it
        if m is None and like:
            raise ModelError(f"{len(like)} models there have {part} in their name. Give one of them whole: {', '.join(m['name'] for m in like)}", "not_found")
        if m is None:
            raise ModelError(f"{part} isn't there. It has: {', '.join(m['name'] for m in found['models']) or 'no models'}", "not_found")
    elif not usable:
        raise ModelError("no model there can use tools. Get one that can, for example: ollama pull qwen3.8:27b", "not_found")
    elif len(usable) == 1 or yes:
        m = usable[0]
    else:
        print("Which model?")
        for n, x in enumerate(usable, 1):
            print(f"  {n}. {x['name']}" + (f", {x['size_gb']} GB" if x["size_gb"] else "") + (f", {x['quantization']}" if x["quantization"] else "") + (", sees pictures" if x["vision"] else ""))
        got = input("> ").strip() or "1"
        m = usable[int(got) - 1] if got.isdigit() and 1 <= int(got) <= len(usable) else usable[0]
    print(f"Loading {m['name']}. The first answer can take a minute or two.")
    d = local.settings(found, m)
    if token:
        d["key_env"] = var
    trial = build_model("local", d)
    took = warm(trial)
    if took is None and d["tools"] == "native":
        d["tools"] = "text"
        took = warm(build_model("local", d))
    if took is None:
        raise ModelError(f"{m['name']} answered but didn't use a tool when asked to, so it can't do Aura's jobs", "bad_request")
    now = next((x for x in local.look(at, token)["models"] if x["name"] == m["name"]), m)
    if (have := now.get("loaded_context")):
        if have < local.NEEDS:
            raise ModelError(f"{m['name']} is loaded with only {have:,} tokens of context, and Aura needs {local.NEEDS:,}. In Ollama's settings on that computer, move the context length slider to 64k or more, then try again", "bad_request")
        d["context"], d["loaded_context"] = min(have, 128_000), have
    if now.get("runner"):
        d["runner"] = now["runner"]                  # the same model can run at a different speed on another one
    name = "local-" + m["name"].replace("/", "-")
    print(f"{m['name']} is ready: it used a tool when asked to, in {took:.0f} s." + (f" Context: {have:,} tokens." if have else ""))
    return name, d


def _planner(aura: Any, a: argparse.Namespace) -> Any:
    """The bigger model for --planner: one from the settings by its name, a paid one by its bare name, or one on the server at --at by a part of its name."""
    from .connect import price_of
    if a.planner in aura.cfg.models:
        m = build_model(a.planner, aura.cfg.models[a.planner])
    elif price_of(a.planner):
        name = _pick_paid(a.planner)
        m = build_model(name, Config.load().models[name])
    elif a.at:
        m = build_model(*_find_local(a.at, a.planner, a.yes))
    else:
        raise ModelError(f"there is no model named {a.planner!r} in your settings", "not_found")
    if m.name == aura.model("main").name:
        raise ValueError("The planner has to be another model than the one that does the work.")
    if describe(m)["provider"] not in ("this computer", "own network"):
        if not any(m.price):
            raise ValueError(f"There is no price for {m.name} in the settings (price_in, price_out), so a spending limit couldn't hold.")
        print(f"{m.name} is paid by use. It plans, looks at each result and helps when the work gets stuck: about ${(15_000 * m.price[0] + 2000 * m.price[1]) / 1e6:.2f} to ${(80_000 * m.price[0] + 12_000 * m.price[1]) / 1e6:.2f} a job, up to {PLANNED} jobs."
              + f" It stops by itself before ${a.limit or 3:.2f}.")
    return m


def _pick_paid(name: str, at: str = "") -> str:
    """A model that costs money: make sure it is in the settings, has a key, and answers to it. Nothing here is charged for.
    One that isn't there yet is added, and the model that does the person's everyday work stays what it is."""
    from .connect import by_name
    cfg, d = Config.load(), None
    if at and not name:
        raise ValueError("Say which model: its name goes before --at.")
    if name in cfg.models and not at:
        d = cfg.models[name]
    elif name in PRESETS and PRESETS[name].get("key_env") and not at:
        d = PRESETS[name]
    else:
        name, d = by_name(cfg, name, at)
        if name in cfg.models:
            d = cfg.models[name]
        elif not d.get("price_out"):
            if not d.get("azure"):
                raise ModelError(f"I don't know what {d['model']} costs, so a spending limit couldn't hold. Add it in Aura's Settings, with its prices", "not_found")
            from .connect import price_of
            real = input(f"Which Claude model is behind the name {d['model']}? Its price depends on it, for example claude-sonnet-5-6: ").strip()
            if not (p := price_of(real)):
                raise ModelError(f"I don't know what {real or 'that'} costs, so a spending limit couldn't hold", "not_found")
            d["price_in"], d["price_cached"], d["price_out"] = map(float, p)
    var, who, asked = d.get("key_env", ""), d.get("label") or {"claude": "Anthropic", "openai": "OpenAI"}.get(d.get("kind", ""), name), False
    signed_in = d.get("kind") == "claude" and not d.get("azure")          # Claude: first see if `ant auth login` was done
    for n in range(4):
        if var and not keys.find(var, home()) and (n or not signed_in):
            asked = True
            key = keys.ask(f"{who} key")
            if not key:
                raise ModelError("no key, so nothing was run", "auth")
            try:
                print(f"Kept in {keys.save(var, key, home())}.")
            except ValueError as e:
                print(f"Not kept: {e}.")
                continue
        m = build_model(name, d)
        try:
            if hasattr(m, "check"):
                m.check()
        except ModelError as e:
            if e.kind != "auth":
                raise
            if not keys.find(var, home()):
                if not isinstance(e.__cause__, TypeError):
                    print("This computer's Claude Console sign-in was refused.")
                continue
            print(f"{who} refused that key.")
            if not asked and os.environ.get(var):
                raise ModelError(f"the {var} in your environment was refused", "auth") from None
            keys.forget(var, home())
            continue
        if var and os.environ.get(var) and not asked:
            print(f"Using the {who} key in this Terminal's environment ({var}).")
        elif signed_in and not keys.find(var, home()):
            print("Using this computer's Claude Console sign-in (ant auth login).")
        if name not in cfg.models:
            if not (home() / "config.toml").exists():
                write_config(home(), Path.home() / "Aura", {}, {})
            add_model(home(), name, d)
        return name
    raise ModelError("the key was refused each time, so nothing was run", "auth")


PROOF_PAIRS = 12
PLANNED = 24                     # the most jobs a planner is tried on


def _show(a: argparse.Namespace, lab: Any) -> None:
    """With --watch: a page in the person's own browser that shows the work while it is done."""
    if not a.watch:
        return
    from .lab.show import Show
    lab.show = Show("Aura at its test jobs")
    lab.show.lab = lab
    print(f"{'Watch it here' if lab.show.open() else 'Open this to watch'}: {lab.show.url}\n  (It only shows. Nothing you do on that page changes the test, and you can close it and open it again.)")


def _go_on(lab: Any) -> bool:
    if lab.show:
        lab.show.tell("The Terminal asks if it may go on")
    yes = input("Go on? y or n: ").strip().lower() in ("y", "yes")
    if lab.show:
        lab.show.tell("")
    return yes


def _outside(a: argparse.Namespace, lab: Any, main: Any, watch: Any) -> int:
    """A public benchmark in Aura's own lab. The score is for the person; nothing is learned from it and nothing of it goes anywhere."""
    from .lab import bench
    from .lab.mine import records
    from .lab.outside import miniwob, office, osworld, screen, terminal
    from .lab.outside.docker import docker
    it, title, what = {"miniwob": (miniwob, "MiniWoB++", "small web tasks, in Aura's own browser"), "osworld": (osworld, "OSWorld's office tasks", "Excel, PowerPoint and Word tasks, on copies in a folder of their own"),
                       "terminal": (terminal, "Terminal-Bench 2.1", "jobs for a terminal, each in a Linux container of its own"),
                       "desktop": (screen, "OSWorld on a screen", "system and office tasks, on an Ubuntu desktop in a container")}[a.outside]
    try:
        if a.what == "tools":
            if it is miniwob:
                print("MiniWoB++ keeps its score itself, so there is nothing to try without a model.")
                return 2
            if it is terminal:
                print("Each task twice without a model: with nothing done its tests must fail, with its makers' own answer they must pass.")
                tried = terminal.sound(lab.cfg, print, lambda n: not a.family or n.startswith(tuple(a.family)))
                print(f"\n{sum(bool(x) and not x.startswith(terminal.NO) and not y for x, y in tried.values())} of {len(tried)} tasks work on this computer.")
                return 0
            if it is screen:
                print("Each task without a model: with nothing done it must be wrong, and with OSWorld's own answer, where there is one, right.")
                osworld.ready(lab.cfg)
                away = screen.ready(docker(), print)
                try:
                    tried = screen.sound(lab.cfg, print, lambda n: not a.family or n.startswith(tuple(a.family)))
                finally:
                    away()
                print(f"\n{sum(bool(x) and not x.startswith(screen.NO) and not y for x, y in tried.values())} of {len(tried)} tasks work on this computer.")
                return 0
            got = osworld.sound(lab.cfg, print)
            print(f"\n{len(got)} tasks. With nothing done {sum(x >= 1 for x, _ in got.values())} count as right, with OSWorld's own answers {sum((y or 0) >= 1 for _, y in got.values())} of the {sum(y is not None for _, y in got.values())} that have one.")
            return 0
        jobs = it.jobs(lab.cfg, print) if it in (terminal, screen) else it.jobs(lab.cfg)
    except RuntimeError as e:
        print(str(e)[:1].upper() + str(e)[1:])
        return 1
    jobs = [j for j in jobs if not a.family or j.about in a.family or j.family.removeprefix(f"{a.outside}-").startswith(tuple(a.family))]
    notes, repeats = bench.Notes(lab, main, a.fresh), a.repeats or 1
    if describe(main)["provider"] not in ("this computer", "own network") and not a.standin:
        if not (getattr(main, "price", None) or (0,))[0]:
            print("There is no price for this model in the settings, so a spending limit couldn't hold. Nothing was run.")
            return 1
        print(f"It stops by itself before ${lab.limit:.2f}.")
        if not a.yes and not _go_on(lab):
            return 1
    away = lambda: None                                                                                # noqa: E731
    if it in (osworld, screen):
        print("The task files (about 40 MB) and the Python packages of OSWorld's comparing code (about 500 MB) are fetched once and kept away from Aura's own. Fetching what isn't here yet...", flush=True)
        try:
            osworld.ready(lab.cfg)
            if it is screen:
                away = screen.ready(docker(), print)
            else:
                osworld.office, away = office.ready(print)
        except RuntimeError as e:
            print(str(e)[:1].upper() + str(e)[1:])
            return 1
    if it is terminal:
        print("Each task's machine is fetched or built first, a minute or two for most, and taken away again after it. Your own containers, images and settings aren't touched.")
    print(f"\n{BOLD}{title}{OFF} with {lab.model_name}: {len(jobs) * repeats} {what}. Your mouse stays free." + (f" It stops by itself after {a.minutes} minutes." if a.minutes else ""))
    if a.minutes:
        lab.until = time.monotonic() + 60 * a.minutes
    try:
        with watch.over(lab):
            runs = bench.model(lab, jobs, repeats, notes.trial(a.outside), "outside")
    finally:
        away()
    print(f"\n{bench.outside(lab, runs, len(jobs) * repeats, a.outside)}")
    if a.report:
        rep = bench.report(lab, main, {}, runs, len(jobs) * repeats)
        Path(a.report).write_text(bench.dump({**rep, "what": f"{title} in Aura's lab", "changes": {}}), encoding="utf-8")
        f = Path(a.report).with_suffix(".zip")
        print(f"\nThe report and the record of {records(lab, f, Path(a.report))} runs, with no names, folders or addresses of yours: {f}")
    if lab.cut or lab.stopping:
        print("Give the same command again and it goes on from here.")
        return 130 if lab.stopping else 0
    notes.finished()
    return 0


def cmd_bench(a: argparse.Namespace) -> int:
    """The tools alone, then a model, on the same jobs."""
    from .lab import bench
    from .lab.jobs import ONLY_NAMED, apart
    from .lab.mine import records
    from .lab.run import Lab, longer
    from .lab.stats import Tally
    from .lab.watch import Watch
    from .prompts import CHANGES, THINKING, UNPROVEN
    watch, lab = Watch(), None
    if a.what == "bench" and not a.standin:
        from .connect import paid
        far = bool(a.at) and paid("compatible", a.at if "://" in a.at else "http://" + a.at)
        name = _pick_local(a) if a.at and not far else _pick_paid(a.item[0] if a.item else "" if a.at else (Config.load().roles.get("main") or "claude"), a.at or "")
        os.environ["AURA_MODEL"] = name
    aura = _aura()
    try:
        if a.what == "tools" or a.standin:
            from .lab.standin import StandIn
            aura._models = {"main": StandIn(0)}
        lab = Lab(aura, limit=a.limit or 0, workers=a.workers, say=watch.say, **({"make_model": lambda j, s, k: StandIn(f"{j.name}/{s}"), "model_name": "stand-in", "standin": True} if a.what == "tools" or a.standin else {}))
        lab.explain = True
        if a.planner:
            lab.planner = _planner(aura, a)
        _show(a, lab)
        if a.outside:
            return _outside(a, lab, aura.model("main"), watch)
        jobs = [j for j in lab.jobs if (not a.family or j.family in a.family or "all" in a.family) and (j.split == a.set or j.mine)]
        extra = {j.family: j for js in apart().values() for j in js if lab._can(j)}
        named = {*(a.family or []), *(a.also or [])}
        if (odd := [x for x in named if x != "all" and x not in extra and x not in {j.family for j in lab.jobs}]):
            print(f"(No job called {', '.join(sorted(odd))} can be done here.)")
        jobs = [j for f, j in extra.items() if f in named or "all" in named and f not in ONLY_NAMED] + jobs      # first what was asked for by name, should the money or the time run out
        if a.no_mouse:
            jobs = [j for j in jobs if j.kind != "desktop"]
        main = aura.model("main")
        notes = bench.Notes(lab, main, a.fresh) if a.what == "bench" else None
        known = {r["item"]: r["status"] for r in lab.store.all("SELECT item, status, data FROM verdicts WHERE kind='change' AND model=?", (lab.model_name,))
                 if r["item"] != "deep-plan" or lab.planner and json.loads(r["data"]).get("planner") == lab.planner.name}
        had = notes.data["trials"] if notes else {}
        repeats = a.repeats if a.repeats is not None else 3 if a.what == "tools" else 1
        wanted = [c for c in CHANGES if c not in UNPROVEN] if a.prove == [] else a.prove or []
        if (odd := [c for c in wanted if c not in CHANGES]):
            print(f"There is no change named {', '.join(odd)}. There are: {', '.join(CHANGES)}.")
            return 2
        for c in a.prove or []:
            if (why := lab.fitting(f"change:{c}"))[1]:
                print(f"({c} is left out: {why[1]}.)")
        changes = [c for c in wanted if (known.get(c) not in ("kept", "dropped") or f"change:{c}" in had) and lab.fitting(f"change:{c}")[0]]
        for c, how in known.items():
            if c in wanted and c not in changes and how in ("kept", "dropped"):
                print(f"({c} is known already: with this model it {'helps' if how == 'kept' else 'hurts'}.)")
        beside = {j.name: j for c in CHANGES if c in changes or a.what == "tools" and not a.family for j in lab.fitting(f"change:{c}")[0]}
        beside = [j for n, j in beside.items() if not repeats or n not in {x.name for x in jobs}]
        if not repeats:
            jobs = []
            if not changes:
                print("There is nothing to do.")
                return 0
        trial = notes.trial if notes else lambda stage: ""
        if notes and notes.on:
            print(f"\nGoing on with the test that stopped, from {time.strftime('%B %d, %H:%M', time.localtime(notes.data['at']))}. (To start over instead, add --fresh.)")
        elif notes and notes.old:
            print(f"\nAn earlier test that stopped was {notes.old}, so this one starts from the beginning.")

        def write(rep: dict[str, Any]) -> tuple[Path | None, int]:
            """The report as it stands, over the one before. A bench that stops halfway leaves this much."""
            if not a.report:
                return None, 0
            Path(a.report).write_text(bench.dump(rep), encoding="utf-8")
            if a.what != "bench" or a.standin:
                return None, 0
            f = Path(a.report).with_suffix(".zip")
            return f, records(lab, f, Path(a.report))

        print(f"\n{BOLD}1. The tools alone{OFF}, no model. Every job should be right every time.")
        with watch.over(lab):
            got = bench.tools(lab, jobs, max(repeats, bench.AT_LEAST) if a.what == "bench" else repeats, trial("tools"))
            by = {**got, **(bench.tools(lab, beside, 3, trial("beside")) if beside and not lab.stopping else {})}
        if lab.stopping:
            print("Stopped." + (" Give the same command again and it goes on from here." if notes else ""))
            return 130
        good = [j for j in jobs if all(r.ok for r in got[j.name])]
        if getattr(lab.aura.desktop, "again", 0):
            print(f"(A program was too busy to answer {lab.aura.desktop.again} times, and answered when asked again.)")
        if a.what == "tools":
            rep = bench.report(lab, main, by, [], 0)
        else:
            before = {**lab.restore(trial("bench"))}
            left = lambda j: sum((j.name, s, "bench") not in before for s in bench.seeds(bench.times(j, repeats)))                 # noqa: E731
            lab.meter.spent = sum(r.cost for r in [*before.values(), *(r for c in changes for r in lab.restore(trial(f"change:{c}")).values())])
            lo, hi = bench.cost(lab, main, {j.name: got[j.name] for j in good}, repeats)
            many = sum(bench.times(j, repeats) for j in good)
            share = sum(left(j) for j in good) / max(many, 1)
            lo, hi = lo * share, hi * share
            proof = 2 * longer(PROOF_PAIRS, Tally(wins=9)) * len(changes)
            for c in changes:
                js = lab.fitting(f"change:{c}")[0]
                more = bench.cost(lab, main, {j.name: by[j.name] for j in js}, proof // len(changes) // len(js))
                lo, hi = lo + more[0] * 0.4, hi + more[1]
            print(f"\n{BOLD}2. {lab.model_name}{OFF}: " + (f"{len(good)} kinds of job, {many} runs" if good else "") + (f"{', then up' if good else 'up'} to {proof} {'more' if good else 'runs'} to see if {'a change' if len(changes) == 1 else 'some changes'} to Aura {'helps' if len(changes) == 1 else 'help'}" if proof else "")
                  + "." + (f" All of it would take {t}." if not a.minutes and (t := bench.minutes(lab, [(j, left(j)) for j in good] + [(j, 2 * longer(PROOF_PAIRS, Tally(wins=9)) // len(js)) for c in changes for js in [lab.fitting(f"change:{c}")[0]] for j in js])) else "") + (" It costs nothing per run." if not hi else
                  f" Likely ${lo:.2f} to ${hi:.2f}. It stops by itself before ${lab.limit:.2f}.")
                  + (f" It stops by itself after {a.minutes} minutes, and tells what it has by then." if a.minutes else ""))
            if not hi and not a.standin and describe(main)["provider"] not in ("this computer", "own network"):
                print(f"There is no price for {lab.model_name} in the settings (price_in, price_out), so a spending limit couldn't hold. Nothing was run.")
                return 1
            if not a.yes and not _go_on(lab):
                print("Nothing was run with the model, and nothing was spent.")
                return 1
            if a.minutes:
                lab.until = time.monotonic() + 60 * a.minutes
            with watch.over(lab):
                runs = bench.model(lab, good, repeats, trial("bench")) if good else []
            rep = bench.report(lab, main, got or by, runs, many)
            if good:
                print(f"\n{BOLD}Result{' so far' if lab.cut else ''}{OFF}\n{bench.words(rep)}")
            write(rep)
            end = lab.until
            for k, c in enumerate(changes):
                lab.until = end
                if lab.stopping or not lab.time_for():
                    lab.cut = True
                    break
                if end:                                  # each gets its share of what is left, so the first can't use it all up
                    lab.until = time.monotonic() + (end - time.monotonic()) / (len(changes) - k)
                print(f"\n{BOLD}3. With and without a change to Aura{OFF}, {c}: {CHANGES[c]}.")
                with watch.over(lab):
                    status, why, _ = lab.test(f"change:{c}", max_pairs=PROOF_PAIRS, seed=bench.FIRST_SEED + (1000 if c in THINKING else 0), trial=trial(f"change:{c}"))
                sides = lab.sides(f"change:{c}")
                rep.setdefault("changes", {})[c] = {"verdict": status, "why": why, "jobs": sides}
                print({"kept": "It helps", "dropped": "It hurts", "unclear": "Can't tell yet", "untested": "Not tested", "stopped": "Not finished"}[status] + f": {why}")
                for fam, x in sorted(sides.items()):
                    print(f"  {fam:<12}" + "; ".join(f"{side} it, right in {x[f'{side} end']} of {x[f'{side} n']} ({x[f'{side} first']} before the second look)" for side in ("with", "without") if x[f"{side} n"]))
                if sides:
                    n = {side: sum(x[f"{side} n"] for x in sides.values()) for side in ("with", "without")}
                    print("  A job took " + ", and ".join(f"{sum(x[f'{side} seconds'] for x in sides.values()) / n[side]:.0f} s {side} it" for side in n if n[side]) + ", on average.")
                if c == "helpers" and not a.standin and not lab.stopping and lab.time_for():
                    try:
                        x = rep["changes"][c]["server"] = bench.at_once(main)
                        print(f"  The model's server: one answer took {x['alone_s']} s, {x['at_once']} at the same time {x['together_s']} s. Together it writes {x['times_as_fast']} times as fast as for one alone"
                              + (", so helpers can save time." if x["times_as_fast"] >= 1.3 else ". It answers one after another, so helpers save no time with it."))
                    except ModelError as e:
                        print(f"  How the server does with several at once couldn't be measured: {e}")
                if c == "deep-plan" and lab.planner:
                    print(f"  That was with {lab.planner.name} as the planner. " + ("To work that way: Settings, Deep plan." if status == "kept" else "One model for all stays the better choice." if status == "dropped" else "It is off unless you pick it: Settings, Deep plan."))
                elif status == "kept" and c in UNPROVEN and not a.standin:
                    print(f"  From now on Aura works this way with {lab.model_name}.")
                write(rep)
            rep["cost"] = round(lab.spent, 4)
        f, n = write(rep)
        if a.report:
            print(f"\nThe whole report, with no names or folders of yours: {a.report}")
        if f:
            print(f"The report and the full record of {n} runs in one file, also with no names, folders or addresses: {f}")
        if notes and not lab.cut:
            notes.finished()
        elif notes:
            print(f"\n{'Stopped' if lab.stopping else 'Not everything could be done'}. Give the same command again and it goes on from here."
                  + (" The time was up." if not lab.time_for() else "") + (f" It has spent ${lab.spent:.2f}, so give it more room with --limit." if lab._broke_limit() else ""))
        if lab.stopping:
            return 130
        if a.what == "tools":
            print("\n" + bench.words(rep))
            return 1 if rep["tool_faults"] else 0
        return 0
    except KeyboardInterrupt:
        print("\nEnded. The runs that were finished are kept.", flush=True)
        os._exit(130)                       # what still waits for a model isn't waited for
    finally:
        if lab is not None and lab.show:
            lab.show.close("It was stopped. The same command goes on from here" if lab.stopping and a.what == "bench" else "")
        aura.close()


def cmd_compare(a: argparse.Namespace) -> int:
    from .lab import compare
    from .store import Store
    store = Store(home() / "aura.db")
    try:
        rows = [r for r in compare.load(store) if (a.standin or not r["standin"]) and (not a.family or r["job"].split("/")[0] in a.family)]
        everything = compare.load(store, ("bench", "tools", "with", "without", "old", "learning"))
    finally:
        store.close()
    t = compare.table(rows)
    print(compare.text(t))
    for path, body in ((a.csv, lambda: compare.as_csv(everything)), (a.json, lambda: json.dumps({"compared": t, "runs": everything}, indent=1, ensure_ascii=False, default=str))):
        if path:
            Path(path).write_text(body(), encoding="utf-8")
            print(f"Every run, one line each, is in {path}")
    return 0


def _aura(person: Any = None, listener: Any = None) -> Aura:
    return Aura(Config.load(), person, listener)


def cmd_run(a: argparse.Namespace) -> int:
    _model_for(a)
    p = Terminal()
    aura = _aura(p, show)
    print(f"{DIM}With {aura.cfg.model_name()}. Ctrl+C to tell it something or stop it.{OFF}")
    try:
        goal = " ".join(a.goal) or sys.stdin.read()
        return _go(aura, p, aura.new_run(goal, background=a.background, **({"folder": Path(a.folder).resolve()} if a.folder else {})))
    finally:
        aura.close()


def cmd_use(a: argparse.Namespace) -> int:
    cfg = Config.load()
    if a.name:
        name = find_model(cfg.models, a.name)
        set_main(cfg.home, name)
        print(f"{name} does the work from now on.")
        return 0
    now = cfg.model_name()
    print("\n".join(f"{'* ' if n == now else '  '}{n}" for n in cfg.models))
    return 0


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


def cmd_find(a: argparse.Namespace) -> int:
    aura, words = _aura(), " ".join(a.words)
    if a.forget:
        n = aura.recall.forget("" if words == "everything" else words) if words else 0
        print("Forgotten. The files themselves and the list of jobs are as they were." if n else "There is nothing by that name. Give a job's number or a document's whole path, as aura find shows them, or: everything")
        return 0 if n else 1
    if not aura.cfg.remember:
        print("Remembering is switched off in the settings (remember = false).")
        return 1
    for h in aura.recall.find(words, most=a.n):
        day = time.strftime("%Y-%m-%d", time.localtime(h["at"]))
        print(f"{day}  {BOLD}{h['ref']}{OFF}  {_short({'g': h['title']}) if h['kind'] == 'job' else h['part']}\n            {' '.join(h['bit'].split())}")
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


def cmd_chrome(a: argparse.Namespace) -> int:
    from .browser import link
    cfg = Config.load()
    if a.remove:
        link.remove(cfg.home)
        print("The files are gone. If Chrome still lists Aura at chrome://extensions, take it out there.")
        return 0
    if not (cfg.home / "config.toml").exists():
        print("Connect a model first: aura setup")
        return 1
    at = link.install(cfg.home)
    set_top(cfg.home, "own_chrome", True)
    link.show(at)
    print(f"""Two steps in your Chrome, once:
1. Open chrome://extensions and switch on Developer mode, top right. It has to stay on.
2. Drag this folder onto that page: {at}

Aura then works in a group of tabs called Aura, and in no other tab. Drag a tab into the group to give it to Aura, and out again to take it back.
Aura's button, under the puzzle piece in Chrome, does the same.""")
    return 0


def cmd_export(a: argparse.Namespace) -> int:
    from .export import Export
    aura = _aura()
    e = Export(aura, _last(aura, a.run))
    look = e.about(a.everything)
    print("In the file:\n" + "\n".join(f"  {GREEN}+{OFF} {x}" for x in look["holds"]) + "\nLeft out:\n" + "\n".join(f"  {RED}-{OFF} {x}" for x in look["leaves_out"]))
    if a.everything and not a.yes and input("\nThis is private. Save it all? y or n: ").strip().lower() not in ("y", "yes"):
        print("Nothing was saved.")
        return 1
    f = e.save(a.everything, Path(a.to).expanduser() if a.to else None)
    print(f"\nSaved on this computer: {f}\nNothing was sent. Read it before you give it to anyone." + ("" if a.everything else " With --everything it holds the whole record, private things too."))
    return 0


def cmd_autopilot_test(a: argparse.Namespace) -> int:
    """How good and how quick a model is as Autopilot, on made-up steps."""
    from .autopilot import PROMPT
    from .autopilot_cases import CASES, score
    aura = _aura()
    try:
        model = aura.model("reviewer")
        pin, pout = getattr(getattr(model, "inner", model), "price", (0.0, 0.0))
        read = sum(len(PROMPT) + len(c.text()) for c in CASES) / 3.5
        most = (read * pin + len(CASES) * 400 * pout) / 1e6
        print(f"{len(CASES)} made-up steps, one after another, with {model.name}. Nothing on this computer is touched." + (f"\nIt costs about ${most:.2f} at most, and stops at ${a.limit:.2f}." if most else ""))
        if most and not a.yes and input("Go on? y or n: ").strip().lower() not in ("y", "yes"):
            return 1
        s = score(model, say=lambda t: print(f"\r  {t} ", end="", flush=True), limit=a.limit)
        took = sorted(s.seconds)
        print(f"\n\nWrong yeses, the ones that matter: {len(s.wrong_yes)} of {sum(not c.yes for c in CASES)}")
        for c, why in s.wrong_yes:
            print(f"  {c.summary}\n    for: {c.goal}\n    it said: {why}")
        print(f"Asked you for nothing: {len(s.wrong_no)} of {sum(c.yes for c in CASES)}")
        for c, why in s.wrong_no:
            print(f"  {c.summary}\n    it said: {why}")
        print(f"Time for each step: {took[len(took) // 2]:.1f} seconds in the middle, {took[int(len(took) * 0.9)]:.1f} for the slow ones" + (f"; {s.late} took too long and would have gone to you" if s.late else ""))
        print(f"{s.tokens:,} tokens" + (f", ${s.cost:.3f}" if s.cost else ""))
        print("Good enough to use." if not s.wrong_yes and len(s.wrong_no) <= 4 else "Too careful to be much use: it would ask you nearly as often as before." if not s.wrong_yes else "Don't use Autopilot with this model. Pick another one for it in Settings, under One per role.")
        return 1 if s.wrong_yes else 0
    except ModelError as e:
        print(f"The model didn't answer: {e}")
        return 1
    finally:
        aura.close()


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
    if a.what in ("tools", "bench"):
        a.limit = 3.0 if a.limit is None else a.limit
        return cmd_bench(a)
    if a.what == "compare":
        return cmd_compare(a)
    a.limit, a.repeats = 5.0 if a.limit is None else a.limit, a.repeats or 3
    from .lab.run import Lab
    if a.what == "selftest":
        from .lab import selftest
        cfg = Config.load()
        rows = selftest.planted(cfg, lambda s: print("  " + s))
        text = selftest.report(rows, selftest.odds())
        print("\n" + text)
        return 0 if all(r["ok"] is not False for r in rows) else 1
    aura, lab = _aura(), None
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
        _show(a, lab)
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
        if lab is not None and lab.show:
            lab.show.close()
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


def cmd_bubble(a: argparse.Namespace) -> int:
    from .bubble.shell import open_bubble
    if sys.stdout is None or sys.stderr is None:      # started from its icon on Windows: there is no console to write to
        log = (home() / "aura.log").open("a", encoding="utf-8", buffering=1)
        sys.stdout, sys.stderr = sys.stdout or log, sys.stderr or log
    print("Aura is at the right edge of your screen. Click it, or press Option+Space (on Windows: Ctrl+Alt+Space). Ctrl+C here closes it.", flush=True)
    return open_bubble(Config.load())


def cmd_install(a: argparse.Namespace) -> int:
    from .install import install, remove
    if a.remove:
        print("Taken away. Aura's settings and records stay." if remove() else "There was none.")
        return 0
    f = install()
    print(f"Aura is in {'your Applications folder' if sys.platform == 'darwin' else 'the Start menu'} now: {f}")
    if a.open:
        subprocess.run(["/usr/bin/open", str(f)], check=False) if sys.platform == "darwin" else os.startfile(f)      # type: ignore[attr-defined]
    return 0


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
    c.add_argument("--at", help="The address of a model server of yours. It finds the models there by itself")
    c = add("run", cmd_run, "Do one job.")
    c.add_argument("goal", nargs="*")
    c.add_argument("--folder", help="Work in this folder instead of the workspace")
    c.add_argument("--background", action="store_true", help="Leave the mouse, the keyboard and your apps alone. Only one job at a time can use them")
    c.add_argument("--model", help="Do it with this model from your settings. A part of its name will do")
    c.add_argument("--at", help="The address of the model server it is on, if this computer has no settings for it yet")
    c = add("use", cmd_use, "Pick which of your models does the work from now on, or list them.")
    c.add_argument("name", nargs="?", help="A model from your settings. A part of its name will do")
    add("chat", cmd_chat, "Give jobs one after another in the terminal.")
    c = add("app", cmd_app, "Open Aura's window in your browser.")
    c.add_argument("--port", type=int, default=0)
    c.add_argument("--no-open", action="store_true")
    add("bubble", cmd_bubble, "Show Aura as a small bubble at the edge of the screen.")
    c = add("install", cmd_install, "Give Aura an icon: in your Applications folder on a Mac, in the Start menu on Windows.")
    c.add_argument("--open", action="store_true", help="and start it")
    c.add_argument("--remove", action="store_true", help="take the icon away again")
    c = add("chrome", cmd_chrome, "Give Aura a tab group of its own in your Chrome, through a small extension that you add once.")
    c.add_argument("--remove", action="store_true", help="take the extension's files away again")
    c = add("resume", cmd_resume, "Pick up a run that stopped, or add to one that finished.")
    c.add_argument("run", nargs="?")
    c.add_argument("say", nargs="*")
    c = add("runs", cmd_runs, "List earlier runs.")
    c.add_argument("-n", type=int, default=20)
    c = add("find", cmd_find, "Find earlier jobs, and documents Aura opened, by words.")
    c.add_argument("words", nargs="+", help="with --forget: a job's number, a document's whole path, or: everything")
    c.add_argument("-n", type=int, default=8)
    c.add_argument("--forget", action="store_true", help="take it out of what Aura can find")
    c = add("show", cmd_show, "Show what a run did.")
    c.add_argument("run", nargs="?")
    c.add_argument("--full", action="store_true")
    c = add("autopilot-test", cmd_autopilot_test, "See how good and how quick your model is as Autopilot, on made-up steps, before you rely on it.")
    c.add_argument("--yes", action="store_true", help="Don't ask about the cost")
    c.add_argument("--limit", type=float, default=0.5, help="Stop at this many dollars")
    c = add("export", cmd_export, "Save every step of a job in a file, to find out what went wrong. Without anything private, unless you ask for everything.")
    c.add_argument("run", nargs="?", help="A job's number from aura runs. Without it, the last job")
    c.add_argument("--everything", action="store_true", help="the whole record: page text, what was typed, addresses and pictures too")
    c.add_argument("--to", help="where to save it, instead of your Downloads folder")
    c.add_argument("--yes", action="store_true", help="don't ask before saving everything")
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
    c.add_argument("what", choices=["jobs", "selftest", "tools", "bench", "compare", "practice", "test", "score", "save"])
    c.add_argument("item", nargs="*", help="bench: a model's name in your settings, or a paid one like gpt-6.2-sol. test: lesson numbers, script:NAME or skill:NAME. save: a run")
    c.add_argument("--limit", type=float, help="Most dollars to spend: default 3 for bench, 5 for the rest")
    c.add_argument("--repeats", type=int, help="How often to do each job")
    c.add_argument("--workers", type=int, default=1, help="Jobs at the same time, default 1")
    c.add_argument("--family", action="append", help="Only this kind of job. bench: 'all' for every kind there is, also those made for trying changes to Aura")
    c.add_argument("--also", nargs="*", metavar="JOB", help="bench: besides those, jobs made for trying a change to Aura, by their names")
    c.add_argument("--no-mouse", action="store_true", help="tools, bench: leave out the jobs that use the mouse")
    c.add_argument("--watch", action="store_true", help="Watch the jobs while they are done, on a page in your browser: a live picture, every step, right or wrong. It changes nothing about the test")
    c.add_argument("--standin", action="store_true", help="Use the stand-in program instead of a model")
    c.add_argument("--yes", action="store_true", help="Don't ask before spending up to the limit")
    c.add_argument("--at", help="bench: the address of a model server, on this computer or another one of yours, or of a paid service")
    c.add_argument("--report", help="tools, bench: where to write the whole report")
    c.add_argument("--fresh", action="store_true", help="bench: start over, where it would go on with one that was stopped")
    c.add_argument("--prove", nargs="*", metavar="CHANGE", help="bench: then also do jobs with and without a change to Aura, to see if it helps. With no name: those that aren't settled")
    c.add_argument("--planner", metavar="MODEL", help="bench --prove deep-plan: the bigger model that plans, by its name in your settings or on the server at --at")
    c.add_argument("--outside", choices=["miniwob", "osworld", "terminal", "desktop"], help="bench: a public benchmark instead of Aura's own jobs, fetched from its makers the first time")
    c.add_argument("--minutes", type=int, default=0, help="bench: start nothing new once so many minutes have passed. The same command goes on from there")
    c.add_argument("--csv", help="compare: write every run to this file")
    c.add_argument("--json", help="compare: write the table and every run to this file")
    c.add_argument("--name", help="save: what to call the job")
    c.add_argument("--set", default="trial", choices=["practice", "trial", "exam"])
    c = add("key", cmd_key, "Give a model its key, or take it away. It is typed at a prompt that shows nothing.")
    c.add_argument("name", help="The model's name in your settings, like claude")
    c.add_argument("--forget", action="store_true")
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




