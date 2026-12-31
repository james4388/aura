"""Finding out what a model server on this computer or your own network has: Ollama, LM Studio, or any other of that shape."""

from __future__ import annotations

import re
from typing import Any

import httpx2

from .base import ModelError
from .openai import nothing

NEEDS = 32_000      # tokens of context Aura wants at the least


def address(url: str) -> str:
    url = url.strip().rstrip("/")
    if "://" not in url:
        url = "http://" + url
    url = re.sub(r"/(v1|api)$", "", url)
    if not re.search(r":\d+$", url.split("://", 1)[1].split("/")[0]):
        url += ":11434"
    return url


def look(url: str, token: str = "", timeout: float = 15.0) -> dict[str, Any]:
    """{"kind", "base_url", "models": [{"name", "tools", "vision", "max_context", "loaded_context", "quantization", "size_gb"}]}. What isn't known is None."""
    root = address(url)
    with httpx2.Client(timeout=httpx2.Timeout(timeout, connect=6.0), trust_env=False, headers={"Authorization": f"Bearer {token}"} if token else {}) as c:
        def get(path: str) -> Any:
            try:
                r = c.get(root + path)
                if r.status_code in (401, 403):
                    raise ModelError(f"{root} wants a token", "auth")
                return r.json() if r.status_code == 200 else None
            except httpx2.ConnectError as e:
                raise ModelError(nothing(root, e, "Is the model server running there, and open to your network?"), "network") from e
            except (httpx2.TransportError, ValueError) as e:
                if isinstance(e, httpx2.TransportError) and path == "/api/tags":
                    raise ModelError(f"{root} didn't answer in time ({type(e).__name__})", "network") from e
                return None
        tags = get("/api/tags")
        if isinstance(tags, dict) and isinstance(tags.get("models"), list) and all("name" in m for m in tags["models"]):
            loaded = {m.get("name"): m for m in (get("/api/ps") or {}).get("models", [])}
            out = []
            for m in tags["models"]:
                try:
                    d = c.post(root + "/api/show", json={"model": m["name"]}).json()
                except (httpx2.TransportError, ValueError):
                    d = {}
                caps, info = d.get("capabilities"), d.get("model_info") or {}
                if caps is not None and "completion" not in caps:
                    continue                         # an embedding model
                out.append({"name": m["name"], "tools": None if caps is None else "tools" in caps, "vision": None if caps is None else "vision" in caps, "thinks": "thinking" in (caps or []),
                            "max_context": next((v for k, v in info.items() if k.endswith(".context_length")), None), "loaded_context": loaded.get(m["name"], {}).get("context_length") or None, "runner": loaded.get(m["name"], {}).get("runner") or "",
                            "quantization": (d.get("details") or m.get("details") or {}).get("quantization_level"), "size_gb": round((m.get("size") or 0) / 1e9, 1)})
            return {"kind": "ollama", "base_url": root + "/v1", "models": out}
        lm = get("/api/v1/models")
        if isinstance(lm, dict) and isinstance(lm.get("models"), list):
            out = []
            for m in lm["models"]:
                if m.get("type") != "llm":
                    continue
                caps, on = m.get("capabilities") or {}, m.get("loaded_instances") or []
                out.append({"name": on[0]["id"] if on else m["key"], "tools": caps.get("trained_for_tool_use"), "vision": caps.get("vision"), "max_context": m.get("max_context_length"),
                            "loaded_context": (on[0].get("config") or {}).get("context_length") if on else None, "quantization": (m.get("quantization") or {}).get("name"),
                            "size_gb": round((m.get("size_bytes") or 0) / 1e9, 1)})
            return {"kind": "lmstudio", "base_url": root + "/v1", "models": out}
        plain = get("/v1/models")
        if isinstance(plain, dict) and isinstance(plain.get("data"), list):
            return {"kind": "other", "base_url": root + "/v1", "models": [{"name": m["id"], "tools": None, "vision": None, "max_context": m.get("max_model_len"), "loaded_context": m.get("max_model_len"),
                                                                            "quantization": None, "size_gb": None} for m in plain["data"] if "id" in m]}
    raise ModelError(f"{root} answers, but not like a model server Aura knows", "not_found")


def settings(found: dict[str, Any], m: dict[str, Any]) -> dict[str, Any]:
    """What goes in config.toml for one of these models."""
    d: dict[str, Any] = {"kind": "chat", "model": m["name"], "base_url": found["base_url"], "context": min(m.get("loaded_context") or 64_000, m.get("max_context") or 64_000, 128_000), "vision": bool(m.get("vision")),
                         "tools": "text" if m.get("tools") is False else "native"}
    if m.get("quantization"):
        d["quantization"] = m["quantization"]
    if m.get("thinks"):
        d["thinks"], d["effort"] = True, "medium"      # said outright: what Ollama does when it isn't told has changed between versions
    return d


__all__ = ["NEEDS", "address", "look", "settings"]
