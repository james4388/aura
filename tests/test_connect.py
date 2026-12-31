"""One form for every kind of model server: what it asks of each, what it keeps, and where a key may go."""

import http.server
import json
import os
import sys
import threading
from types import SimpleNamespace

import pytest

from aura import connect as c
from aura import cli, keys
from aura.config import Config, build_model, remove_model, set_role, set_top
from aura.measure import describe
from aura.models import ModelError, ResponsesModel, Turn

KEY = "sk-made-up-key-123456"


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "h"
    monkeypatch.setenv("AURA_HOME", str(h))
    monkeypatch.delenv("AURA_MODEL", raising=False)
    box = {}                                          # stands in for the Keychain, so a test leaves nothing on a real computer
    monkeypatch.setattr(keys, "find", lambda var, home: os.environ.get(var) or box.get(var, ""))
    monkeypatch.setattr(keys, "save", lambda var, value, home: box.__setitem__(var, value) or "a box")
    yield h


@pytest.fixture
def server():
    """A made-up model server. ``pages`` maps a path to its answer, a number to that status."""
    pages, seen = {}, []

    class H(http.server.BaseHTTPRequestHandler):
        def _go(self, body=None):
            seen.append((self.path, dict(self.headers), body))
            got = pages.get(self.path.split("?")[0], 404)
            got = got(self.headers, body) if callable(got) else got
            data = json.dumps(got if not isinstance(got, int) else {"error": "no"}).encode()
            self.send_response(got if isinstance(got, int) else 200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._go()

        def do_POST(self):
            self._go(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    srv.pages, srv.seen, srv.url = pages, seen, f"http://127.0.0.1:{srv.server_port}"
    yield srv
    srv.shutdown()


def green(headers, body):
    return {"choices": [{"finish_reason": "tool_calls", "message": {"content": "", "tool_calls": [{"id": "1", "function": {"name": "report_color", "arguments": '{"color":"green"}'}}]}}], "usage": {"prompt_tokens": 9, "completion_tokens": 3}}


def test_a_server_at_home_is_listed_tried_and_kept_under_its_name(home, server):
    server.pages.update({"/api/tags": {"models": [{"name": "gem:26b", "size": 17e9}, {"name": "gem:31b", "size": 20e9}]}, "/api/ps": {"models": [{"name": "gem:26b", "context_length": 65536}]},
                         "/api/show": {"capabilities": ["completion", "tools", "vision"], "model_info": {"x.context_length": 262144}}, "/v1/chat/completions": green})
    got = c.connect(home, "ollama", server.url)
    assert got["listed"] and [m["name"] for m in got["models"]] == ["gem:26b", "gem:31b"]
    r = c.save(home, "ollama", server.url, got["models"][0], label="Home server")
    cfg = Config.load(home)
    d = cfg.models[r["name"]]
    assert cfg.model_name() == r["name"] == "local-gem:26b" and d["label"] == "Home server" and d["context"] == 65536 and d["size_gb"] == 17.0 and "key_env" not in d
    r2 = c.save(home, "ollama", server.url, got["models"][1], label="Home server", main=False)
    assert Config.load(home).model_name() == r["name"] and r2["name"] in Config.load(home).models
    assert c.together(Config.load(home), [r["name"], r2["name"]]) == {"fit": False, "out": [r2["name"]]}      # only the first is in its memory


def test_a_server_that_cant_list_gets_the_name_typed(home, server):
    server.pages["/llm/v1/chat/completions"] = green
    got = c.connect(home, "compatible", server.url + "/llm/v1")
    assert got == {"base_url": server.url + "/llm/v1", "listed": False, "models": []}
    r = c.save(home, "compatible", server.url + "/llm/v1", {"name": "my-model"}, key=KEY, label="Desk")
    d = Config.load(home).models[r["name"]]
    assert d["key_env"] == "AURA_KEY_DESK" and d["base_url"].endswith("/llm/v1") and KEY not in (home / "config.toml").read_text()
    assert server.seen[-1][1]["Authorization"] == f"Bearer {KEY}"


def test_a_wrong_key_and_an_empty_address_are_told_apart(home, server):
    server.pages["/x/models"] = lambda h, b: {"data": [{"id": "m1", "context_length": 200000}]} if h.get("Authorization") == f"Bearer {KEY}" else 401
    with pytest.raises(ModelError, match="wants a key"):
        c.connect(home, "compatible", server.url + "/x")
    with pytest.raises(ModelError, match="refused this key"):
        c.connect(home, "compatible", server.url + "/x", "sk-another-key-000")
    assert c.connect(home, "compatible", server.url + "/x", KEY)["models"][0]["max_context"] == 200000
    with pytest.raises(ModelError, match="nothing answers"):
        c.connect(home, "ollama", "http://127.0.0.1:9")
    with pytest.raises(ModelError, match="isn't an address"):
        c.connect(home, "compatible", "file:///etc/passwd")


def test_a_key_never_goes_out_unlocked_without_a_word(home, monkeypatch):
    sent = []
    monkeypatch.setattr(c.httpx2, "get", lambda *a, **k: sent.append(a))
    with pytest.raises(ModelError) as e:
        c.connect(home, "compatible", "http://models.example.com/v1", KEY)
    assert e.value.kind == "unsafe" and "no lock" in str(e.value) and not sent
    assert c.connect(home, "compatible", "http://models.example.com/v1", KEY, anyway=True)["listed"] is False and not sent
    for home_ in ("http://10.0.0.5:11434", "http://127.0.0.1:1", "http://studio.local:1234", "https://x.example.com"):
        assert not c.unsafe(home_)
    assert c.unsafe("http://8.8.8.8/v1") and c.unsafe("http://x.example.com") and c.unsafe("http://10.0.0.5.example.com")


def test_a_kept_key_is_used_again_but_only_for_its_own_server(home, server, monkeypatch):
    server.pages["/x/models"] = {"data": [{"id": "m1"}]}
    server.pages["/x/chat/completions"] = green
    c.save(home, "compatible", server.url + "/x", {"name": "m1"}, key=KEY, label="Desk")
    c.connect(home, "compatible", server.url + "/x", label="Desk")
    assert server.seen[-1][1]["Authorization"] == f"Bearer {KEY}"
    server.pages["/y/models"] = {"data": [{"id": "m1"}]}
    c.connect(home, "compatible", server.url + "/y", label="Desk")
    assert "Authorization" not in server.seen[-1][1]
    with pytest.raises(ModelError, match="another connection called Desk"):
        c.save(home, "compatible", server.url + "/y", {"name": "m1"}, key="sk-another-key-000", label="Desk")


def test_a_paid_service_is_listed_but_never_tried(home, monkeypatch):
    asked = []

    def get(url, headers=None, **k):
        asked.append((url, headers))
        rows = {"data": [{"id": x} for x in ("gpt-6.1-terra", "gpt-6.1-sol", "text-embedding-3", "gpt-6-audio", "dall-e-3")]} if "openai.com" in url else {"models": [
            {"name": "models/gemini-3.8-flash", "inputTokenLimit": 1048576, "supportedGenerationMethods": ["generateContent"]}, {"name": "models/embed-2", "supportedGenerationMethods": ["embedContent"]}]}
        return type("R", (), {"status_code": 200, "json": lambda self: rows, "text": ""})()
    monkeypatch.setattr(c.httpx2, "get", get)
    monkeypatch.setattr(c, "warm", lambda m: pytest.fail("a paid model was asked something"))
    got = c.connect(home, "openai", "", KEY)
    assert [m["name"] for m in got["models"]] == ["gpt-6.1-sol", "gpt-6.1-terra"]
    r = c.save(home, "openai", "", got["models"][1], key=KEY, label="OpenAI")
    d = Config.load(home).models[r["name"]]
    assert (d["kind"], d["price_in"], d["price_cached"], d["price_out"], d["context"]) == ("openai", 1.0, 0.05, 5.0, 250_000) and r["price"]
    g = c.connect(home, "gemini", "", KEY)
    assert [m["name"] for m in g["models"]] == ["gemini-3.8-flash"] and asked[-1][1] == {"x-goog-api-key": KEY} and KEY not in asked[-1][0]
    r = c.save(home, "gemini", "", {"name": "gemini-9-new"}, key=KEY, main=False)
    assert not r["price"]                             # not known: the form asks, because the spending limit needs it
    r = c.save(home, "gemini", "", {"name": "gemini-9-new"}, key=KEY, main=False, price=[2, 8])
    assert r["price"] and Config.load(home).models["gemini-9-new"]["price_out"] == 8.0


def test_a_model_keeps_the_name_it_has_and_what_was_learned_under_it(home, server):
    server.pages["/v1/chat/completions"] = green
    server.pages["/v1/models"] = {"data": [{"id": "m1"}]}
    home.mkdir()
    (home / "config.toml").write_text(f'[roles]\nmain = "old name"\n\n[models."old name"]\nkind = "chat"\nmodel = "m1"\nbase_url = "{server.url}/v1"\ncontext = 5\n', encoding="utf-8")
    assert c.save(home, "compatible", server.url, {"name": "m1"}, label="Desk")["name"] == "old name"
    assert list(Config.load(home).models) == ["old name"]


def test_the_settings_file_changes_only_where_asked(home):
    home.mkdir()
    f = home / "config.toml"
    f.write_text('# mine\nworkspace = "/a"\nfolders = []\n\n[limits]   # here\nsteps = 9\n\n[roles]   # who\nmain = "a"\n\n[models.a]\nmodel = "x"\n\n[models."b:1"]\nmodel = "y"\n', encoding="utf-8")
    set_role(home, "planner", "b:1")
    set_role(home, "checker", "b:1")
    set_role(home, "planner", "a")
    set_top(home, "folders", ["/c", "/d"])
    set_top(home, "learn", False)
    cfg = Config.load(home)
    assert cfg.roles == {"main": "a", "planner": "a", "checker": "b:1"} and [p.name for p in cfg.folders] == ["c", "d"] and not cfg.learn and cfg.max_steps == 9
    remove_model(home, "b:1")
    cfg = Config.load(home)
    assert cfg.roles == {"main": "a", "planner": "a"} and list(cfg.models) == ["a"] and "# mine" in f.read_text() and "# who" in f.read_text()
    set_role(home, "planner", "")
    assert Config.load(home).roles == {"main": "a"}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' Credential Manager")
def test_windows_keeps_keys_in_its_credential_manager(tmp_path):
    var = "AURA_KEY_ONLY_A_TEST"
    try:
        assert "Credential Manager" in keys.save(var, KEY, tmp_path) and keys.find(var, tmp_path) == KEY and not (tmp_path / ".env").exists()
        assert keys.save(var, KEY + "x", tmp_path) and keys.find(var, tmp_path) == KEY + "x"
    finally:
        assert keys.forget(var, tmp_path) and keys.find(var, tmp_path) == ""


def test_a_mac_that_keeps_aura_off_the_network_is_named(monkeypatch):
    from aura.models import openai
    monkeypatch.setattr(openai.sys, "platform", "darwin")
    no_way = OSError("[Errno 65] No route to host")
    assert "Local Network" in openai.nothing("http://10.0.0.5:11434", no_way, "Is it on?")
    assert openai.nothing("http://10.0.0.5:11434", OSError("Connection refused"), "Is it on?").endswith("Is it on?")
    assert "Local Network" not in openai.nothing("http://127.0.0.1:11434", no_way, "Is it on?")


def test_claude_through_azure(home, server, monkeypatch):
    """Azure can't list models and takes only its own key. The key and the deployment's name are tried by counting the words of a greeting, which is free."""
    real = "https://my-place.services.ai.azure.com"
    for typed in ("", "/anthropic", "/anthropic/v1/messages", "/anthropic/v1/message/", "/anthropic/v1"):
        assert c.tidy("anthropic", real + typed) == real + "/anthropic" and c.azure(real + typed)
    assert c.tidy("anthropic", "my-place.services.ai.azure.com/anthropic/v1/message") == real + "/anthropic"
    assert c.tidy("anthropic", "https://api.anthropic.com/v1/messages") == "https://api.anthropic.com" and not c.azure("https://services.ai.azure.com.example.com/anthropic")
    assert c.price_of("team-claude-sonnet-5-6-eu", real) == c.PRICES["claude-sonnet-5-6"] and c.price_of("team", real) is None and c.price_of("DeepSeek-V4-Pro", real) is None and c.price_of("DeepSeek-V4-Pro")

    monkeypatch.setattr(c, "azure", lambda url: "127.0.0.1" in url)
    monkeypatch.setattr(c, "tidy", lambda t, url: server.url + "/anthropic")
    for v in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY"):
        monkeypatch.setenv(v, "not-for-azure")
    with pytest.raises(ModelError, match="needs its own key"):
        c.connect(home, "anthropic", server.url)
    got = c.connect(home, "anthropic", server.url, KEY)
    assert not got["listed"] and "deployment" in got["say"] and not server.seen
    server.pages["/anthropic/v1/messages/count_tokens"] = lambda h, b: 401 if KEY not in h.values() else {"input_tokens": 8} if b["model"] == "sonnet" else 404
    with pytest.raises(ModelError, match="Azure refused"):
        c.save(home, "anthropic", server.url, {"name": "sonnet"}, key="sk-wrong-key-000")
    with pytest.raises(ModelError, match="no deployment called opus"):
        c.save(home, "anthropic", server.url, {"name": "opus"}, key=KEY)
    assert not (home / "config.toml").exists()
    r = c.save(home, "anthropic", server.url, {"name": "sonnet"}, key=KEY, price=[2, 10])
    d = Config.load(home).models[r["name"]]
    assert d["azure"] and d["vision"] and d["label"] == "Azure" and d["key_env"] == "AURA_KEY_AZURE" and d["base_url"] == server.url + "/anthropic"
    assert all("not-for-azure" not in " ".join(h.values()) for _, h, _ in server.seen)

    server.pages["/anthropic/v1/messages"] = 404
    with pytest.raises(ModelError, match="no deployment"):
        build_model("sonnet", d).complete("s", [Turn("user", "hi")], [])
    assert describe(build_model("sonnet", d))["provider"] == describe(ResponsesModel("m", base_url=real + "/openai/v1"))["provider"] == "Azure"
    path, h, body = server.seen[-1]
    assert body["model"] == "sonnet" and "fallbacks" not in body and KEY in h.values()
    monkeypatch.setattr(keys, "find", lambda var, home: "")
    with pytest.raises(ModelError, match="needs a key"):       # never Anthropic's own key or sign-in instead
        build_model("sonnet", d)


def test_a_paid_model_by_its_bare_name_leaves_the_everyday_one_alone(home, server, monkeypatch, capsys):
    monkeypatch.setitem(c.TYPES["openai"], "url", server.url + "/v1")
    monkeypatch.setitem(ResponsesModel.__init__.__kwdefaults__, "base_url", server.url + "/v1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    home.mkdir()
    (home / "config.toml").write_text('[roles]\nmain = "gem"\n\n[models.gem]\nkind = "chat"\nmodel = "gem"\nbase_url = "http://10.0.0.5:11434/v1"\n', encoding="utf-8")
    server.pages["/v1/models/gpt-6.2-sol"] = lambda h, b: {"id": "gpt-6.2-sol"} if h.get("Authorization") == f"Bearer {KEY}" else 401
    typed, asked = ["sk-wrong-key-000", KEY], []
    monkeypatch.setattr(keys, "ask", lambda what: asked.append(what) or typed.pop(0))
    monkeypatch.setattr(keys, "find", lambda var, home, box={}: box.get(var, ""))
    box = keys.find.__defaults__[0]
    monkeypatch.setattr(keys, "save", lambda var, value, home: box.__setitem__(var, value) or "a box")
    monkeypatch.setattr(keys, "forget", lambda var, home: box.pop(var, None))
    assert cli._pick_paid("gpt-6.2-sol") == "gpt-6.2-sol" and asked == ["OpenAI key"] * 2 and "OpenAI refused that key" in capsys.readouterr().out
    cfg = Config.load(home)
    d = cfg.models["gpt-6.2-sol"]
    assert cfg.model_name() == "gem" and (d["kind"], d["price_in"], d["price_out"], d["key_env"], d["vision"]) == ("openai", 2.0, 10.0, "OPENAI_API_KEY", True)
    assert cli._pick_paid("gpt-6.2-sol") and len(asked) == 2 and all(p == "/v1/models/gpt-6.2-sol" for p, _, _ in server.seen)
    m = cli._planner(SimpleNamespace(cfg=SimpleNamespace(models={}), model=lambda role: SimpleNamespace(name="gem")), SimpleNamespace(planner="gpt-6.2-sol", at="10.0.0.5", yes=False, limit=None))
    assert m.model == "gpt-6.2-sol"      # it isn't looked for on the server at home
    with pytest.raises(ModelError, match="can't use gpt-6.1-terra"):
        cli._pick_paid("gpt-6.1-terra")
    with pytest.raises(ModelError, match="don't know what gpt-99 costs"):
        cli._pick_paid("gpt-99")
    with pytest.raises(ModelError, match="who makes it"):
        cli._pick_paid("something")
    assert list(Config.load(home).models) == ["gem", "gpt-6.2-sol"]


def test_what_openai_newly_keeps_costs_a_quarter_more(server):
    server.pages["/v1/responses"] = {"status": "completed", "output": [], "usage": {"input_tokens": 1000, "output_tokens": 100, "input_tokens_details": {"cached_tokens": 200, "cache_write_tokens": 600}}}
    u = ResponsesModel("m", base_url=server.url + "/v1", price=(2.0, 10.0), price_cached=0.1).complete("s", [Turn("user", "hi")], []).usage
    assert u.written == 600 and abs(u.cost * 1e6 - (200 * 2 + 600 * 2.5 + 200 * .1 + 100 * 10)) < 1e-6
