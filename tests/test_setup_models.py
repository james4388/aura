"""Keys and models for a first real run: nothing secret where it can be seen, and a local server looked over before it is used."""

import argparse
import http.server
import json
import os
import stat
import sys
import threading

import pytest

from aura import cli, keys
from aura.config import Config, add_model, build_model, write_config
from aura.models import ModelError, local

KEY = "sk-ant-api03-abcDEF_123-xyz"


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AURA_HOME", str(tmp_path / "h"))
    for v in ("ANTHROPIC_API_KEY", "AURA_MODEL", "AURA_LOCAL_TOKEN"):
        monkeypatch.delenv(v, raising=False)
    yield tmp_path / "h"
    os.environ.pop("AURA_MODEL", None)
    os.environ.pop("ANTHROPIC_API_KEY", None)


@pytest.mark.skipif(os.name != "posix", reason="a made-up Keychain needs a shell")
def test_the_keychain_never_sees_a_key_on_the_command_line(home, tmp_path, monkeypatch):
    fake, box, log = tmp_path / "security", tmp_path / "box", tmp_path / "log"
    fake.write_text(f"""#!/bin/sh
echo "$@" >> {log}
case "$1" in
  -i) sed -n 's/.*-w "\\(.*\\)"$/\\1/p' > {box} ;;
  find-generic-password) [ -s {box} ] && cat {box} || exit 44 ;;
  delete-generic-password) [ -s {box} ] && rm {box} || exit 44 ;;
esac
""")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(keys, "_SECURITY", str(fake))
    monkeypatch.setattr(keys, "_keychain", lambda: True)
    assert keys.find("ANTHROPIC_API_KEY", home) == ""
    assert "Keychain" in keys.save("ANTHROPIC_API_KEY", KEY, home) and keys.find("ANTHROPIC_API_KEY", home) == KEY
    assert KEY not in log.read_text() and "ANTHROPIC_API_KEY" not in os.environ and not (home / ".env").exists()
    add_model(home, "claude", {"kind": "claude", "model": "claude-opus-5-6", "key_env": "ANTHROPIC_API_KEY"})
    assert build_model("claude", Config.load().models["claude"]).client.api_key == KEY
    assert KEY not in (home / "config.toml").read_text()
    assert keys.forget("ANTHROPIC_API_KEY", home) and not keys.find("ANTHROPIC_API_KEY", home)


@pytest.mark.parametrize("bad", ["short", 'has"quote-and-more', "two\nlines-of-text", "with space in it", ""])
def test_what_is_no_key_is_refused(home, bad):
    with pytest.raises(ValueError) as e:
        keys.save("X_KEY", bad, home)
    assert not bad or bad not in str(e.value)


@pytest.mark.skipif(sys.platform != "darwin" or os.environ.get("AURA_TRY_DESKTOP") != "1", reason="only when asked, on a real Mac")
def test_the_real_keychain(home, tmp_path):
    from aura.sandbox import Sandbox
    var = "AURA_TEST_KEY"
    try:
        assert "Keychain" in keys.save(var, KEY, home) and keys.find(var, home) == KEY
        assert keys.save(var, KEY + "2", home) and keys.find(var, home) == KEY + "2"
        # a command the model runs must not be able to read it
        sb = Sandbox(tmp_path)
        assert sb.kind == "seatbelt"
        r = sb.run(["/usr/bin/security", "find-generic-password", "-s", keys.SERVICE, "-a", var, "-w"])
        assert KEY not in r.output and r.code != 0, r.output
    finally:
        assert keys.forget(var, home)
    assert keys.find(var, home) == ""


def test_adding_a_model_keeps_the_rest_of_the_settings(tmp_path):
    f = write_config(tmp_path, tmp_path / "w", {"claude": {"kind": "claude", "model": "m"}}, {"main": "claude"})
    f.write_text(f.read_text() + "\n[mcp.notes]\ncommand = [\"x\"]\n")
    add_model(tmp_path, "local-a:1", {"kind": "chat", "model": "a:1", "base_url": "http://x/v1"})
    add_model(tmp_path, "local-a:1", {"kind": "chat", "model": "a:1", "base_url": "http://y/v1", "loaded_context": 64000})
    add_model(tmp_path, "claude", {"kind": "claude", "model": "m2"})
    c = Config.load(tmp_path)
    assert c.models["local-a:1"]["base_url"] == "http://y/v1" and c.models["claude"]["model"] == "m2" and c.mcp == {"notes": {"command": ["x"]}} and c.roles == {"main": "claude"}


class Box:
    """A made-up Ollama or LM Studio."""

    def __init__(self, kind, context=64000, tools=True, token=""):
        self.kind, self.context, self.tools, self.token, self.loaded, self.asked = kind, context, tools, token, False, []
        box = self

        class H(http.server.BaseHTTPRequestHandler):
            def answer(self, d, code=200):
                b = json.dumps(d).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                if box.token and self.headers.get("Authorization") != f"Bearer {box.token}":
                    return self.answer({}, 401)
                got = box.get(self.path)
                self.answer(got if got is not None else {}, 200 if got is not None else 404)

            def do_POST(self):
                d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    return self.answer({"capabilities": ["embedding"] if "embed" in d["model"] else ["completion", *(["tools"] if box.tools else [])], "model_info": {"q.context_length": 262144}, "details": {"quantization_level": "Q4_K_M"}})
                box.loaded = True
                box.asked.append(d)
                c = [{"id": "1", "function": {"name": "report_color", "arguments": '{"color": "green"}'}}] if d.get("tools") else []
                self.answer({"model": d["model"], "choices": [{"message": {"content": "" if c else '<tool_call>{"name": "report_color", "arguments": {"color": "green"}}</tool_call>', "tool_calls": c}, "finish_reason": "stop"}], "usage": {}})

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"127.0.0.1:{self.srv.server_port}"

    def get(self, path):
        if self.kind == "ollama":
            return {"/api/tags": {"models": [{"name": "qwen3.8:27b", "size": 18e9}, {"name": "embed:1", "size": 1}]},
                    "/api/ps": {"models": [{"name": "qwen3.8:27b", "context_length": self.context}] if self.loaded else []}}.get(path)
        return {"/api/v1/models": {"models": [{"type": "llm", "key": "g/m", "loaded_instances": [{"id": "g/m", "config": {"context_length": self.context}}] if self.loaded else [], "max_context_length": 131072,
                                               "quantization": {"name": "4bit"}, "capabilities": {"vision": True, "trained_for_tool_use": self.tools}}, {"type": "embedding", "key": "e"}]}}.get(path)


@pytest.fixture
def box():
    made = []

    def build(*a, **kw):
        made.append(Box(*a, **kw))
        return made[-1]
    yield build
    for b in made:
        b.srv.shutdown()


def args(url, *item):
    return argparse.Namespace(at=url, item=list(item), yes=True)


@pytest.mark.parametrize("kind,name", [("ollama", "local-qwen3.8:27b"), ("lmstudio", "local-g-m")])
def test_a_model_on_another_computer_is_found_tried_and_kept(home, box, kind, name):
    b = box(kind)
    assert cli._pick_local(args(b.url)) == name
    d = Config.load().models[name]
    assert d["loaded_context"] == 64000 and d["context"] == 64000 and d["tools"] == "native" and d["base_url"] == f"http://{b.url}/v1" and d["quantization"]
    assert Config.load().model_name() == name


def test_a_model_loaded_with_too_little_context_is_refused(home, box):
    with pytest.raises(ModelError, match="only 4,096 tokens"):
        cli._pick_local(args(box("ollama", context=4096).url))


def test_a_model_without_tool_support_works_through_text(home, box):
    b = box("ollama", tools=False)
    with pytest.raises(ModelError, match="no model there can use tools"):
        cli._pick_local(args(b.url))
    assert Config.load().models == {}
    name = cli._pick_local(args(b.url, "qwen3.8:27b"))
    assert Config.load().models[name]["tools"] == "text"


def test_a_server_that_wants_a_token_gets_it_from_the_prompt(home, box, monkeypatch):
    b = box("lmstudio", token="tok-12345678")
    monkeypatch.setattr(keys, "ask", lambda what: "tok-12345678")
    monkeypatch.setattr(keys, "_keychain", lambda: False)
    name = cli._pick_local(args(b.url))
    assert "tok-12345678" not in (home / "config.toml").read_text() and Config.load().models[name]["key_env"] == "AURA_LOCAL_TOKEN"
    os.environ.pop("AURA_LOCAL_TOKEN", None)


def test_nothing_there_says_so(home):
    with pytest.raises(ModelError, match="nothing answers"):
        local.look("127.0.0.1:9")


def test_the_key_is_tried_for_free_before_anything_runs(home, monkeypatch, capsys):
    """No key: ask. Refused: ask again. A Console sign-in: use it and ask nothing."""
    good, seen = KEY + "-good", []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.path)
            ok = self.headers.get("x-api-key") == good or self.headers.get("Authorization") in (f"Bearer {good}", "Bearer signed-in")
            b = json.dumps({"id": "claude-opus-5-6", "type": "model", "display_name": "x", "created_at": "2026-01-01T00:00:00Z"} if ok else {"type": "error", "error": {"type": "authentication_error", "message": "no"}}).encode()
            self.send_response(200 if ok else 401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("HOME", str(home))
        for v in ("ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
            monkeypatch.delenv(v, raising=False)
        monkeypatch.setattr(keys, "_keychain", lambda: False)
        add_model(home, "claude", {"kind": "claude", "model": "claude-opus-5-6", "key_env": "ANTHROPIC_API_KEY", "base_url": f"http://127.0.0.1:{srv.server_port}"})
        typed = ["bad key", KEY, good]
        monkeypatch.setattr(keys, "ask", lambda what: typed.pop(0))
        assert cli._pick_paid("claude") == "claude" and not typed
        out = capsys.readouterr().out
        assert "Not kept" in out and "refused that key" in out and KEY not in out and all(p == "/v1/models/claude-opus-5-6" for p in seen)
        keys.forget("ANTHROPIC_API_KEY", home)
        monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "signed-in")
        assert cli._pick_paid("claude") == "claude" and "ant auth login" in capsys.readouterr().out
        monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN")
        monkeypatch.setattr(keys, "ask", lambda what: "")
        with pytest.raises(ModelError, match="nothing was run"):
            cli._pick_paid("claude")
    finally:
        srv.shutdown()


def test_a_paid_run_needs_a_yes(home, box, monkeypatch, capsys):
    """From the command line to the question about money, with a server that has a price."""
    b = box("ollama")
    add_model(home, "priced", {"kind": "chat", "model": "qwen3.8:27b", "base_url": f"http://{b.url}/v1", "price_in": 4.0, "price_out": 20.0})
    asked = []
    monkeypatch.setattr("builtins.input", lambda q="": asked.append(q) or "n")
    assert cli.main(["lab", "bench", "priced", "--family", "settings"]) == 1
    out = capsys.readouterr().out
    assert "Tools alone" not in out and "3 of 3" in out and "Likely $" in out and "stops by itself before $3.00" in out and "nothing was spent" in out
    assert asked == ["Go on? y or n: "] and not b.asked


def test_picking_which_model_does_the_work(tmp_path, monkeypatch, capsys):
    from aura.cli import main
    from aura.config import Config, add_model, set_main
    monkeypatch.setenv("AURA_HOME", str(tmp_path))
    for n in ("gemma4:31b", "gemma4:26b-nvfp4"):
        add_model(tmp_path, "local-" + n, {"kind": "chat", "model": n, "base_url": "http://127.0.0.1:1/v1"})
    assert Config.load().model_name() == "local-gemma4:31b"
    assert main(["use", "26b"]) == 0 and Config.load().model_name() == "local-gemma4:26b-nvfp4"
    assert main(["use", "gemma4"]) == 1 and "2 models" in capsys.readouterr().err and Config.load().model_name() == "local-gemma4:26b-nvfp4"
    assert main(["use"]) == 0 and "* local-gemma4:26b-nvfp4" in capsys.readouterr().out
    assert main(["run", "--model", "nope", "x"]) == 1
    f = tmp_path / "config.toml"
    f.write_text('check = false\n\n[models.a]\nkind = "chat"\nmodel = "a"\nbase_url = "http://x"\n[models.b]\nkind = "chat"\nmodel = "b"\nbase_url = "http://x"\n')
    set_main(tmp_path, "b")
    assert Config.load().model_name() == "b" and not Config.load().check


def answers(monkeypatch, *said):
    left, asked = list(said), []

    def fake(prompt=""):
        asked.append(prompt)
        return left.pop(0)
    monkeypatch.setattr("builtins.input", fake)
    return asked


def test_setup_asks_only_where_a_server_is(home, box, monkeypatch, capsys):
    """It once asked for the model's exact name, its address and whether it sees pictures, all of which the server tells."""
    b = box("ollama")
    asked = answers(monkeypatch, "3", "127.0.0.1:9", b.url, "")
    assert cli.main(["setup"]) == 0
    assert len(asked) == 4 and "Address" in asked[1] and "Address" in asked[2] and "Folder" in asked[3]
    assert "nothing answers" in capsys.readouterr().out
    d = Config.load().models[Config.load().model_name()]
    assert d["model"] == "qwen3.8:27b" and d["base_url"] == f"http://{b.url}/v1" and d["context"] == 64000
    # again, for another one: what was there stays, and the folder isn't asked for again
    asked = answers(monkeypatch, "4", box("lmstudio").url)
    assert cli.main(["setup"]) == 0 and len(asked) == 2
    assert Config.load().model_name() == "local-g-m" and len(Config.load().models) == 2


def test_a_job_with_an_address_needs_no_setup(home, box, monkeypatch, capsys):
    b, gone = box("ollama"), []
    monkeypatch.setattr(cli, "_go", lambda aura, p, run: gone.append((aura.cfg.model_name(), run.goal)) or 0)
    monkeypatch.setattr("builtins.input", lambda *_: pytest.fail("it asked something"))
    assert cli.main(["run", "--at", b.url, "--model", "27b", "say hello"]) == 0
    n = len(b.asked)
    assert n and gone == [("local-qwen3.8:27b", "say hello")] and Config.load().models["local-qwen3.8:27b"]["model"] == "qwen3.8:27b"
    for more in (["--at", b.url, "--model", "27b"], ["--at", b.url], ["--model", "27b"], []):
        monkeypatch.delenv("AURA_MODEL", raising=False)
        assert cli.main(["run", *more, "again"]) == 0
    assert len(b.asked) == n and len(gone) == 5 and {g[0] for g in gone} == {"local-qwen3.8:27b"}       # it is known now, so not tried again
    monkeypatch.delenv("AURA_MODEL", raising=False)


def test_a_computer_with_no_settings_says_so(home, capsys, monkeypatch):
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(""))
    assert cli.main(["run", "--model", "26b", "x"]) == 1
    out = capsys.readouterr()
    assert "This computer has no settings for Aura yet" in out.out and "aura setup" in out.err


@pytest.mark.parametrize("kind,typed,want", [("lmstudio", "box.local", "http://box.local:1234"), ("vllm", "http://box.local/v1", "http://box.local:8000"), ("ollama", "", "http://127.0.0.1:11434"), ("ollama", "10.0.0.5:99", "http://10.0.0.5:99")])
def test_an_address_gets_the_port_of_its_kind(monkeypatch, kind, typed, want):
    from aura.models.local import address
    seen = []
    monkeypatch.setattr(cli, "_find_local", lambda at, part, yes: seen.append(address(at)) or ("x", {}))
    answers(monkeypatch, typed)
    cli._own_server(kind)
    assert seen == [want]


@pytest.mark.skipif(sys.platform != "darwin", reason="a Mac's own picture tool")
def test_macs_picture_tool_works_behind_the_wall(tmp_path):
    from PIL import Image

    from aura.sandbox import Sandbox
    Image.new("RGB", (900, 600), "teal").save(tmp_path / "a.png")
    sb = Sandbox(tmp_path)
    r = sb.run(["/usr/bin/sips", "-Z", "300", "a.png", "--out", "b.png"], cwd=tmp_path)
    assert r.code == 0 and Image.open(tmp_path / "b.png").size == (300, 200), r.output
    r = sb.run(["/bin/sh", "-c", 'touch "$(getconf DARWIN_USER_TEMP_DIR)/aura-was-here"'])      # and nothing else in that folder
    assert r.code != 0, r.output
