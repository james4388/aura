"""A model that thinks before it answers: it keeps its thoughts during a job, and can be told to do without."""

import http.server
import json
import os
import subprocess
import sys
import threading
import time

import pytest

from aura.config import Config, build_model
from aura.lab.run import Lab
from aura.models import Call, Result, Turn, local, thinking
from aura.models.meter import Meter, Metered


class Thinker:
    """A made-up Ollama with a model that thinks. It does the first practice step it can, and is slower when it thinks."""

    def __init__(self, caps=("completion", "tools", "thinking")):
        self.seen, self.models, me = [], ["t:1"], self

        class H(http.server.BaseHTTPRequestHandler):
            def answer(self, d):
                b = json.dumps(d).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def do_GET(self):
                loaded = [{"name": n, "context_length": 64000, "runner": "llamacpp"} if n == "t:1" else {"name": n, "context_length": 0, "runner": "mlx"} for n in me.models]
                self.answer({"/api/tags": {"models": [{"name": n, "size": 1} for n in me.models]}, "/api/ps": {"models": loaded}}.get(self.path, {}))

            def do_POST(self):
                d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/api/show":
                    return self.answer({"capabilities": list(caps), "model_info": {"q.context_length": 262144}, "details": {"quantization_level": "nvfp4" if "nvfp4" in d["model"] else "Q4"}})
                me.seen.append(d)
                names = [t["function"]["name"] for t in d.get("tools") or []]
                think = d.get("reasoning_effort") != "none"
                m = {"role": "assistant", "content": "Done."}
                if "report_color" in names:
                    m = call("report_color", {"color": "green"})
                elif not names:
                    m["content"] = '{"done": true, "problems": []}'
                elif d["messages"][-1]["role"] != "tool":
                    m = call("list_files", {"path": "."})
                if think:
                    m["reasoning"] = "Let me think about step %d." % len(d["messages"])
                    time.sleep(0.05)
                self.answer({"model": "t:1", "choices": [{"message": m, "finish_reason": "stop"}], "usage": {"prompt_tokens": 100, "completion_tokens": 900 if think else 30}})

            def log_message(self, *a):
                pass

        def call(name, args):
            return {"role": "assistant", "content": "", "tool_calls": [{"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}
        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.http.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.http.server_port}"
        threading.Thread(target=self.http.serve_forever, daemon=True).start()


@pytest.fixture
def server():
    s = Thinker()
    yield s
    s.http.shutdown()
    s.http.server_close()


def model(url):
    found = local.look(url)
    return build_model("local-t:1", local.settings(found, found["models"][0]))


def test_what_it_thought_goes_back_with_the_step(server):
    m = model(server.url)
    assert m.about["thinks"] and m.effort == "medium"
    first = m.complete("s", [Turn("user", "go")], [])
    turns = [Turn("user", "go"), Turn("model", "", calls=[Call("1", "list_files", {})], raw=first.raw, raw_kind=first.raw_kind), Turn("user", results=[Result("1", "a.txt")])]
    m.complete("s", turns, [])
    assert server.seen[-1]["messages"][2]["reasoning"] == "Let me think about step 2." and server.seen[-1]["reasoning_effort"] == "medium"
    thinking(m, keep=False).complete("s", turns, [])
    assert "reasoning" not in server.seen[-1]["messages"][2] and m.keep_thoughts


def test_it_can_be_told_not_to_think_and_the_first_one_stays_as_it_was(server):
    m = Metered(model(server.url), Meter(0))
    quick = thinking(m, False)
    assert quick.complete("s", [Turn("user", "go")], []).usage.output == 30 and server.seen[-1]["reasoning_effort"] == "none"
    assert m.complete("s", [Turn("user", "go")], []).usage.output == 900 and quick.meter is m.meter
    plain = object()
    assert thinking(plain, False) is plain


def test_a_model_that_does_not_think_is_left_alone():
    s = Thinker(caps=("completion", "tools"))
    try:
        m = model(s.url)
        assert not m.about.get("thinks") and m.effort == "" and thinking(m, False) is m
        m.complete("s", [Turn("user", "go")], [])
        assert "reasoning_effort" not in s.seen[-1]
    finally:
        s.http.shutdown()


def efforts(server, a, **kw):
    server.seen.clear()
    a.new_run("Look around", **kw).execute()
    return [d.get("reasoning_effort") for d in server.seen]


def test_only_what_is_proven_for_this_model_is_used(make, server):
    a = make(models={"main": model(server.url)}, check=True)
    assert set(efforts(server, a)) == {"medium"}
    a.store.run("INSERT INTO verdicts(kind,item,model,status,why,data,at) VALUES('change','think-less','another','kept','','{}',0)")
    assert set(efforts(server, a)) == {"medium"}
    a.store.run("INSERT INTO verdicts(kind,item,model,status,why,data,at) VALUES('change','think-less','local-t:1','kept','','{}',0)")
    assert set(efforts(server, a)) == {"none"}
    a.cfg.off = frozenset({"think-less"})                                  # what the person sets wins
    assert set(efforts(server, a)) == {"medium"}


def test_thinking_less_is_tried_and_counts_when_it_does_as_well(make, server):
    a = make(models={"main": model(server.url)})
    lab = Lab(a, limit=0)
    lab.explain = False
    lab.jobs = [j for j in lab.jobs if j.kind == "files"]
    got = {"with": [], "without": []}
    once = lab.once

    def spy(job, seed, know, **kw):
        n = len(server.seen)
        r = once(job, seed, know, **kw)
        r.ok, r.detail, r.blame = True, "", ""                              # this server can't do the jobs; what is asked here is how it is judged
        got["with" if kw.get("on") else "without"] += [(d.get("reasoning_effort"), bool(d.get("tools"))) for d in server.seen[n:]]
        return r
    lab.once = spy
    lab.sound = lambda jobs: jobs
    status, why, t = lab.test("change:think-less", max_pairs=12, seed=2000)
    assert status == "kept" and t.cheaper == t.n == 9, why
    assert set(got["with"]) == {("none", True)} and set(got["without"]) == {("medium", True)}
    assert lab.fitting("change:think-less")[0] and all(j.kind == "files" for j in lab.fitting("change:think-less")[0])
    assert "none that can be set" in Lab(make(), limit=0).fitting("change:think-less")[1]


def test_a_bench_with_little_time_says_what_it_has_and_goes_on_later(server, tmp_path):
    env = {**os.environ, "AURA_HOME": str(tmp_path / "h"), "PYTHONUNBUFFERED": "1"}
    env.pop("AURA_MODEL", None)
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "config.toml").write_text("[browser]\nenabled = false\n")
    code = ("import sys\nfrom aura import cli\nfrom aura.lab import run\nn = [0]\n"
            "real = run.Lab.pair\n"
            "def pair(self, *a, **k):\n    n[0] += 1\n    if n[0] == 3: self.until = 1.0\n    return real(self, *a, **k)\n"
            "run.Lab.pair = pair\nsys.exit(cli.main(sys.argv[1:]))")
    cmd = [sys.executable, "-c", code, "lab", "bench", "--at", server.url, "--repeats", "0", "--minutes", "30", "--prove", "think-less", "--yes", "--report", str(tmp_path / "r.json")]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=200)
    assert p.returncode == 0 and "stops by itself after 30 minutes" in p.stdout and "The time was up" in p.stdout and "pair 3," in p.stdout and "pair 4," not in p.stdout, p.stdout + p.stderr
    assert "on average" in p.stdout and "Result" not in p.stdout
    d = json.loads((tmp_path / "r.json").read_text())
    assert d["of"] == 0 and d["changes"]["think-less"]["verdict"] == "unclear" and d["model"]["thinks"]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=200)
    assert "3 pairs were done before" in p.stdout and "pair 4," in p.stdout, p.stdout + p.stderr


def test_each_change_gets_its_share_of_the_time(server, tmp_path):
    env = {**os.environ, "AURA_HOME": str(tmp_path / "h"), "PYTHONUNBUFFERED": "1"}
    env.pop("AURA_MODEL", None)
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "config.toml").write_text("[browser]\nenabled = false\n")
    code = ("import sys, time\nfrom aura import cli\nfrom aura.lab import run, stats\n"
            "def test(self, item, **k):\n    print('TIME', item, round((self.until - time.monotonic()) / 60))\n    return 'unclear', 'x', stats.Tally()\n"
            "run.Lab.test = test\nsys.exit(cli.main(sys.argv[1:]))")
    p = subprocess.run([sys.executable, "-c", code, "lab", "bench", "--at", server.url, "--repeats", "0", "--minutes", "60", "--prove", "open-files", "look-back", "--yes", "--report", str(tmp_path / "r.json")],
                       env=env, capture_output=True, text=True, timeout=200)
    assert [x for x in p.stdout.splitlines() if x.startswith("TIME")] == ["TIME change:open-files 30", "TIME change:look-back 60"], p.stdout + p.stderr      # what the first leaves goes to the next


def test_settings_can_switch_one_on(tmp_path):
    (tmp_path / "config.toml").write_text('on = ["quick-look"]\noff = ["stale-refs"]\n')
    c = Config.load(tmp_path)
    assert c.on == {"quick-look"} and c.off == {"stale-refs"}


def test_a_part_of_the_name_will_do_and_the_report_says_what_runs_it(server, tmp_path, monkeypatch):
    from argparse import Namespace

    from aura import cli
    from aura.lab.compare import who
    from aura.measure import describe
    monkeypatch.setenv("AURA_HOME", str(tmp_path / "h"))
    server.models = ["g:26b-nvfp4", "g:31b", "g:31b-mlx"]
    assert cli._pick_local(Namespace(at=server.url, item=["26B"], yes=True)) == "local-g:26b-nvfp4"
    d = Config.load().models["local-g:26b-nvfp4"]
    assert d["runner"] == "mlx" and d["quantization"] == "nvfp4" and "loaded_context" not in d and d["context"] == 64000       # this runner doesn't say how much it was given
    said = describe(build_model("local-g:26b-nvfp4", d))
    assert said["runner"] == "mlx" and "nvfp4, mlx" in who({**said, "model": "g:26b-nvfp4"})[0]
    assert cli._pick_local(Namespace(at=server.url, item=["g:31b"], yes=True)) == "local-g:31b"
    with pytest.raises(Exception, match="3 models there have g: in their name"):
        cli._pick_local(Namespace(at=server.url, item=["g:"], yes=True))


def test_a_run_without_a_model_can_still_be_made(make):
    assert "think-less" in make(models={"main": None}).new_run("check").without


def test_a_bigger_model_on_the_same_server_is_tried_as_the_planner(server, tmp_path):
    env = {**os.environ, "AURA_HOME": str(tmp_path / "h"), "PYTHONUNBUFFERED": "1"}
    env.pop("AURA_MODEL", None)
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "config.toml").write_text("[browser]\nenabled = false\n")
    server.models = ["g:26b", "g:31b"]
    cmd = [sys.executable, "-m", "aura", "lab", "bench", "26b", "--at", server.url, "--repeats", "0", "--prove", "deep-plan", "--planner", "31b", "--yes", "--report", str(tmp_path / "r.json")]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=200)
    assert p.returncode == 0 and "as the planner" in p.stdout and "roster" in p.stdout, p.stdout + p.stderr
    p = subprocess.run([*cmd[:-6], "--planner", "26b", "--yes"], env=env, capture_output=True, text=True, timeout=100)
    assert "has to be another model" in p.stdout + p.stderr
