"""Scripts of steps: quick, because the model isn't asked in between, and no way round anything a single step has to pass."""

import http.server
import json
import threading
import time
from urllib.parse import parse_qs

import pytest

from aura.gate import Decision
from aura.steps_child import check
from helpers import call
from test_browser import chrome_path

WEB = pytest.mark.skipif(not chrome_path(), reason="no browser")


@pytest.fixture
def on(make):
    """An Aura that uses scripts of steps, which stay off until a model's own trial shows that they help."""
    def build(*steps, **kw):
        a = make(*steps, **kw)
        a.cfg.on = ["write-steps"]
        return a
    return build


def rows(run, kind="tool"):
    return [r for r in run.trace.rows() if r["kind"] == kind]


def test_each_step_is_one_of_auras_own(on):
    a = on(call("run_steps", code='import re\nfor n in range(3):\n    write_file(f"{n}.txt", str(n * 2))\nprint(sum(int(read_file(f"{n}.txt")) for n in range(3)), re.sub("a", "b", "cat"))'), "Done.")
    run = a.new_run("Make three files")
    assert run.execute().status == "done"
    got = rows(run)
    assert [r["tool"] for r in got] == ["write_file"] * 3 + ["read_file"] * 3 + ["run_steps"] and all(r["ok"] for r in got)
    assert "3 steps" in got[-1]["result"] and "6 cbt" in got[-1]["result"] and (run.folder / "2.txt").read_text() == "4"



def test_off_until_it_is_proven(make):
    a = make("x")
    assert "run_steps" not in a.new_run("y").tools


def test_a_no_ends_the_script_and_cant_be_caught(on, person):
    person.answer = Decision(False, by="you")
    a = on(call("run_steps", code='try:\n    delete_file("old.txt")\nexcept Exception:\n    pass\nwrite_file("after.txt", "x")'), "I couldn't.")
    run = a.new_run("Tidy up")
    (run.folder / "old.txt").write_text("x")
    run.execute()
    assert len(person.cards) == 1 and person.cards[0].tool == "delete_file"
    assert (run.folder / "old.txt").exists() and not (run.folder / "after.txt").exists()
    assert "did not approve" in rows(run)[-1]["result"] and "line 2" in rows(run)[-1]["result"]


@pytest.mark.parametrize("code,why", [
    ("import os", "no os here"), ("from subprocess import run", "no subprocess"), ("open('x')", "NameError"), ("__import__('os')", "can't be used"), ("eval('1')", "NameError"),
    ("().__class__.__base__.__subclasses__()", "can't be used"), ("(x for x in []).gi_frame", "can't be used"), ("import re\nre.sys", "AttributeError"), ("import json\nprint(json.decoder)", "AttributeError"),
    ("find.f_globals", "can't be used"), ("run_command('ls')", "NameError"), ("ask_person('x')", "NameError"), ("getattr(1, 'real')", "NameError"), ("for x in", "line 1")])
def test_a_script_reaches_nothing_but_the_steps(on, code, why):
    a = on(call("run_steps", code=code), "No.")
    run = a.new_run("x")
    run.execute()
    r = rows(run)[-1]
    assert not r["ok"] and why in r["result"], r["result"]


def test_code_is_checked_before_any_step(on):
    a = on(call("run_steps", code="write_file('a.txt', 'x')\nimport os"), "No.")
    run = a.new_run("x")
    run.execute()
    assert not (run.folder / "a.txt").exists() and "was not started" in rows(run)[-1]["result"]
    check("def f(a):\n    return [x for x in a if x]\nclass A: pass")


def test_a_failed_step_stops_it_and_says_what_was_done(on):
    a = on(call("run_steps", code="for n in ['a', 'b']:\n    write_file(n + '.txt', n)\n    move_file('no.txt', n)"),
           call("run_steps", code="try:\n    move_file('no.txt', 'x')\nexcept StepFailed as e:\n    print('went on:', e)"), "Done.")
    run = a.new_run("x")
    run.execute()
    one, two = [r for r in rows(run) if r["tool"] == "run_steps"]
    assert not one["ok"] and "line 3" in one["result"] and "2 steps before" in one["result"] and "- write_file" in one["result"] and not (run.folder / "b.txt").exists()
    assert two["ok"] and "went on: there is no file" in two["result"]


def test_stop_and_the_persons_words_come_between_two_steps(on):
    def later(run, what):
        def go():
            while not (run.folder / "5.txt").exists():
                time.sleep(0.005)
            what()
        threading.Thread(target=go, daemon=True).start()
    a = on(call("run_steps", code="for n in range(100):\n    write_file(f'{n}.txt', 'x' * 20000)"), "Done.")
    run = a.new_run("x")
    later(run, lambda: run.say("Only ten, please"))
    run.execute()
    n = len(list(run.folder.glob("*.txt")))
    assert 6 <= n < 100 and "said something" in rows(run)[-1]["result"] and rows(run, "said")[0]["text"] == "Only ten, please"
    b = on(call("run_steps", code="for n in range(100):\n    write_file(f'{n}.txt', 'x' * 20000)"), "Done.")
    run = b.new_run("x")
    later(run, run.stop)
    assert run.execute().status == "stopped" and len(list(run.folder.glob("*.txt"))) < 100


def test_limits(on, monkeypatch):
    from aura.tools import steps
    monkeypatch.setattr(steps, "THINKING", 1.5)
    monkeypatch.setattr(steps, "MOST_STEPS", 5)
    a = on(call("run_steps", code="while True:\n    pass"), call("run_steps", code="for n in range(9):\n    write_file('a.txt', str(n))"), "Done.")
    run = a.new_run("x")
    run.execute()
    one, two = [r for r in rows(run) if r["tool"] == "run_steps"]
    assert "never ends" in one["result"] and "5 steps at most" in two["result"] and (run.folder / "a.txt").read_text() == "4"


@WEB
def test_a_form_for_each_row_and_the_gate_at_every_button(on, person):
    guests, paid = [], []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/pay"):
                paid.append(self.path)
            body = "<h1>Guests</h1><form method=post><label>Name <input name=n></label><label>City <input name=c></label><button>Add</button></form>" \
                   f"<p>{len(guests)} on the list</p><ul>{''.join(f'<li>{n}, {c} <button>Change</button></li>' for n, c in guests)}</ul><a href=/pay>Pay now</a><a href=/order><button type=button>Place order</button></a>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body.encode())

        def do_POST(self):
            if "order" in self.path:
                paid.append(self.path)
            q = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
            guests.append((q["n"][0], q["c"][0]))
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    want = [("Ann", "Oslo"), ("Bob", "Rome"), ("Cy", "Bonn"), ("Di", "Lyon")]
    person.answer = Decision(False, by="you")
    a = on(call("browser_open", url=f"http://127.0.0.1:{srv.server_port}/"),
           call("run_steps", code=f"for name, city in {want!r}:\n    browser_type(find('Name'), name)\n    browser_type(find('City'), city)\n    browser_click(find('Add'))\nassert '4 on the list' in page()\n"
                                  "assert find('Change', after='Cy') != find('Change') and len(find_all('Change')) == 4"),
           call("run_steps", code="browser_click(find('Place order'))\nwrite_file('x.txt', 'x')"), "Done.", browser={"path": chrome_path(), "headless": True, "allow_local": True})
    run = a.new_run("Put them on the list")
    assert run.execute().status == "done"
    first, second = [r for r in rows(run) if r["tool"] == "run_steps"]
    assert first["ok"], first["result"]
    assert guests == want and "12 steps" in first["result"]
    assert not second["ok"] and "did not approve" in second["result"] and not paid and len(person.cards) == 1 and not (run.folder / "x.txt").exists()
    assert len([r for r in rows(run, "think")]) == 4      # the model was asked four times for more than 20 steps
    srv.shutdown()


def test_what_a_script_did_can_be_replayed_and_counted(on):
    from aura.learn.scripts import steps_of
    from aura.measure import facts
    a = on(call("run_steps", code="for n in 'ab':\n    write_file(n + '.txt', n)"), "Done.")
    run = a.new_run("x")
    run.execute()
    assert [s["args"]["path"] for s in steps_of(run.trace.rows())] == ["a.txt", "b.txt"]
    assert facts(run)["tool_calls"] == 3 and json.dumps(facts(run))
