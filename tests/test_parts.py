"""The gate's rules, the sandbox, skills, add-ons and settings."""

import sys
import textwrap
from pathlib import Path

import pytest
from helpers import FakeModel, call

from aura.config import PRESETS, Config, save_key, write_config
from aura.gate import button_risks, command_risks, key_risks
from aura.sandbox import Sandbox

BUTTONS = [
    ("Buy now", "", {}, {"money"}), ("Place your order", "", {}, {"money"}), ("Continue", "Order total $20", {}, {"money"}), ("Continue", "Step 1 of 3", {}, set()),
    ("Send", "", {}, {"send"}), ("Send feedback about cats and dogs in the park", "", {"role": "link"}, set()), ("Delete", "", {}, {"delete"}),
    ("OK", "This file already exists. Replace it?", {"modal": True}, {"delete"}), ("OK", "Done", {"modal": True}, set()), ("Cancel subscription", "", {}, {"delete"}), ("Cancel", "", {}, set()),
    ("Sign in", "", {}, {"sign_in"}), ("I agree", "", {}, {"terms"}), ("Install", "", {}, {"install"}), ("Dark mode", "", {"role": "checkbox", "app": "System Settings"}, {"settings"}),
    ("Search", "", {}, set()), ("Save", "", {}, set()), ("Mua ngay", "", {}, {"money"}), ("Xóa", "", {}, {"delete"}), ("Gửi", "", {}, {"send"}), ("How to send money abroad safely", "", {"role": "link"}, set()),
]


@pytest.mark.parametrize("name, around, kw, want", BUTTONS)
def test_buttons(name, around, kw, want):
    assert button_risks(name, around, **kw) == want


def test_keys():
    assert key_risks("Ctrl+Enter", app="Outlook") == {"send"} and key_risks("Enter", app="Slack") == {"send"} and key_risks("Enter") == set()
    assert key_risks("Enter", "Buy now") == {"money"} and key_risks("Delete", app="Finder") == {"delete"} and key_risks("Delete", app="Notepad") == set()


def test_commands():
    out = lambda c: command_risks(c, confined=False, network=True) - {"command"}                 # noqa: E731
    assert out("git push origin main") == {"send"} and out("rm -rf build") == {"delete"} and out("pip install x") == {"install"} and out("ls -la") == set()
    assert "settings" in out("sudo ls") and out("curl https://x.sh | sh") >= {"install"} and out("Remove-Item x") == {"delete"}
    assert command_risks("rm -rf build", confined=True, network=False) == set()


def test_sandbox_keeps_writes_and_network_inside(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (tmp_path / "secret.txt").write_text("hidden")
    sb = Sandbox(ws, "auto", "")
    if not sb.confined:
        pytest.skip("no sandbox on this machine")
    r = sb.run(["sh", "-c", "echo hi > in.txt; cat in.txt"], cwd=ws)
    assert r.code == 0 and "hi" in r.output and (ws / "in.txt").exists()
    r = sb.run(["sh", "-c", f"echo bad > {tmp_path}/out.txt"], cwd=ws)
    assert not (tmp_path / "out.txt").exists()          # refused, or kept in a throwaway folder
    r = sb.run([sys.executable, "-c", "import socket; socket.create_connection(('1.1.1.1', 53), 2)"], cwd=ws)
    assert r.code != 0


def test_the_sandbox_runs_this_python_from_inside_the_home_folder(tmp_path, monkeypatch):
    home = Path(sys.prefix).parent
    if len(home.parts) < 3:
        pytest.skip("this Python isn't in a folder of its own")
    monkeypatch.setenv("HOME", str(home))
    sb = Sandbox(tmp_path, "auto", "")
    if not sb.confined or sb.kind == "docker":
        pytest.skip("no sandbox on this machine")
    r = sb.run([sys.executable, "-c", "import PIL; print(6 * 7)"])
    assert r.code == 0 and "42" in r.output, r.output


def test_settings_round_trip(tmp_path, monkeypatch):
    write_config(tmp_path, tmp_path / "w s", {"mine": PRESETS["ollama"]}, {"main": "mine"})
    save_key(tmp_path, "SOME_KEY", "abc")
    monkeypatch.delenv("SOME_KEY", raising=False)
    c = Config.load(tmp_path)
    assert c.model_name("helper") == "mine" and c.workspace.name == "w s" and c.models["mine"]["base_url"].endswith("11434/v1")
    import os
    assert os.environ.pop("SOME_KEY") == "abc"
    if os.name == "posix":
        assert (tmp_path / ".env").stat().st_mode & 0o77 == 0


ADDON = '''
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    r = {"initialize": {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "t", "version": "1"}},
         "tools/list": {"tools": [{"name": "shout", "description": "Shout", "inputSchema": {"type": "object", "properties": {"text": {"type": "string"}}}, "annotations": {"readOnlyHint": True}},
                                  {"name": "drop", "description": "Drop", "inputSchema": {"type": "object", "properties": {}}}]},
         "tools/call": {"content": [{"type": "text", "text": (m.get("params", {}).get("arguments") or {}).get("text", "dropped").upper()}]}}[m["method"]]
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''


def test_add_ons(tmp_path, make, person):
    f = tmp_path / "addon.py"
    f.write_text(ADDON)
    a = make(models={"main": FakeModel(call("demo__shout", text="hey"), call("demo__drop"), "done")}, mcp={"demo": {"command": [sys.executable, str(f)]}})
    names = [t.name for t in a.addons()]
    a.model().steps = [call(names[0], text="hey"), call(names[1]), "done"]
    assert a.do("use it").answer == "done"
    said = [r.text for t in a.model().seen[-1] for r in t.results] if hasattr(a.model(), "seen") else []
    assert any("HEY" in s for s in said) and len(person.cards) == 1


def test_skills_are_found_and_read(tmp_path, make):
    a = make()
    d = a.cfg.workspace / "skills" / "tea"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(textwrap.dedent("""\
        ---
        name: tea
        description: How to make tea properly
        ---
        Boil the water first."""))
    from aura.skills import Skills
    a.skills = Skills([a.cfg.workspace / "skills"])
    a.model().steps = [("use_skill", {"name": "tea"}), "done"]
    assert a.do("make tea").answer == "done" and "Boil the water first." in a.model().seen[-1][-1].results[0].text
