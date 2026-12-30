"""What goes over the wire to each kind of model, against small made-up servers."""

import http.server
import json
import threading

import pytest

from aura.config import build_model
from aura.models import Call, Image, ModelError, Result, ToolSpec, Turn

TOOLS = [ToolSpec("add", "Add two numbers", {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]})]
PIC = Image(b"\x89PNG....", "image/png")


@pytest.fixture
def server():
    """serve(answer, ...) -> address; each answer is a dict (JSON), a list (stream of events) or an int (error status)."""
    made = []

    def serve(*answers):
        got, todo = [], list(answers)

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append((self.path, dict(self.headers), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
                a = todo.pop(0) if len(todo) > 1 else todo[0]
                status, body, kind = 200, b"", "application/json"
                if isinstance(a, tuple):
                    status, a = a
                if isinstance(a, list):
                    body, kind = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in a).encode(), "text/event-stream"
                else:
                    body = json.dumps(a).encode()
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        made.append(s)
        return f"http://127.0.0.1:{s.server_port}", got

    yield serve
    for s in made:
        s.shutdown()


def turns():
    return [Turn("user", "go"), Turn("model", "ok", calls=[Call("c1", "add", {"a": 1})]), Turn("user", "", results=[Result("c1", "2", True, [PIC]), ])]


def claude_stream(blocks, stop="tool_use"):
    ev = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "x", "content": [], "stop_reason": None, "stop_sequence": None,
                                                "usage": {"input_tokens": 100, "output_tokens": 1, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 0}}}]
    for n, (start, deltas) in enumerate(blocks):
        ev.append({"type": "content_block_start", "index": n, "content_block": start})
        ev += [{"type": "content_block_delta", "index": n, "delta": d} for d in deltas]
        ev.append({"type": "content_block_stop", "index": n})
    return [*ev, {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 50}}, {"type": "message_stop"}]


THINK = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "thinking_delta", "thinking": "hm"}, {"type": "signature_delta", "signature": "sig"}])
USE = ({"type": "tool_use", "id": "t1", "name": "add", "input": {}}, [{"type": "input_json_delta", "partial_json": '{"a": '}, {"type": "input_json_delta", "partial_json": "5}"}])


def claude(url):
    return build_model("c", {"kind": "claude", "model": "claude-opus-5-6", "base_url": url, "price_in": 4, "price_out": 20})


def test_claude(server, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    url, got = server(claude_stream([THINK, ({"type": "text", "text": ""}, [{"type": "text_delta", "text": "Adding."}]), USE]))
    r = claude(url).complete("be good", turns(), TOOLS)
    assert (r.text, r.stop, r.calls[0].args) == ("Adding.", "tools", {"a": 5}) and r.usage.input == 1000 and r.usage.cached == 900 and r.usage.cost > 0
    path, _, body = got[0]
    assert path.startswith("/v1/messages") and body["stream"] and body["tools"][0]["eager_input_streaming"] and body["system"][0]["cache_control"]
    result = body["messages"][2]["content"][0]
    assert result["type"] == "tool_result" and result["content"][1]["type"] == "image" and body["messages"][1]["content"][1]["type"] == "tool_use"
    # thinking goes back word for word, or the model refuses the conversation
    url, got = server(claude_stream([({"type": "text", "text": ""}, [{"type": "text_delta", "text": "Done"}])], "end_turn"))
    r2 = claude(url).complete("s", [Turn("user", "go"), Turn("model", r.text, calls=r.calls, raw=r.raw, raw_kind=r.raw_kind), Turn("user", "", results=[Result("t1", "5")])], TOOLS)
    think = got[0][2]["messages"][1]["content"][0]
    assert think == {"type": "thinking", "thinking": "hm", "signature": "sig"} and r2.stop == "end"


def test_claude_cut_off_call_is_never_run(server, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    url, _ = server(claude_stream([USE], "max_tokens"))
    r = claude(url).complete("s", [Turn("user", "go")], TOOLS)
    assert r.stop == "length" and not r.calls and not [b for b in r.raw if b["type"] == "tool_use"]


@pytest.mark.parametrize("status, text, kind", [(401, "bad key", "auth"), (404, "no model", "not_found"), (400, "prompt is too long: 9 tokens", "too_long"), (400, "bad", "bad_request")])
def test_claude_errors(server, monkeypatch, status, text, kind):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    url, _ = server((status, {"type": "error", "error": {"type": "x", "message": text}}))
    with pytest.raises(ModelError) as e:
        claude(url).complete("s", [Turn("user", "go")], [])
    assert e.value.kind == kind


def test_openai_responses(server, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    out = [{"type": "reasoning", "id": "r", "encrypted_content": "zz"}, {"type": "function_call", "call_id": "f1", "name": "add", "arguments": '{"a": 3}'}]
    url, got = server({"output": out, "status": "completed", "usage": {"input_tokens": 10, "output_tokens": 5}})
    m = build_model("o", {"kind": "openai", "model": "gpt-x", "base_url": url, "key_env": "OPENAI_API_KEY"})
    r = m.complete("sys", turns(), TOOLS)
    assert r.calls[0].args == {"a": 3} and r.raw == out
    path, head, body = got[0]
    assert path == "/responses" and head["Authorization"] == "Bearer k" and body["store"] is False and body["instructions"] == "sys"
    assert [i.get("type", i.get("role")) for i in body["input"]] == ["user", "assistant", "function_call", "function_call_output"]
    m.complete("sys", [Turn("user", "go"), Turn("model", "", calls=r.calls, raw=r.raw, raw_kind=r.raw_kind), Turn("user", "", results=[Result("f1", "x", False)])], TOOLS)
    assert got[1][2]["input"][1:3] == out and got[1][2]["input"][3]["output"] == "ERROR: x"


def chat(url, **kw):
    return build_model("l", {"kind": "chat", "model": "qwen", "base_url": url + "/v1", **kw})


def answer(finish="stop", **m):
    return {"choices": [{"message": {"role": "assistant", **m}, "finish_reason": finish}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}


def test_local_model_with_tools(server):
    url, got = server(answer("tool_calls", content="<think>secret plan</think>Sure", tool_calls=[{"id": "a", "type": "function", "function": {"name": "add", "arguments": '{"a": 2}'}}]))
    r = chat(url).complete("sys", turns(), TOOLS)
    assert r.text == "Sure" and r.calls[0].args == {"a": 2}
    body = got[0][2]
    assert [m["role"] for m in body["messages"]] == ["system", "user", "assistant", "tool", "user"] and "can't see pictures" in body["messages"][-1]["content"]
    chat(url, vision=True).complete("sys", turns(), TOOLS)
    assert got[1][2]["messages"][-1]["content"][1]["type"] == "image_url"


def test_local_model_that_writes_calls_as_text(server):
    url, got = server(answer(content='I will.\n<tool_call>\n{"name": "add", "arguments": {"a": 9}}\n</tool_call>'))
    for mode in ("native", "text"):
        r = chat(url, tools=mode).complete("sys", turns(), TOOLS)
        assert r.calls[0].args == {"a": 9} and r.text == "I will."
    body = got[1][2]
    assert "tools" not in body and "# The tools" in body["messages"][0]["content"] and "<tool_result" in body["messages"][-1]["content"]


def test_local_model_with_broken_arguments_is_told(server):
    url, _ = server(answer("tool_calls", content=None, tool_calls=[{"function": {"name": "add", "arguments": "{a: 2"}}]))
    assert "not valid JSON" in chat(url).complete("s", [Turn("user", "go")], TOOLS).calls[0].error


def test_busy_server_is_tried_again_and_a_missing_one_is_named(server, monkeypatch):
    monkeypatch.setattr("aura.models.openai.time.sleep", lambda s: None)
    url, got = server((503, {"error": "busy"}), answer(content="hi"))
    assert chat(url).complete("s", [Turn("user", "go")], []).text == "hi" and len(got) == 2
    with pytest.raises(ModelError, match="model server running"):
        chat("http://127.0.0.1:9").complete("s", [Turn("user", "go")], [])
