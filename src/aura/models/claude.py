"""Claude, through Anthropic's own SDK."""

from __future__ import annotations

from typing import Any

from .base import Call, Image, ModelError, Reply, ToolSpec, Turn, Usage

#: Models that can decline a request for safety reasons and accept a server-side stand-in for that one reply.
_FALLBACK_MODELS = ("claude-fable-5-1", "claude-fable-5-2", "claude-opus-5", "claude-sonnet-5-5", "claude-sonnet-5-6")
_FALLBACK_BETA = "server-side-fallback-2026-07-01"


def _image(im: Image) -> dict[str, Any]:
    return {"type": "image", "source": {"type": "base64", "media_type": im.mime, "data": im.b64()}}


class ClaudeModel:
    kind = "claude"

    def __init__(self, model: str, *, name: str = "", api_key: str | None = None, base_url: str | None = None,
                 context: int = 1_000_000, max_output: int = 32_000, effort: str = "", vision: bool = True,
                 price: tuple[float, float] = (0.0, 0.0), price_cached: float | None = None, timeout: float = 600.0,
                 azure: bool = False) -> None:
        import anthropic
        self._sdk = anthropic
        kw: dict[str, Any] = {"timeout": timeout, "max_retries": 4}
        if api_key:
            kw["api_key"] = api_key
        if base_url:
            kw["base_url"] = base_url
        # Azure takes only its own key. Its client never sends one of Anthropic's there, or this computer's sign-in.
        self.azure, self.client = azure, (anthropic.AnthropicFoundry if azure else anthropic.Anthropic)(**kw)
        self.name, self.model = name or model, model
        self.context, self.max_output, self.effort, self.vision, self.price = context, max_output, effort, vision, price
        self.price_cached = price[0] * 0.1 if price_cached is None else price_cached
        self.fallback = base_url is None and any(model.startswith(m) for m in _FALLBACK_MODELS)

    def check(self) -> None:
        """Whether the key works and may use this model. Free: Anthropic says what the model is, Azure only counts the words of a greeting."""
        a = self._sdk
        try:
            if self.azure:
                self.client.messages.count_tokens(model=self.model, messages=[{"role": "user", "content": "Hello"}])
            else:
                self.client.models.retrieve(self.model)
        except (a.AuthenticationError, TypeError) as e:          # TypeError: it found no key and no sign-in
            raise ModelError("Azure refused this key" if self.azure else "Anthropic refused this key", "auth") from e
        except a.NotFoundError as e:
            raise ModelError(f"there is no deployment called {self.model} at that address. Its name is in the Foundry portal, under Build, Models" if self.azure else f"this key can't use {self.model}", "not_found") from e
        except a.PermissionDeniedError as e:
            raise ModelError(f"this key can't use {self.model}: {e.message}", "not_found") from e
        except a.APIConnectionError as e:
            raise ModelError(f"couldn't reach {'Azure' if self.azure else 'Anthropic'}; check the internet connection" + (" and the address" if self.azure else ""), "network") from e
        except a.APIStatusError as e:
            if not self.azure:
                raise ModelError(f"Anthropic answered with an error ({e.status_code})", "server") from e

    def messages(self, turns: list[Turn]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for t in turns:
            if t.role == "model":
                if t.raw is not None and t.raw_kind == self.kind:
                    content = t.raw
                else:
                    content = ([{"type": "text", "text": t.text}] if t.text else []) + [
                        {"type": "tool_use", "id": c.id, "name": c.name, "input": c.args} for c in t.calls]
                if content:
                    out.append({"role": "assistant", "content": content})
                continue
            blocks: list[dict[str, Any]] = []
            for r in t.results:
                body: list[dict[str, Any]] = [{"type": "text", "text": r.text or "(no output)"}]
                if self.vision:
                    body += [_image(i) for i in r.images]
                blocks.append({"type": "tool_result", "tool_use_id": r.call_id, "content": body, "is_error": not r.ok})
            if t.text:
                blocks.append({"type": "text", "text": t.text})
            if self.vision:
                blocks += [_image(i) for i in t.images]
            if blocks:
                out.append({"role": "user", "content": blocks})
        return out

    def complete(self, system: str, turns: list[Turn], tools: list[ToolSpec]) -> Reply:
        a = self._sdk
        req: dict[str, Any] = {
            "model": self.model, "max_tokens": self.max_output, "messages": self.messages(turns),
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            "cache_control": {"type": "ephemeral"},
        }
        if tools:
            req["tools"] = [{"name": t.name, "description": t.description, "input_schema": t.schema,
                             "eager_input_streaming": True} for t in tools]
        if self.effort:
            req["output_config"] = {"effort": self.effort}
        api = self.client.messages
        if self.fallback:
            api = self.client.beta.messages
            req["betas"], req["fallbacks"] = [_FALLBACK_BETA], "default"
        try:
            with api.stream(**req) as stream:
                msg = stream.get_final_message()
        except ValueError as e:                    # tool arguments that aren't JSON at all
            raise ModelError(f"the model's tool call could not be read: {e}", "server") from e
        except a.AuthenticationError as e:
            raise ModelError("Claude refused the key. Check it in your settings.", "auth") from e
        except a.PermissionDeniedError as e:
            raise ModelError(f"this key can't use {self.model}: {e.message}", "auth") from e
        except a.NotFoundError as e:
            raise ModelError(f"no {'deployment' if self.azure else 'model'} called {self.model}", "not_found") from e
        except a.RateLimitError as e:
            raise ModelError("Claude is rate limiting this key; try again in a minute", "rate") from e
        except a.BadRequestError as e:
            kind = "too_long" if "too long" in str(e.message).lower() else "bad_request"
            raise ModelError(str(e.message), kind) from e
        except a.APIStatusError as e:
            raise ModelError(f"Claude's servers answered {e.status_code}", "server") from e
        except a.APIConnectionError as e:
            raise ModelError("couldn't reach Claude; check the internet connection", "network") from e
        return self._reply(msg)

    def _reply(self, msg: Any) -> Reply:
        text = "\n".join(b.text for b in msg.content if b.type == "text" and b.text).strip()
        calls = [Call(b.id, b.name, dict(b.input) if isinstance(b.input, dict) else {},
                      "" if isinstance(b.input, dict) else "the arguments were not a JSON object")
                 for b in msg.content if b.type == "tool_use"]
        stop = {"tool_use": "tools", "max_tokens": "length", "refusal": "refusal",
                "model_context_window_exceeded": "length", "pause_turn": "pause"}.get(msg.stop_reason or "", "end")
        detail = ""
        if stop == "refusal" and getattr(msg, "stop_details", None):
            detail = msg.stop_details.explanation or msg.stop_details.category or ""
        if stop != "tools":
            calls = []                              # a cut-off reply can hold half a call; never run it
        u = msg.usage
        cached, written = u.cache_read_input_tokens or 0, u.cache_creation_input_tokens or 0
        usage = Usage(u.input_tokens + cached + written, u.output_tokens, cached, written=written)
        pin, pout = self.price
        usage.cost = (u.input_tokens * pin + written * pin * 1.25 + cached * self.price_cached + u.output_tokens * pout) / 1e6
        served = str(getattr(msg, "model", "") or "")
        if self.fallback and served and not served.startswith(self.model):
            usage.cost *= 1.25                      # another model stood in for a declined answer, and those can cost a quarter more
        raw = [b for b in msg.to_dict()["content"] if stop == "tools" or b.get("type") != "tool_use"]
        return Reply(text, calls, stop, detail, usage, raw, self.kind, served, None)
