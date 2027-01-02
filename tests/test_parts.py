"""The gate's rules, the sandbox, skills, add-ons and settings."""

import sys
import textwrap
from pathlib import Path

import pytest
from helpers import FakeModel, call

from aura.config import PRESETS, Config, save_key, write_config
from aura.gate import Decision, Gate, Theirs, button_risks, code_risks, command_risks, key_risks, signs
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


LAST = {"page": "Travel desk. New expense report: Review. Step 4 of 4"}
MIDDLE = {"page": "Travel desk. New expense report: Expenses. Step 2 of 4"}
HAND_INS = [
    ("Submit", "", {}, {"hand_in"}), ("Submit", "Reimbursable amount 120.00", {}, {"hand_in"}), ("Save and submit", "", {}, {"hand_in"}), ("Submit", "", {"role": "link"}, {"hand_in"}), ("Submit", "", {"role": "text"}, {"hand_in"}),
    ("Hand in", "", {}, {"hand_in"}), ("Turn in", "", {}, {"hand_in"}), ("Apply now", "", {}, {"hand_in"}), ("Request time off", "", {}, {"hand_in"}), ("Approve", "", {}, {"hand_in"}), ("File my return", "", {}, {"hand_in"}),
    ("Nộp đơn", "", {}, {"hand_in"}), ("提出", "", {}, {"hand_in"}), ("Einreichen", "", {}, {"hand_in"}),
    *((w, "", LAST, {"hand_in"}) for w in ("Finish", "Confirm", "File", "Complete", "Done")), ("Confirm", "Your report will be routed for approval.", {}, {"hand_in"}),
    ("OK", "Are you sure you want to submit this report?", {"modal": True}, {"hand_in"}), ("Yes", "Ready to submit?", {"modal": True}, {"hand_in"}),
    # on the way there nothing asks
    *((w, "", at, set()) for w in ("Next", "Save", "Back", "Continue", "Save for later", "Add another line", "Duplicate", "Preview") for at in (MIDDLE, LAST)), *((w, "", MIDDLE, set()) for w in ("Finish", "Confirm", "Done", "Apply")),
    ("Apply", "Filters", {}, set()), ("Finish", "Completing the setup wizard", {}, set()), ("File", "", {"role": "menu_item"}, set()), ("File", "Step 3 of 3", {"role": "menu_item"}, set()), ("OK", "Saved.", {"modal": True}, set()),
    ("Submit a request", "", {"role": "link"}, set()), ("How to submit your tax return in time", "", {"role": "link"}, set()), ("Submitted reports", "", {}, set()), ("Submit", "", {"role": "combobox"}, set()),
    # these are the person's own
    ("I certify that these expenses are correct", "", {"role": "checkbox"}, {"statement"}), ("I certify", "", {}, {"statement"}), ("Sign", "", {}, {"statement"}), ("Sign and send", "", {}, {"statement"}), ("Submit", "By submitting, I certify that this is true.", {}, {"statement"}),
    ("Certify", "", {}, {"statement"}), ("Sign in", "", {}, {"sign_in"}), ("Sign out", "", {}, set()), ("I want the newsletter", "", {"role": "checkbox"}, set()),
]


@pytest.mark.parametrize("name, around, kw, want", HAND_INS)
def test_handing_in_a_form_always_asks_and_a_statement_is_the_persons(name, around, kw, want):
    assert button_risks(name, around, **kw) == want


def test_no_yes_makes_a_statement_auras_and_none_covers_the_next_hand_in():
    class Yes:
        asked = 0

        def approve(self, a):
            self.asked += 1
            assert not a.can_remember
            return Decision(True, remember=True)
    g = Gate(Yes(), {"hand_in": "allow", "statement": "allow", "code_acts": "allow"})
    for _ in range(2):
        g.check("r", "browser_click", 'Click "Submit"', {"hand_in"})
    assert g.person.asked == 2
    with pytest.raises(Theirs, match="hand_over"):
        g.check("r", "browser_click", 'Click "I certify"', {"statement"})
    assert g.person.asked == 2 and signs("Type your full name to sign") and signs("Signature") and not signs("Design") and not signs("Sign in name")


def test_code_in_a_page_that_acts_asks_every_time():
    assert code_risks("document.title") == code_risks("return [...document.querySelectorAll('td')].map(x => x.innerText)") == {"page_code"}
    for c in ("document.forms[0].submit()", "f.requestSubmit()", "document.querySelector('#go').click()", "b['cl' + 'ick']()", "el['go']()", "fetch('/x', {method: 'POST'})", "location.href = '/send'", "el.dispatchEvent(new Event('x'))"):
        assert "code_acts" in code_risks(c), c


def test_keys():
    assert key_risks("Enter", "Submit") == {"hand_in"} and key_risks("Enter", "Next", page="Step 2 of 4") == set() and key_risks("Enter", "", "The approver gets it after you submit") == {"hand_in"} and key_risks("Cmd+Enter", app="page") == {"send"}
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


@pytest.fixture
def at_home(tmp_path, monkeypatch):
    """A made-up home folder that holds everything, as on a real computer: what isn't opened there is hidden."""
    h = (tmp_path / "me").resolve()
    for d in ("Aura", "Downloads", "Private", ".ssh", ".aura"):
        (h / d).mkdir(parents=True)
    (h / "Private" / "diary.txt").write_text("dear diary")
    (h / ".ssh" / "id").write_text("the key")
    (h / "Downloads" / "a.txt").write_text("hello")
    monkeypatch.setenv("HOME", str(h))
    if not (sb := Sandbox(h / "Aura", "auto", "")).confined or sb.kind == "docker":
        pytest.skip("no sandbox on this machine")
    return h


def test_commands_work_in_the_folder_a_job_was_given(at_home, make):
    """The first job in a folder of the person's own: every Python step ended with code 2, because only the workspace was opened."""
    from helpers import call, last_results
    seen = []

    def look(turns):
        seen.extend(last_results(turns))
        return "end"
    down = at_home / "Downloads"
    a = make([call("run_python", code="import os\nprint(os.listdir('.'))\nopen('py.txt', 'w').write('x')"), call("run_command", command="cat a.txt; echo y > sh.txt"),
              call("run_command", command=f"ls {at_home}/Private | head"), call("run_command", command=f"cat {at_home}/Private/diary.txt"), call("run_command", command=f"echo z > {at_home}/Private/new.txt"),
              ("new_sandbox", {"name": "try", "copy": "a.txt"}), call("run_python", code="open('b.txt', 'w').write(open('a.txt').read() + '!'); print(open('b.txt').read())", sandbox="try"),
              call("run_command", command=f"echo z > {down}/a.txt; cat {down}/a.txt", sandbox="try")], look, sandbox="auto")
    a.cfg.workspace = a.sandbox.workspace = at_home / "Aura"
    a.do("go", folder=down)
    py, sh, ls, cat, new, _, inbox, out = seen
    assert py.ok and "a.txt" in py.text and (down / "py.txt").exists() and sh.ok and "hello" in sh.text and (down / "sh.txt").exists(), (py, sh)
    assert "dear diary" not in cat.text and "diary.txt" not in ls.text and not (at_home / "Private" / "new.txt").exists()
    assert "refused" in ls.text or "No such file" in ls.text, ls              # hidden in one way or the other
    assert inbox.ok and "hello!" in inbox.text and (down / "a.txt").read_text() == "hello" and "hello" in out.text        # a sandbox may look at the real files, not change them


def test_a_helper_may_work_in_its_jobs_folder(at_home, make):
    from aura.loop import Run
    a = make("x")
    top = a.new_run("job", folder=at_home / "Downloads")
    kid = Run(a, "piece", parent=top, folder=a.cfg.workspace / "helpers" / "k")
    assert at_home / "Downloads" in kid.may_write() and at_home / "Private" not in kid.may_read()
    from aura.prompts import system_prompt
    assert str(at_home / "Downloads") in system_prompt(kid)


def test_keys_stay_hidden_when_the_whole_home_folder_is_given(at_home):
    sb = Sandbox(at_home / "Aura", "auto", "")
    r = sb.run("cat Private/diary.txt; cat .ssh/id; echo x > .aura/config.toml", cwd=at_home, write=[at_home])
    assert "dear diary" in r.output and "the key" not in r.output and not (at_home / ".aura" / "config.toml").exists()


def test_a_script_that_cannot_be_read_is_auras_fault(tmp_path, make):
    from helpers import call, last_results
    from aura.sandbox import Ran
    seen = []
    a = make(call("run_python", code="print(1)"), lambda t: seen.extend(last_results(t)) or "end", sandbox="none")
    a.sandbox.run = lambda argv, *x, **k: Ran(2, f"python: can't open file '{argv[-1]}': [Errno 1] Operation not permitted", 0.1)
    a.do("go")
    assert not seen[0].ok and "Aura's own fault" in seen[0].text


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
    assert "use_skill" not in a.tools_for(a.new_run("x")) and "save_skill" in a.tools_for(a.new_run("x"))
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


def test_a_report_comes_down_to_one_plain_sentence():
    from aura.tools.base import gist
    assert gist("# Found\n| A | B |\n|---|---:|\n| x | 2 |\n\nI read **nine** images. The files were not changed.") == "I read nine images."
    assert gist("**Summary**\n- 3 [letters](https://a.example/b) are new\n- x") == "3 letters are new x" and gist("| A | B |\n|---|---|\n| x | 1 |") == "A | B x | 1" and gist("") == ""
    assert len(gist("word " * 90)) <= 140 and gist("word " * 90).endswith("…")
