"""Connecting a model: one form for every kind of server, on this computer, at home, or a paid service.

A type, an address, a key where one is needed, and a name. Connecting asks the
server which models it has; a server that can't say so gets the name typed in.
A model of your own is tried with one small question before it is saved. A paid
one isn't, because every answer costs money: that its key works is all that is
checked.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx2

from . import keys
from .config import Config, add_model, build_model, set_main, write_config
from .models import ModelError, ToolSpec, Turn, local
from .models.openai import near, nothing

TYPES: dict[str, dict[str, Any]] = {
    "ollama": {"title": "Ollama", "kind": "chat", "url": "http://127.0.0.1:11434", "key": "optional"},
    "compatible": {"title": "OpenAI compatible", "kind": "chat", "url": "http://127.0.0.1:1234", "key": "optional"},
    "openai": {"title": "OpenAI", "kind": "openai", "url": "https://api.openai.com/v1", "key": "needed"},
    "anthropic": {"title": "Anthropic", "kind": "claude", "url": "https://api.anthropic.com", "key": "needed"},
    "gemini": {"title": "Gemini", "kind": "chat", "url": "https://generativelanguage.googleapis.com/v1beta/openai", "key": "needed"},
}

#: Dollars for a million tokens: read, read again from the service's cache, written. From each service's own price page, late 2026.
#: Where a price depends on how much is sent or was about to go up, this is the higher one that Aura can meet.
PRICES: dict[str, tuple[float, float, float]] = {
    "claude-fable-5-2": (8, .2, 40), "claude-opus-5-6": (4, .2, 20), "claude-opus-5-5": (4, .2, 20), "claude-sonnet-5-6": (2, .1, 10), "claude-sonnet-5-5": (2, .1, 10), "claude-haiku-5-5": (.5, .5, 2.5),
    "gpt-6.3-astra": (8, .4, 40), "gpt-6.2-sol": (2, .1, 10), "gpt-6.1-sol": (2, .1, 10), "gpt-6.1-terra": (1, .05, 5), "gpt-6-luna": (.1, .01, .5), "gpt-5.6-luna": (.2, .02, 1.2), "gpt-5.5": (5, .5, 30),
    "deepseek-v4-pro": (1.32, .044, 3.96),
    "gemini-4-argon": (4, .2, 20), "gemini-3.8-flash": (1.5, .15, 7.5), "gemini-3.6-flash": (1.5, .15, 7.5), "gemini-3.5-flash-lite": (.3, .03, 2.5), "gemini-3.1-pro-preview": (4, .4, 18),
}
#: The most a paid model is given to read at once. They can hold more, but every step then costs more, and some charge double from about here.
ENOUGH = 250_000
_NOT_FOR_WORK = re.compile(r"embed|tts|audio|image|imagen|veo|whisper|realtime|live|moderation|transcri|translat|speech|video|sora|dall|aqa|robotics|computer-use|instruct|babbage|davinci")


def price_of(model: str, base_url: str = "") -> tuple[float, float, float] | None:
    name = re.sub(r"-20\d{2}-?\d{2}-?\d{2}$", "", model.split("/")[-1].lower())
    if azure(base_url):                              # Claude costs the same there, under any name the person gave it. What Azure takes for others isn't known here.
        return next((PRICES[k] for k in sorted(PRICES, key=len, reverse=True) if k.startswith("claude-") and k in name), None)
    return PRICES.get(name)


def azure(url: str) -> bool:
    """Whether this is a resource in Microsoft Foundry, where Claude can be had through Azure."""
    return (urlsplit(url).hostname or "").endswith(".services.ai.azure.com")


def unsafe(url: str) -> bool:
    """Whether a key sent there could be read on the way: no lock on the address, and not at home."""
    return not url.lower().startswith("https://") and not near(url)


def tidy(type_: str, url: str) -> str:
    """The address as Aura uses it."""
    url = (url.strip() or TYPES[type_]["url"]).rstrip("/")
    if "://" not in url:
        url = ("http://" if near("http://" + url) else "https://") + url
    if urlsplit(url).scheme not in ("http", "https") or not urlsplit(url).hostname:
        raise ModelError("that isn't an address: it should look like http://10.0.0.5:11434", "bad_request")
    if type_ == "ollama":
        return local.address(url) + "/v1"
    if type_ == "anthropic":                         # people paste the whole address of a request
        return f"https://{urlsplit(url).netloc}/anthropic" if azure(url) else re.sub(r"(/v1)?(/messages?)?$", "", url)
    url = re.sub(r"/(responses|chat/completions|models)$", "", url)
    if type_ in ("compatible", "openai") and not urlsplit(url).path:
        return url + "/v1"
    return url


def _get(url: str, headers: dict[str, str], where: str) -> Any:
    own = {"trust_env": False} if near(url) else {}
    try:
        r = httpx2.get(url, headers=headers, timeout=httpx2.Timeout(20, connect=8), **own)
    except httpx2.ConnectError as e:
        raise ModelError(nothing(where, e, "Is it switched on, and is the address right?"), "network") from e
    except httpx2.TransportError as e:
        raise ModelError(f"{where} didn't answer in time", "network") from e
    if r.status_code in (401, 403) or r.status_code == 400 and "key" in r.text.lower():
        raise ModelError(f"{where} {'refused this key' if headers else 'wants a key'}", "auth")
    if r.status_code != 200:
        return None
    try:
        return r.json()
    except ValueError:
        return None


def look(type_: str, url: str, key: str = "") -> dict[str, Any]:
    """{"base_url", "listed", "models": [{"name", "size_gb", "vision", "max_context", "price", ...}]}. ``listed`` is False when the server can't say."""
    base, where = tidy(type_, url), urlsplit(tidy(type_, url)).netloc
    if key and unsafe(base):
        raise ModelError(f"{where} has no lock (https), so anyone on the way could read your key", "unsafe")
    if type_ == "ollama" or type_ == "compatible" and near(base) and urlsplit(base).path == "/v1":
        try:
            got = local.look(base if urlsplit(base).port else base.replace(where, where + (":443" if base.startswith("https") else ":80"), 1), key)
            return {"base_url": got["base_url"], "listed": True, "models": got["models"], "server": got["kind"]}
        except ModelError as e:
            if e.kind == "auth":
                raise ModelError(f"{where} {'refused this key' if key else 'wants a key'}", "auth") from None
            if type_ == "ollama" or e.kind == "network":
                raise
            return {"base_url": base, "listed": False, "models": []}
    if type_ == "anthropic" and azure(base):
        if not key:
            raise ModelError("Azure needs its own key: it's in the Foundry portal, next to your deployment", "auth")
        return {"base_url": base, "listed": False, "models": [], "say": "Azure doesn’t say which models you have there. Type the name of your deployment, like claude-sonnet-5-6"}
    if type_ == "anthropic":
        return {"base_url": base, "listed": True, "models": _claude(base, key)}
    if type_ == "gemini":
        d = _get(base.removesuffix("/openai") + "/models?pageSize=1000", {"x-goog-api-key": key}, where)
        ms = [{"name": m["name"].removeprefix("models/"), "max_context": m.get("inputTokenLimit"), "vision": True} for m in (d or {}).get("models", []) if "generateContent" in (m.get("supportedGenerationMethods") or m.get("supported_actions") or [])]
    else:
        d = _get(base + "/models", {"Authorization": f"Bearer {key}"} if key else {}, where)
        rows = d.get("data") if isinstance(d, dict) else d if isinstance(d, list) else None
        if rows is None:
            return {"base_url": base, "listed": False, "models": []}
        ms = [_row(m) for m in rows if isinstance(m, dict) and m.get("id")]
        if type_ == "openai":
            ms = [{**m, "vision": True} for m in ms if re.match(r"gpt-[5-9]|o\d", m["name"])]
    ms = [m for m in ms if not _NOT_FOR_WORK.search(m["name"])]
    return {"base_url": base, "listed": bool(ms), "models": sorted(ms, key=lambda m: (m["name"] not in PRICES, [-int(x) for x in re.findall(r"\d+", m["name"])[:2]], m["name"]))}


def _row(m: dict[str, Any]) -> dict[str, Any]:
    """One model from an OpenAI-shaped list. Some services say more than its name."""
    p, seen = m.get("pricing") or {}, (m.get("architecture") or {}).get("input_modalities")
    try:
        price = tuple(round(float(p[k]) * 1e6, 4) for k in ("prompt", "completion"))
    except (KeyError, TypeError, ValueError):
        price = None
    return {"name": m["id"], "max_context": m.get("context_length") or m.get("max_model_len") or m.get("context_window"), "vision": "image" in seen if seen else None,
            "price": [price[0], None, price[1]] if price and min(price) >= 0 else None, "tools": "tools" in m["supported_parameters"] if m.get("supported_parameters") else None}


def _claude(base: str, key: str) -> list[dict[str, Any]]:
    import anthropic
    c = anthropic.Anthropic(max_retries=1, timeout=20.0, **({"api_key": key} if key else {}), **({"base_url": base} if base != TYPES["anthropic"]["url"] else {}))
    try:
        rows = list(c.models.list(limit=100))
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError, TypeError):      # TypeError: there is no key and no sign-in on this computer
        raise ModelError("Anthropic refused this key" if key else "Anthropic needs a key, or sign in on this computer first with: ant auth login", "auth") from None
    except anthropic.APIConnectionError:
        raise ModelError("couldn't reach Anthropic. Is this computer online?", "network") from None
    except anthropic.APIStatusError as e:
        raise ModelError(f"Anthropic answered with an error ({e.status_code})", "server") from None
    return [{"name": m.id, "max_context": getattr(m, "max_input_tokens", None), "vision": True} for m in rows]


# ---- trying and saving -----------------------------------------------------------------------------------------


def paid(type_: str, base_url: str) -> bool:
    return type_ in ("openai", "anthropic", "gemini") or not near(base_url)


def title_of(type_: str, base_url: str) -> str:
    return "Azure" if azure(base_url) else str(TYPES[type_]["title"])


_MAKERS = {"gpt-": "openai", "claude-": "anthropic", "gemini-": "gemini"}
_KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}


def by_name(cfg: Config, model: str, url: str = "") -> tuple[str, dict[str, Any]]:
    """A paid model from its bare name, for a command: its name in the settings and what goes there. ``url`` where it isn't at its maker's own address."""
    host = urlsplit(url if "://" in url or not url else "https://" + url).hostname or ""
    if not url:
        type_ = next((t for start, t in _MAKERS.items() if model.startswith(start)), "")
        if not type_:
            raise ModelError(f"there is no model named {model!r} in your settings, and its name doesn't say who makes it. Add it in Aura's Settings, or give its address with --at", "not_found")
    else:
        type_ = next((t for t in _KEYS if host == urlsplit(TYPES[t]["url"]).hostname), "anthropic" if azure("https://" + host) and "/openai" not in url else "compatible")
    base = tidy(type_, url)
    if unsafe(base):
        raise ModelError(f"{urlsplit(base).netloc} has no lock (https), so anyone on the way could read your key", "unsafe")
    var = next((d["key_env"] for d in cfg.models.values() if d.get("key_env") and _base(d) == base), "")
    if not var:
        label = title_of(type_, base) if type_ != "compatible" else host
        var = _KEYS[type_] if type_ in _KEYS and base == TYPES[type_]["url"] else f"AURA_KEY_{slug(label)}"
        if any(d.get("key_env") == var for d in cfg.models.values()):          # kept for another address, and never sent to this one
            var = f"AURA_KEY_{slug(host)}"
    d = settings(type_, base, {"name": model}, title_of(type_, base) if type_ != "compatible" else host, var)
    return name_for(cfg, d), d


def _base(d: dict[str, Any]) -> str:
    """The address a model in the settings is at."""
    return str(d.get("base_url") or TYPES.get(d.get("type") or {"claude": "anthropic"}.get(d.get("kind", ""), d.get("kind", "")), {}).get("url", ""))


def slug(text: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", text.upper()).strip("_")[:40] or "MODEL"


def warm(model: Any) -> float | None:
    """Ask for one tool call. The seconds it took, or None when the model doesn't make it."""
    t0 = time.monotonic()
    tool = ToolSpec("report_color", "Report a color.", {"type": "object", "properties": {"color": {"type": "string"}}, "required": ["color"], "additionalProperties": False})
    r = model.complete("You work only through your tools.", [Turn("user", "Call report_color with the color green.")], [tool])
    return time.monotonic() - t0 if any(c.name == "report_color" and "green" in str(c.args).lower() for c in r.calls) else None


def settings(type_: str, base_url: str, m: dict[str, Any], label: str, key_env: str = "", price: list[float] | None = None) -> dict[str, Any]:
    """What goes in config.toml for this model."""
    if type_ == "ollama" or m.get("loaded_context") or m.get("quantization"):
        d = local.settings({"base_url": base_url}, m)
    else:
        d = {"kind": TYPES[type_]["kind"], "model": m["name"], "context": min(int(m.get("max_context") or 64_000), ENOUGH if paid(type_, base_url) else 128_000), "vision": bool(m.get("vision"))}
        if type_ in ("openai", "anthropic"):
            d["context"], d["vision"] = min(int(m.get("max_context") or ENOUGH), ENOUGH), m.get("vision") is not False
        if type_ == "anthropic" and azure(base_url):
            d["azure"] = True
        if base_url != TYPES[type_]["url"] or TYPES[type_]["kind"] == "chat":
            d["base_url"] = base_url
        if TYPES[type_]["kind"] == "chat" and m.get("tools") is False:
            d["tools"] = "text"
    d["type"], d["label"] = type_, label
    if m.get("size_gb"):
        d["size_gb"] = m["size_gb"]
    if key_env:
        d["key_env"] = key_env
    if paid(type_, base_url):
        p = price or m.get("price") or price_of(m["name"], base_url)
        if p:
            d["price_in"], d["price_out"] = float(p[0]), float(p[-1])
            if len(p) == 3 and p[1] is not None:
                d["price_cached"] = float(p[1])
    return d


def name_for(cfg: Config, d: dict[str, Any]) -> str:
    """The name it has in the settings. A model that is there already keeps its own, and with it everything learned under that name."""
    for n, old in cfg.models.items():
        if old.get("model") == d["model"] and old.get("base_url") == d.get("base_url") and old.get("kind", "chat") == d["kind"]:
            return n
    plain = d["model"].replace("/", "-")
    n = f"local-{plain}" if near(d.get("base_url", "https://x.y")) else plain
    return n if n not in cfg.models else f"{slug(d['label']).lower()}-{plain}"


def connect(home: Path, type_: str, url: str, key: str = "", label: str = "", anyway: bool = False) -> dict[str, Any]:
    """Look what is there. With an empty key, the one kept for this name before is used."""
    if type_ not in TYPES:
        raise ModelError(f"there is no type {type_}", "bad_request")
    base = tidy(type_, url)
    if key and unsafe(base) and not anyway:
        raise ModelError(f"{urlsplit(base).netloc} is outside your home network and has no lock (https), so your key could be read on the way", "unsafe")
    key = key or _kept(home, type_, base, label)
    if key and unsafe(base) and anyway:
        return {"base_url": base, "listed": False, "models": []}      # the key goes out only once the model is used
    return look(type_, url, key)


def _kept(home: Path, type_: str, base: str, label: str) -> str:
    """The key kept for this very server. One for another address is never sent there."""
    for d in Config.load(home).models.values():
        if d.get("key_env") and (d.get("base_url") or TYPES[type_]["url"]) == base and (not label or d.get("label", label) == label) and (k := keys.find(d["key_env"], home)):
            return k
    return ""


def save(home: Path, type_: str, url: str, m: dict[str, Any], key: str = "", label: str = "", *, price: list[float] | None = None, main: bool = True, folder: Path | None = None) -> dict[str, Any]:
    """Try a model of your own, then put it in the settings, and its key where keys are kept. Says how it went."""
    cfg, base, label = Config.load(home), tidy(type_, url), " ".join(label.split())[:40] or title_of(type_, tidy(type_, url))
    var = ""
    if key:
        var = f"AURA_KEY_{slug(label)}"
        taken = next((d for d in cfg.models.values() if d.get("key_env") == var and (d.get("base_url") or TYPES[d.get("type", type_)]["url"]) != base), None)
        if taken:
            raise ModelError(f"you have another connection called {label}. Give this one another name", "bad_request")
        keys.save(var, key, home)
    else:
        var = next((d["key_env"] for d in cfg.models.values() if d.get("key_env") and (d.get("base_url") or TYPES[type_]["url"]) == base), "")
    d = settings(type_, base, m, label, var, price)
    took = None
    if d.get("azure"):
        build_model("trial", d).check()
    if not paid(type_, base):
        took = warm(build_model("trial", d))
        if took is None and d.get("tools", "native") == "native":
            d["tools"] = "text"
            took = warm(build_model("trial", d))
        if took is None:
            raise ModelError(f"{m['name']} answered but didn't use a tool when asked to, so it can't do Aura's jobs", "bad_request")
        _size(d, base, m["name"], key or (keys.find(var, home) if var else ""))
    name = name_for(cfg, d)
    if folder is not None and not (home / "config.toml").exists():
        write_config(home, folder, {}, {})
    add_model(home, name, {**{k: v for k, v in cfg.models.get(name, {}).items() if k in ("effort", "max_output", "timeout") and not isinstance(v, dict)}, **d})
    if main or not cfg.models:
        set_main(home, name)
    return {"name": name, "seconds": took, "context": d["context"], "price": bool(d.get("price_out")) or not paid(type_, base)}


def _size(d: dict[str, Any], base: str, name: str, key: str) -> None:
    """How much of a conversation it was really loaded with, now that it is."""
    try:
        now = next((x for x in local.look(base, key)["models"] if x["name"] == name), {})
    except ModelError:
        return
    if (have := now.get("loaded_context")):
        if have < local.NEEDS:
            raise ModelError(f"{name} is loaded with only {have:,} tokens of context, and Aura needs {local.NEEDS:,}. In Ollama's settings on that computer, move the context length slider to 64k or more, then try again", "bad_request")
        d["context"], d["loaded_context"] = min(have, 128_000), have
    if now.get("runner"):
        d["runner"] = now["runner"]


def together(cfg: Config, names: list[str]) -> dict[str, Any]:
    """Load models that sit on one Ollama server, one after the other, and see which are still in its memory at the end."""
    from .config import find_model
    ds = {n: cfg.models[find_model(cfg.models, n)] for n in dict.fromkeys(names)}
    if len({d.get("base_url") for d in ds.values()}) != 1 or any(d.get("type", "ollama") != "ollama" and d.get("kind") != "chat" for d in ds.values()):
        return {"fit": True, "out": []}                     # each has a computer of its own
    for n, d in ds.items():
        warm(build_model(n, d))
    d = next(iter(ds.values()))
    on = {m["name"] for m in local.look(d["base_url"], keys.find(d["key_env"], cfg.home) if d.get("key_env") else "")["models"] if m.get("loaded_context")}
    out = [n for n, d in ds.items() if d["model"] not in on]
    return {"fit": not out, "out": out}


__all__ = ["PRICES", "TYPES", "azure", "by_name", "connect", "look", "name_for", "paid", "price_of", "save", "settings", "tidy", "together", "unsafe", "warm"]
