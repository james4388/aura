"""What the window's settings show and change: models, who does what, the folder, and what macOS has to allow."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from .. import connect, keys
from ..browser import link
from ..browser.chrome import _port_of
from ..config import Config, remove_model, set_role, set_top
from ..models.openai import near
from ..recall import there

if TYPE_CHECKING:
    from .server import App

ROLES = ("main", "planner", "checker", "helper", "learner", "reviewer")
_PRIVACY = {"Accessibility": "Privacy_Accessibility", "Screen Recording": "Privacy_ScreenCapture"}


def _type(d: dict[str, Any]) -> str:
    """The form's type for a model that was set up some other way."""
    return d.get("type") or {"claude": "anthropic", "openai": "openai"}.get(d.get("kind", "chat")) or (
        "gemini" if "generativelanguage" in d.get("base_url", "") else "ollama" if urlsplit(d.get("base_url", "")).port == 11434 else "compatible")


def _where(d: dict[str, Any], type_: str) -> str:
    return str(d.get("base_url") or connect.TYPES[type_]["url"])


def models(cfg: Config) -> list[dict[str, Any]]:
    out = []
    for name, d in cfg.models.items():
        t = _type(d)
        url = _where(d, t)
        paid = connect.paid(t, url)
        out.append({"name": name, "model": d.get("model", name), "type": t, "url": url, "label": d.get("label") or (connect.TYPES[t]["title"] if paid else "Your server" if near(url) == "own network" else "This computer"),
                    "size_gb": d.get("size_gb"), "vision": bool(d.get("vision")), "context": d.get("context"), "paid": paid, "price": [d["price_in"], d["price_out"]] if d.get("price_out") else None,
                    "away": not near(url)})
    return out


def mode(roles: dict[str, str]) -> str:
    """one: a single model for all. deep: a bigger one plans, checks and steps in. own: anything else."""
    main = roles.get("main")
    rest = {r: m for r, m in roles.items() if r != "main" and m and m != main}
    if not rest:
        return "one"
    return "deep" if set(rest) == {"planner", "checker"} and rest["planner"] == rest["checker"] else "own"


def view(app: "App") -> dict[str, Any]:
    cfg = app.aura.cfg
    ms = models(cfg)
    try:
        main = cfg.model_name() if not app.aura._models else app.aura.model().name
    except Exception:  # noqa: BLE001 - none yet, or one that is no longer there
        main = ""
    roles = {**{r: m for r, m in cfg.roles.items() if m in cfg.models}, **({"main": main} if main else {})}
    return {"types": [{"id": k, "title": v["title"], "url": v["url"], "key": v["key"]} for k, v in connect.TYPES.items()], "keys_at": keys.place(), "models": ms, "roles": roles, "mode": mode(roles),
            "ready": bool(main), "forced": os.environ.get("AURA_MODEL", ""), "folder": str(cfg.workspace), "folders": [str(p) for p in cfg.folders], "home": str(Path.home()),
            "can_pick": app.pick_folder is not None, "dollars": cfg.max_cost, "steps": cfg.max_steps, "check": cfg.check, "learn": cfg.learn, "asking": cfg.permission, "own_chrome": cfg.own_chrome, "chrome_open": cfg.own_chrome and bool(_port_of(cfg.browser.get("profile", ""))), "allowed": permissions(app), "system": sys.platform,
            "extension": "" if not link.installed(cfg.home) else "here" if link.places(cfg.home) else "waiting", "extension_at": str(link.folder(cfg.home))}


def permissions(app: "App") -> list[dict[str, Any]]:
    d = app.aura.desktop
    s = getattr(d, "sys", None)
    if sys.platform != "darwin" or not hasattr(s, "can_see"):
        return []
    return [{"name": "Accessibility", "why": "to work your apps", "ok": not s.problem()}, {"name": "Screen Recording", "why": "to see what has no text", "ok": s.can_see()}]


def _need_file(cfg: Config) -> None:
    if not (cfg.home / "config.toml").exists():
        raise ValueError("Connect a model first.")


def do(app: "App", what: str, d: dict[str, Any]) -> dict[str, Any] | None:
    """One change. None when it isn't one of these."""
    cfg = app.aura.cfg
    if what == "connect":
        return connect.connect(cfg.home, str(d["type"]), str(d.get("url", "")), str(d.get("key", "")).strip(), str(d.get("label", "")).strip(), bool(d.get("anyway")))
    if what == "save_model":
        m = {k: v for k, v in dict(d["model"]).items() if k in ("name", "size_gb", "vision", "tools", "thinks", "max_context", "loaded_context", "quantization", "price")}
        if not str(m.get("name", "")).strip():
            raise ValueError("Pick a model first, or type its name.")
        price = [float(x) for x in d["price"]] if d.get("price") else None
        got = connect.save(cfg.home, str(d["type"]), str(d.get("url", "")), m, str(d.get("key", "")).strip(), str(d.get("label", "")), price=price, main=bool(d.get("main", True)), folder=cfg.workspace)
    elif what == "forget_model":
        name = str(d["name"])
        old = cfg.models[name]
        remove_model(cfg.home, name)
        if (var := old.get("key_env", "")).startswith("AURA_KEY_") and not any(x.get("key_env") == var for n, x in cfg.models.items() if n != name):
            keys.forget(var, cfg.home)
        left = [n for n in cfg.models if n != name]
        if cfg.roles.get("main") == name and left:
            set_role(cfg.home, "main", left[0])
        got = {}
    elif what == "roles":
        want = {r: str(d.get(r) or "") for r in ROLES}
        for m in want.values():
            if m and m not in cfg.models:
                raise ValueError(f"There is no model called {m}.")
        if not want["main"]:
            raise ValueError("One model has to do the work.")
        for r in ROLES:
            set_role(cfg.home, r, want[r] if r == "main" or want[r] != want["main"] else "")
        got = {}
    elif what == "together":
        return connect.together(cfg, [str(x) for x in d["names"]])
    elif what in ("folder", "add_folder", "drop_folder", "pick_folder"):
        if what == "pick_folder":
            path = app.pick_folder() if app.pick_folder else ""
            if not path:
                return {}
            what = "add_folder" if d.get("more") else "folder"
        else:
            path = str(d["path"]).strip()
        p = Path(path).expanduser()
        if what != "drop_folder" and not p.is_dir():
            raise ValueError(f"There is no folder {path} on this computer.")
        if what != "drop_folder" and p.resolve() in (Path.home().resolve(), Path(p.anchor)):
            raise ValueError("That is everything you have. Pick a folder inside it.")
        _need_file(cfg)
        if what == "folder":
            if app.live:
                raise ValueError("A job is at work in the other folder. Wait for it, or stop it first.")
            set_top(cfg.home, "workspace", str(p.resolve()))
        else:
            now = [str(x) for x in cfg.folders if x != p.resolve()]
            set_top(cfg.home, "folders", now + ([str(p.resolve())] if what == "add_folder" else []))
        got = {}
    elif what == "switch":
        key = str(d["name"])
        if key not in ("check", "learn", "own_chrome"):
            raise ValueError("There is no such switch.")
        _need_file(cfg)
        set_top(cfg.home, key, bool(d["on"]))
        got = {}
    elif what == "extension":
        _need_file(cfg)
        if d.get("remove"):
            link.remove(cfg.home)
            return {}
        link.install(cfg.home)
        link.show(link.folder(cfg.home))
        set_top(cfg.home, "own_chrome", True)
        got = {}
    elif what == "permission":
        name = str(d["name"])
        if name not in _PRIVACY or sys.platform != "darwin":
            raise ValueError("There is nothing to allow here.")
        app.aura.desktop.sys.ask()
        subprocess.run(["/usr/bin/open", f"x-apple.systempreferences:com.apple.preference.security?{_PRIVACY[name]}"], timeout=20, check=False)
        return {}
    else:
        return None
    app.aura.reload()
    app.window.push("changed")
    return got


# ---- the files a job made ---------------------------------------------------------------------------------

#: Kinds of file that open to be read or edited. Anything else, a program or a script above all, is only shown in its folder.
OPENS = frozenset("txt md csv tsv json log rtf pdf png jpg jpeg gif webp heic svg bmp tif tiff doc docx xls xlsx ppt pptx odt ods odp pages numbers key epub mp3 m4a wav mp4 mov ics srt toml yaml yml".split())


def made(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What a job wrote that is still there, from its record, the newest last."""
    folder = Path(next((r["folder"] for r in rows if r["kind"] == "start" and r.get("folder")), "."))
    paths: dict[Path, None] = {}
    for r in rows:
        if r["kind"] == "tool" and r["ok"] and r["tool"] in ("write_file", "edit_file", "move_file"):
            p = r["args"].get("to") or r["args"].get("path")
            paths[(folder / str(p)).resolve()] = None
        elif r["kind"] == "files":
            for x in r["changed"]:
                paths[(folder / x).resolve()] = None
    out = []
    for p in paths:
        try:
            if p.is_file():
                out.append({"path": str(p), "name": p.name, "size": p.stat().st_size, "opens": p.suffix.lower().lstrip(".") in OPENS})
        except OSError:
            continue
    return out[-12:]


def open_file(path: str, rows: list[dict[str, Any]], show: bool) -> None:
    """Open one of the job's own files, or show it in its folder."""
    f = next((x for x in made(rows) if x["path"] == path), None)
    if f is None:
        raise ValueError("That file isn't there any more.")
    _open(path, show or not f["opens"])


def show_document(app: "App", path: str) -> None:
    """Show a document Aura opened before in its folder: only one it knows, and never by opening it."""
    left = there(Path(path))
    if app.aura.store.one("SELECT id FROM known WHERE kind='document' AND ref=?", (path,)) is None or left is None or not left.is_file():
        raise ValueError("That document isn't there any more.")
    _open(str(left), True)


def show_file(path: str) -> None:
    _open(path, True)


def _open(path: str, show: bool) -> None:
    if sys.platform == "darwin":
        cmd = ["/usr/bin/open", *(["-R"] if show else []), path]
    elif sys.platform == "win32":
        if not show:
            os.startfile(path)                       # type: ignore[attr-defined]
            return
        subprocess.Popen(f'explorer /select,"{path}"')     # it wants the path in quotes of its own
        return
    else:
        cmd = ["xdg-open", str(Path(path).parent) if show else path]
    subprocess.run(cmd, timeout=20, check=False)
