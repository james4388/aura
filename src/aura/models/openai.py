"""Everything that isn't Claude.

* ``ResponsesModel``: OpenAI's Responses API (their newer models need it for tools).
* ``ChatModel``: the chat-completions shape that Ollama, LM Studio, vLLM,
  llama.cpp, MLX, OpenRouter, Gemini, Groq and most others speak. For local
  models without tool support it can also run tools through plain text.
"""

from __future__ import annotations

import json
import re
import socket
import sys
import threading
import time
import uuid
from typing import Any

import httpx2

from .base import Call, ModelError, Reply, ToolSpec, Turn, Usage, rough_tokens

RETRY = (408, 409, 429, 500, 502, 503, 504, 529)


def near(url: str) -> str:
    """"this computer", "own network", or "" for anywhere else."""
    host = re.sub(r"^https?://", "", url).split("/")[0]
    host = host[1:host.index("]")] if host.startswith("[") and "]" in host else host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if host in ("127.0.0.1", "localhost", "::1"):
        return "this computer"
    private = r"(10|127|192\.168|169\.254|172\.(1[6-9]|2\d|3[01])|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.[\d.]+$|f[cd][0-9a-f]{2}:|fe80:"
    return "own network" if host and ("." not in host and ":" not in host or host.endswith((".local", ".lan", ".home", ".internal")) or re.match(private, host)) else ""


def nothing(url: str, e: Exception, more: str) -> str:
    """Why nothing answers there. macOS keeps an app off the home network until the person allows it, and then says only that there is no way to the other computer."""
    if sys.platform == "darwin" and near(url) == "own network" and "no route to host" in str(e).lower():
        return (f"nothing answers at {url}. If that computer is on, macOS may be keeping Aura off your network: in System Settings, Privacy & Security, Local Network, "
                "turn on Aura, or Terminal when you start it from there")
    return f"nothing answers at {url}. {more}"


def _still_there() -> list[tuple[int, int, int]]:
    """Have the system ask, while an answer is awaited, whether the other computer is still there. One that went to sleep or
    off the network is noticed within about two minutes, and a slow one is left to think."""
    out = [(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)]
    for names, seconds in ((("TCP_KEEPIDLE", "TCP_KEEPALIVE"), 30), (("TCP_KEEPINTVL",), 10), (("TCP_KEEPCNT",), 6)):
        n = next((getattr(socket, x) for x in names if hasattr(socket, x)), None)
        if n is not None:
            out.append((socket.IPPROTO_TCP, n, seconds))
    return out


class _Http:
    def __init__(self, base_url: str, api_key: str | None, timeout: float, headers: dict[str, str] | None = None) -> None:
        h = dict(headers or {})
        if api_key:
            h["Authorization"] = f"Bearer {api_key}"
        self.base, self.timeout = base_url.rstrip("/"), timeout
        # a proxy can't reach your own network
        own = {"trust_env": False, "transport": httpx2.HTTPTransport(socket_options=_still_there(), trust_env=False)} if near(self.base) else {}
        self.client = httpx2.Client(timeout=httpx2.Timeout(timeout, connect=10.0), headers=h, **own)

    def post(self, path: str, body: dict[str, Any], tries: int = 5, patience: float = 0.0) -> tuple[dict[str, Any], int]:
        """The answer, and how many tries failed before it. ``patience``: seconds to wait the first time. The second time it
        waits as long as the settings allow, and there is no third: a server that says nothing twice isn't going to."""
        last, silent = "", 0
        for n in range(tries):
            if n:
                time.sleep(min(20.0, 0.5 * 2 ** n))
            try:
                wait = min(patience or self.timeout, self.timeout) if not silent else self.timeout
                r = self.client.post(self.base + path, json=body, timeout=httpx2.Timeout(wait, connect=10.0))
            except httpx2.ConnectError as e:
                raise ModelError(nothing(self.base, e, "Is the model server running?"), "network") from e
            except httpx2.ReadTimeout as e:
                silent += 1
                if silent > 1:
                    raise ModelError(f"{self.base} took the question twice and never answered (waited {wait:.0f} s the last time)", "server") from e
                last = "no answer"
                continue
            except httpx2.TransportError as e:
                last = f"{type(e).__name__}: {e}"
                continue
            if r.status_code < 400:
                try:
                    return r.json(), n
                except ValueError as e:
                    raise ModelError(f"{self.base} didn't answer with JSON", "server") from e
            last = _error_text(r)
            if r.status_code in RETRY:
                continue
            kind = {401: "auth", 403: "auth", 404: "not_found"}.get(r.status_code, "bad_request")
            if kind == "bad_request" and re.search(r"context|too long|maximum.*tokens", last, re.I):
                kind = "too_long"
            raise ModelError(last, kind)
        raise ModelError(f"{self.base} kept failing: {last}", "server")


def _error_text(r: Any) -> str:
    try:
        e = r.json().get("error", r.text)
        return str(e.get("message", e) if isinstance(e, dict) else e)[:500]
    except (ValueError, AttributeError):
        return f"HTTP {r.status_code}: {r.text[:300]}"


def parse_args(raw: Any) -> tuple[dict[str, Any], str]:
    """Read a tool call's arguments. Local models sometimes wrap or double-encode them."""
    if isinstance(raw, dict):
        return raw, ""
    text = (raw or "").strip() or "{}"
    for _ in range(2):
        try:
            val = json.loads(text)
        except ValueError as e:
            return {}, f"the arguments were not valid JSON ({e})"
        if isinstance(val, dict):
            return val, ""
        if not isinstance(val, str):
            break
        text = val
    return {}, "the arguments were not a JSON object"


# ---- OpenAI's Responses API ----------------------------------------------------------------


class ResponsesModel:
    kind = "openai"

    def __init__(self, model: str, *, name: str = "", api_key: str | None = None,
                 base_url: str = "https://api.openai.com/v1", context: int = 400_000, max_output: int = 32_000,
                 effort: str = "", vision: bool = True, price: tuple[float, float] = (0.0, 0.0), price_cached: float | None = None,
                 timeout: float = 600.0) -> None:
        self.http = _Http(base_url, api_key, timeout)
        self.name, self.model = name or model, model
        self.context, self.max_output, self.effort, self.vision, self.price, self.price_cached = context, max_output, effort, vision, price, price_cached

    def check(self) -> None:
        """Whether the key works and may use this model. Free: it only asks what the model is."""
        try:
            r = self.http.client.get(f"{self.http.base}/models/{self.model}", timeout=httpx2.Timeout(20, connect=10.0))
        except httpx2.TransportError as e:
            raise ModelError(f"couldn't reach {self.http.base}; check the internet connection", "network") from e
        if r.status_code == 401:
            raise ModelError(_error_text(r), "auth")
        if r.status_code == 404:
            raise ModelError(f"this key can't use {self.model}", "not_found")

    def items(self, turns: list[Turn]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for t in turns:
            if t.role == "model":
                if t.raw is not None and t.raw_kind == self.kind:
                    out += t.raw
                else:
                    if t.text:
                        out.append({"role": "assistant", "content": t.text})
                    out += [{"type": "function_call", "call_id": c.id, "name": c.name, "arguments": json.dumps(c.args)}
                            for c in t.calls]
                continue
            for r in t.results:
                body: Any = r.text or "(no output)"
                if not r.ok:
                    body = "ERROR: " + body
                if r.images and self.vision:
                    body = [{"type": "input_text", "text": body}] + [
                        {"type": "input_image", "image_url": i.data_url(), "detail": "auto"} for i in r.images]
                out.append({"type": "function_call_output", "call_id": r.call_id, "output": body})
            content = [{"type": "input_text", "text": t.text}] if t.text else []
            if self.vision:
                content += [{"type": "input_image", "image_url": i.data_url(), "detail": "auto"} for i in t.images]
            if content:
                out.append({"role": "user", "content": content})
        return out

    def complete(self, system: str, turns: list[Turn], tools: list[ToolSpec]) -> Reply:
        body: dict[str, Any] = {"model": self.model, "instructions": system, "input": self.items(turns), "store": False,
                                "max_output_tokens": self.max_output, "include": ["reasoning.encrypted_content"]}
        if tools:
            body["tools"] = [{"type": "function", "name": t.name, "description": t.description, "parameters": t.schema,
                              "strict": False} for t in tools]
        if self.effort:
            body["reasoning"] = {"effort": self.effort}
        d, again = self.http.post("/responses", body)
        texts, calls, refused = [], [], ""
        for it in d.get("output", []):
            if it.get("type") == "message":
                for c in it.get("content", []):
                    if c.get("type") == "output_text":
                        texts.append(c.get("text", ""))
                    elif c.get("type") == "refusal":
                        refused = c.get("refusal", "") or "refused"
            elif it.get("type") == "function_call":
                args, err = parse_args(it.get("arguments"))
                calls.append(Call(it["call_id"], it["name"], args, err))
        stop = "tools" if calls else "end"
        raw = d.get("output", [])
        if d.get("status") == "failed":
            raise ModelError(str((d.get("error") or {}).get("message", "the model failed")), "server")
        if d.get("status") == "incomplete":
            why = (d.get("incomplete_details") or {}).get("reason", "")
            stop, calls = ("refusal" if why == "content_filter" else "length"), []
            raw = [i for i in raw if i.get("type") != "function_call"]
        if refused and not calls:
            stop = "refusal"
        u = d.get("usage") or {}
        more = u.get("input_tokens_details") or {}
        usage = Usage(u.get("input_tokens", 0), u.get("output_tokens", 0), more.get("cached_tokens", 0) or 0, written=more.get("cache_write_tokens", 0) or 0)
        usage.cost = _cost(usage, self.price, self.price_cached)
        return Reply("\n".join(texts).strip(), calls, stop, refused, usage, raw, self.kind, str(d.get("model") or ""), again)


def _cost(u: Usage, price: tuple[float, float], cached: float | None) -> float:
    """Newer OpenAI models take a quarter more for what they newly put in their cache, and say how much that was."""
    return ((u.input - u.cached + u.written * 0.25) * price[0] + u.cached * (price[0] * 0.1 if cached is None else cached) + u.output * price[1]) / 1e6


# ---- chat completions: local servers and everyone else ----------------------------------------


TEXT_TOOLS = """

# How to call tools
You call a tool by writing one block like this, and nothing after it:

<tool_call>
{"name": "tool_name", "arguments": {"key": "value"}}
</tool_call>

You may write several blocks in a row. Wait for the results before you go on. When the work is done, answer in plain
text with no block.

# The tools
"""

_CALL_TAG = re.compile(r"<tool_call>\s*(\{.*?\})\s*(?:</tool_call>|$)", re.S)
_CALL_FENCE = re.compile(r"```(?:json|tool_call)?\s*(\{.*?\})\s*```", re.S)
_THINK = re.compile(r"<think>.*?</think>\s*", re.S)


def calls_in_text(text: str, names: set[str]) -> tuple[str, list[Call]]:
    """Tool calls written as text, which some local models do even when the server supports tools."""
    calls: list[Call] = []
    rest = text
    for pat in (_CALL_TAG, _CALL_FENCE):
        for m in pat.finditer(text):
            try:
                d = json.loads(m.group(1))
            except ValueError:
                if pat is _CALL_TAG:
                    calls.append(Call("t" + uuid.uuid4().hex[:8], "", {}, "the tool call was not valid JSON"))
                    rest = rest.replace(m.group(0), "")
                continue
            name = d.get("name") or d.get("tool") or ""
            if name not in names:
                continue
            args, err = parse_args(d.get("arguments", d.get("parameters", d.get("args", {}))))
            calls.append(Call("t" + uuid.uuid4().hex[:8], name, args, err))
            rest = rest.replace(m.group(0), "")
        if calls:
            break
    return rest.strip(), calls


_pace: dict[tuple[str, str], list[float]] = {}       # for each server and model: answers, tokens written, seconds
_pace_lock = threading.Lock()


class ChatModel:
    kind = "chat"

    def __init__(self, model: str, *, base_url: str, name: str = "", api_key: str | None = None, context: int = 32_000,
                 max_output: int = 8_000, effort: str = "", vision: bool = False, tools: str = "native",
                 price: tuple[float, float] = (0.0, 0.0), price_cached: float | None = None, timeout: float = 900.0, extra: dict[str, Any] | None = None) -> None:
        self.http = _Http(base_url, api_key, timeout)
        self.name, self.model, self.tool_mode = name or model, model, tools
        self.context, self.max_output, self.effort, self.vision, self.price, self.price_cached = context, max_output, effort, vision, price, price_cached
        self.extra = extra or {}
        self.about: dict[str, Any] = {}             # what is known about a local model: quantization, loaded context, whether it thinks first
        self.keep_thoughts = True

    def patience(self, size: int) -> float:
        """How long an answer can take at the speed this model has shown, if it writes as much as it may. 0 while that isn't known."""
        with _pace_lock:
            n, tokens, seconds = _pace.get((self.http.base, self.model), (0, 0, 0))
        return 60 + size / 100 + 1.5 * self.max_output * seconds / tokens if n >= 5 and tokens >= 500 else 0.0

    def messages(self, system: str, turns: list[Turn]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        text_tools = self.tool_mode == "text"
        for t in turns:
            if t.role == "model":
                if text_tools:
                    said = t.text + "".join("\n<tool_call>\n" + json.dumps({"name": c.name, "arguments": c.args}) +
                                            "\n</tool_call>" for c in t.calls)
                    out.append({"role": "assistant", "content": said.strip() or "(nothing)"})
                    continue
                m: dict[str, Any] = {"role": "assistant", "content": t.text or None}
                if t.calls:
                    m["tool_calls"] = [{"id": c.id, "type": "function",
                                        "function": {"name": c.name or "unknown", "arguments": json.dumps(c.args)}}
                                       for c in t.calls]
                elif not t.text:
                    m["content"] = "(nothing)"
                if isinstance(t.raw, dict) and t.raw_kind == self.kind:
                    m.update({k: v for k, v in t.raw.items() if k != "reasoning" or self.keep_thoughts})      # e.g. reasoning_content some servers want back
                out.append(m)
                continue
            pics = list(t.images)
            said = []
            for r in t.results:
                body = ("" if r.ok else "ERROR: ") + (r.text or "(no output)")
                if text_tools:
                    said.append(f"<tool_result id=\"{r.call_id}\">\n{body}\n</tool_result>")
                else:
                    out.append({"role": "tool", "tool_call_id": r.call_id, "content": body})
                pics += r.images
            if t.text:
                said.append(t.text)
            if pics and not self.vision:
                said.append("(A picture was taken, but this model can't see pictures. Use the text views instead.)")
                pics = []
            if not said and pics:
                said = ["The picture from the last tool call:"]
            if pics:
                out.append({"role": "user", "content": [{"type": "text", "text": "\n\n".join(said)}] + [
                    {"type": "image_url", "image_url": {"url": p.data_url()}} for p in pics]})
            elif said:
                out.append({"role": "user", "content": "\n\n".join(said)})
        return out

    def complete(self, system: str, turns: list[Turn], tools: list[ToolSpec]) -> Reply:
        body: dict[str, Any] = {"model": self.model, "max_tokens": self.max_output, "stream": False, **self.extra}
        if tools and self.tool_mode == "text":
            system += TEXT_TOOLS + "\n".join(
                f"- {t.name}: {t.description}\n  arguments: {json.dumps(t.schema.get('properties', {}))}"
                f"\n  required: {json.dumps(t.schema.get('required', []))}" for t in tools)
        elif tools:
            body["tools"] = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                                "parameters": t.schema}} for t in tools]
        if self.effort:
            body["reasoning_effort"] = self.effort
        body["messages"] = self.messages(system, turns)
        t0 = time.monotonic()
        d, again = self.http.post("/chat/completions", body, patience=self.patience(rough_tokens(system, turns) + len(json.dumps(body.get("tools") or "")) // 4))
        took = time.monotonic() - t0
        try:
            choice = d["choices"][0]
        except (KeyError, IndexError):
            raise ModelError(f"an answer with no choices: {str(d)[:200]}", "server") from None
        m = choice.get("message") or {}
        text = _THINK.sub("", m.get("content") or "").strip()
        calls = []
        for c in m.get("tool_calls") or []:
            f = c.get("function") or {}
            args, err = parse_args(f.get("arguments"))
            calls.append(Call(c.get("id") or "c" + uuid.uuid4().hex[:8], f.get("name", ""), args, err))
        if not calls and tools:
            text, calls = calls_in_text(text, {t.name for t in tools})
        finish = choice.get("finish_reason") or ""
        stop = "tools" if calls else {"length": "length", "content_filter": "refusal"}.get(finish, "end")
        if finish == "length":
            stop, calls = "length", []
        u = d.get("usage") or {}
        cached = (u.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
        usage = Usage(u.get("prompt_tokens", 0) or 0, u.get("completion_tokens", 0) or 0, cached)
        if usage.output and not again:
            with _pace_lock:
                p = _pace.setdefault((self.http.base, self.model), [0, 0, 0])
                p[:] = p[0] + 1, p[1] + usage.output, p[2] + took
        usage.cost = _cost(usage, self.price, self.price_cached)
        # Ollama calls it "reasoning", and takes it back under that name; the model's own template then drops what is no longer wanted
        names = ("reasoning_content", "reasoning_details", *(("reasoning",) if near(self.http.base) else ()))
        raw = {k: m[k] for k in names if m.get(k)} or None
        return Reply(text, calls, stop, m.get("refusal") or "", usage, raw, self.kind, str(d.get("model") or ""), again)
