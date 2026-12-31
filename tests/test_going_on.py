"""A slow or silent model server: what is shown, how soon it is noticed, and stopping and going on later."""

import http.server
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import zipfile

import pytest
from helpers import FakeModel

from aura.lab import bench
from aura.lab.run import STOPPED, Lab
from aura.lab.standin import StandIn
from aura.lab.watch import Watch, span
from aura.models import ModelError, Turn
from aura.models import openai as api


class Server:
    """A model server that can go silent: it takes the question and says nothing."""

    def __init__(self):
        self.asked, self.silent_from, self.open = 0, 10 ** 9, threading.Event()
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            def answer(self, d):
                b = json.dumps(d).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                self.answer({"/api/tags": {"models": [{"name": "m:1", "size": 1}]}, "/api/ps": {"models": [{"name": "m:1", "context_length": 64000}]}}.get(self.path, {}))

            def do_POST(self):
                d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    return self.answer({"capabilities": ["completion", "tools"], "model_info": {"q.context_length": 262144}, "details": {"quantization_level": "Q4"}})
                names = [t["function"]["name"] for t in d.get("tools") or []]
                m = {"content": "Done."}
                if "report_color" in names:
                    m = {"content": "", "tool_calls": [{"id": "1", "function": {"name": "report_color", "arguments": '{"color": "green"}'}}]}
                else:
                    me.asked += 1
                    if me.asked >= me.silent_from:
                        me.open.wait(60)
                        return None
                self.answer({"model": "m:1", "choices": [{"message": m, "finish_reason": "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 200}})

            def log_message(self, *a):
                pass

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def server():
    s = Server()
    yield s
    s.open.set()
    s.http.shutdown()
    s.http.server_close()


def ask(m):
    return m.complete("", [Turn("user", "hello")], [])


# ---- an answer that never comes ----------------------------------------------------------------------


def test_a_lost_answer_is_asked_for_again_and_then_given_up(server, monkeypatch):
    m = api.ChatModel("m:1", base_url=server.url + "/v1", timeout=1.5)
    monkeypatch.setattr(m, "patience", lambda size: 0.5)
    server.silent_from = 2
    assert ask(m).text == "Done."
    t0 = time.monotonic()
    with pytest.raises(ModelError, match="twice and never answered") as e:
        ask(m)
    assert e.value.kind == "server" and server.asked == 3 and 1.9 < time.monotonic() - t0 < 6


def test_how_long_to_wait_comes_from_the_speed_it_has_shown(server):
    m = api.ChatModel("m:1", base_url=server.url + "/v1", max_output=8000)
    assert m.patience(1000) == 0                    # nothing is known yet, so it waits as long as the settings allow
    for _ in range(5):
        ask(m)
    fast = m.patience(1000)
    key = (m.http.base, "m:1")
    assert 60 < fast < 300 and m.patience(100_000) > fast + 900
    api._pace[key][:] = 5, 1000, 60                    # 17 tokens a second, as a big model on a desktop computer does
    assert 700 < m.patience(1000) < 900                # it may still write its longest answer


def test_a_stop_does_not_wait_for_the_model(make):
    gate = threading.Event()
    a = make(lambda turns: gate.wait(30) and "late")
    run = a.new_run("Think long")
    got = []
    t = threading.Thread(target=lambda: got.append(run.execute()))
    t.start()
    while not run.waiting:
        time.sleep(0.01)
    t0 = time.monotonic()
    run.stop()
    t.join(5)
    gate.set()
    assert got and got[0].status == "stopped" and time.monotonic() - t0 < 2 and not run.model_error
    assert a.resume(run.id, "Go on").execute().status == "done"


# ---- what is shown -----------------------------------------------------------------------------------


def test_a_line_says_what_is_going_on(make):
    gate, out = threading.Event(), io.StringIO()
    a = make()
    lab = Lab(a, lambda j, s, k: FakeModel(lambda t: "Done." if gate.wait(30) else "Nobody said go."), model_name="slow", limit=0)
    lab.explain, w = False, Watch(out, quiet=0.3)
    w.every, lab.say = 0.1, w.say
    settings = next(j for j in lab.jobs if j.name == "settings/practice")

    def go():
        while "waiting 2 s" not in out.getvalue() and not lab.stopping:
            time.sleep(0.05)
        gate.set()
    threading.Thread(target=go, daemon=True).start()
    with w.over(lab):
        bench.model(lab, [settings], 1)
    assert re.search(r"\.\.\. 1 of 1, settings/practice: \d+ s, step 1, waiting 2 s for the model", out.getvalue()), out.getvalue()
    assert not lab.now and lab.longest > 2
    assert [span(x) for x in (5, 65, 3700)] == ["5 s", "1 min 05 s", "1 h 01 min"]


def test_in_a_terminal_it_is_one_line_that_goes_away():
    class Term(io.StringIO):
        def isatty(self):
            return True

    class Run:
        waiting, longest, steps = time.monotonic() - 100, 44.0, 6

    class Now:
        longest, until, left, now = 0.0, 0.0, 600.0, {1: ("pair 16, rota with it", Run, time.monotonic() - 190)}
    out = Term()
    w = Watch(out)
    assert w.line(Now) == "pair 16, rota with it: 3 min 10 s, step 7, waiting 1 min 40 s for the model (its longest answer so far took 44 s). About 10 min to go"
    w._show(Now)
    w.say("  pair 16")
    assert out.getvalue().startswith("  ... pair 16, rota with it") and out.getvalue().endswith("\r\x1b[K  pair 16\n")


# ---- stopping and going on ---------------------------------------------------------------------------


def lab_that_stops(a, after, jobs=None):
    """A lab with a stand-in, stopped by hand once that many runs were started."""
    n = [0]

    def make_model(j, s, k):
        n[0] += 1
        if n[0] == after:
            threading.Thread(target=lab.stop).start()
            time.sleep(0.3)
        return StandIn(f"{j.name}/{s}", luck=0)
    lab = Lab(a, make_model, model_name="stand-in", standin=True, limit=0)
    lab.runs = n
    return lab


def test_a_stopped_bench_goes_on_where_it_was(make):
    a = make()
    first = lab_that_stops(a, 4)
    jobs = [j for j in first.jobs if j.name in ("ledger/trial", "settings/trial", "sort-files/trial")]
    notes = bench.Notes(first, a.model("main"))
    tools = bench.tools(first, jobs, 3, notes.trial("tools"))
    half = bench.model(first, jobs, 3, notes.trial("bench"))
    assert len(half) == 3 and first.stopping and first.cut

    again = lab_that_stops(a, 0)
    notes = bench.Notes(again, a.model("main"))
    assert notes.on
    again.once = lambda *x, _real=again.once, **k: pytest.fail("the tools were tried again") if k.get("tools_only") else _real(*x, **k)
    assert {j: len(r) for j, r in bench.tools(again, jobs, 3, notes.trial("tools")).items()} == {j: len(r) for j, r in tools.items()}
    all_ = bench.model(again, jobs, 3, notes.trial("bench"))
    assert len(all_) == 9 and again.runs[0] == 6 and not again.cut and len({(r.job, r.seed) for r in all_}) == 9
    rep = bench.report(again, a.model("main"), tools, all_, 9)
    assert rep["of"] == 9 and all(r["steps"] and r["model_calls"] for r in rep["runs"])
    notes.finished()
    assert not bench.Notes(again, a.model("main")).on


def test_another_version_or_a_fresh_start_begins_again(make, monkeypatch):
    a = make()
    lab = Lab(a, lambda j, s, k: StandIn(0), model_name="stand-in", standin=True, limit=0)
    first = bench.Notes(lab, a.model("main")).trial("bench")
    assert bench.Notes(lab, a.model("main")).trial("bench") == first
    fresh = bench.Notes(lab, a.model("main"), fresh=True)
    time.sleep(0.01)
    assert not fresh.on and fresh.trial("bench") != first
    monkeypatch.setattr(bench, "code", lambda: {"code": "other"})
    new = bench.Notes(lab, a.model("main"))
    assert not new.on and "another version" in new.old


def test_a_stopped_trial_of_a_change_ends_as_if_it_never_stopped(make):
    a = make()
    whole = lab_that_stops(a, 0).test("change:look-around", max_pairs=20, seed=1)
    lab = lab_that_stops(a, 6)
    status, why, t = lab.test("change:look-around", max_pairs=20, seed=1, trial="mine")
    assert status == "stopped" and t.n == 2 and STOPPED in why
    assert not a.store.one("SELECT * FROM verdicts WHERE item='look-around' AND data LIKE '%\"wins\": 2%'")
    lab = lab_that_stops(a, 0)
    said = []
    lab.say = said.append
    status, why, t = lab.test("change:look-around", max_pairs=20, seed=1, trial="mine")
    assert (status, t.pairs) == (whole[0], whole[2].pairs) and lab.runs[0] == 2 * (t.n - 2)
    assert "2 pairs were done before" in said[0] and said[1].startswith("  pair 3,")


@pytest.mark.skipif(os.name != "posix", reason="Ctrl+C is sent as a signal")
def test_one_ctrl_c_ends_it_with_a_report_and_the_same_command_goes_on(server, tmp_path):
    env = {**os.environ, "AURA_HOME": str(tmp_path / "h"), "PYTHONUNBUFFERED": "1"}
    env.pop("AURA_MODEL", None)
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "config.toml").write_text("[browser]\nenabled = false\n")
    rep = tmp_path / "r.json"
    cmd = [sys.executable, "-m", "aura", "lab", "bench", "--at", server.url, "--family", "settings", "--family", "ledger", "--repeats", "3", "--prove", "look-around", "keep-room", "--yes", "--report", str(rep)]
    server.silent_from = 4
    p = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    end = time.monotonic() + 90
    while server.asked < 4 and time.monotonic() < end and p.poll() is None:
        time.sleep(0.1)
    t0 = time.monotonic()
    p.send_signal(signal.SIGINT)
    out = p.communicate(timeout=30)[0]
    assert p.returncode == 130 and time.monotonic() - t0 < 15, out
    assert "Stopping. What is done is kept." in out and "Give the same command again" in out and "Traceback" not in out, out
    done = json.loads(rep.read_text())["of"]
    assert 0 < done < 6 and any(n.startswith("runs/") for n in zipfile.ZipFile(rep.with_suffix(".zip")).namelist())

    server.silent_from = 10 ** 9
    server.open.set()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=90)
    assert p.returncode == 0 and "Going on with the test that stopped" in p.stdout and f"({done} of 6 were done before" in p.stdout, p.stdout + p.stderr
    assert json.loads(rep.read_text())["of"] == 6 and "Going on" not in subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=90).stdout
