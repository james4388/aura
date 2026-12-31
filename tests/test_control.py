"""One job has the mouse, the keyboard and the apps. Helpers and background jobs never do."""

import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest
from helpers import FakeModel, call

from aura.agent import Aura
from aura.config import Config
from aura.control import Control
from aura.loop import Run
from aura.tools.base import ToolError


class Hands:
    """A made-up desktop that notes who looked at the windows, and when."""

    def __init__(self, slow=0.0):
        self.used, self.slow = [], slow
        self.sys = SimpleNamespace(problem=lambda: "")

    def windows(self):
        self.used.append(threading.current_thread().name)
        time.sleep(self.slow)
        return []

    def release(self, run_id):
        pass


def drive(turns):
    return call("desktop_windows")


def test_a_helper_gets_no_hands_and_is_told_so(make):
    a = make("ok", desktop=Hands())
    top = a.new_run("job")
    kid = Run(a, "piece", parent=top, name="k")
    grandkid = Run(a, "smaller piece", parent=kid, name="g")
    assert "desktop_click" in top.tools
    for r in (kid, grandkid):
        assert not [t for t in r.tools if t.startswith("desktop_")]
        assert {"browser_open"} & set(r.tools) or not a.cfg.browser.get("enabled")
        with pytest.raises(ToolError, match="which step needs an app"):
            a.control.take(r)
        with pytest.raises(ToolError):
            a.control.check(r)
    from aura.prompts import system_prompt
    assert "You work in the background" in system_prompt(kid) and "You work in the background" not in system_prompt(top)


def test_a_helper_that_calls_a_desktop_tool_anyway_does_nothing(make):
    hands = Hands()

    def model(turns):
        if turns[0].text.startswith("piece"):
            return call("desktop_windows") if len(turns) == 1 else "it said: " + turns[-1].results[0].text[:60]
        if len(turns) == 1:
            return call("start_agents", jobs=[{"name": "h", "task": "piece"}])
        return call("wait_agents") if len(turns) == 3 else turns[-1].results[0].text
    a = make(models={"main": FakeModel(*[model] * 9)}, desktop=hands)
    assert "there is no tool called 'desktop_windows'" in a.do("job").answer and not hands.used


def test_the_second_job_waits_until_the_first_is_done(make):
    hands, go = Hands(), threading.Event()

    def first(turns):
        if len(turns) == 1:
            return call("desktop_windows")
        go.wait(20)
        return "first done"

    def second(turns):
        return call("desktop_windows") if len(turns) < 4 else "second: " + turns[-1].results[0].text[:40]
    a = make(models={"main": FakeModel(*[lambda t: first(t) if t[0].text.startswith("first") else second(t)] * 12)}, desktop=hands)
    r1, r2 = a.new_run("first job"), a.new_run("second job")
    t1 = threading.Thread(target=r1.execute, daemon=True)
    t1.start()
    while a.control.holder is not r1:
        time.sleep(0.01)
    t2 = threading.Thread(target=r2.execute, daemon=True)
    t2.start()
    end = time.monotonic() + 20
    while not [r for r in r2.trace.rows() if r["kind"] == "tool"] and time.monotonic() < end:
        time.sleep(0.05)
    told = [r for r in r2.trace.rows() if r["kind"] == "tool"][0]
    assert not told["ok"] and "first job" in told["result"] and "Do your parts that don't need them first" in told["result"]
    while r2.id not in a.control.state()["waiting"]:
        time.sleep(0.01)
    assert a.control.state()["holder"] == r1.id and len(hands.used) == 1
    go.set()
    t1.join(20)
    t2.join(20)
    assert r2.outcome.status == "done" and "outside" in r2.outcome.answer and len(hands.used) == 2
    assert a.control.state() == {"holder": "", "elsewhere": "", "waiting": []}
    assert [r["state"] for r in r2.trace.rows() if r["kind"] == "control"] == ["waits", "waits", "has"]


def test_the_person_can_hand_it_over_and_a_stop_is_heard_while_waiting(make):
    a = make("ok", desktop=Hands())
    r1, r2, bg = a.new_run("one"), a.new_run("two"), a.new_run("quiet", background=True)
    a.control.take(r1)
    a.control.give(r2)
    a.control.take(r2)
    with pytest.raises(ToolError, match="handed to another job"):
        a.control.check(r1)
    a.control._told.add(r1.id)
    threading.Timer(0.4, r1.stop).start()
    with pytest.raises(ToolError, match="stopped"):
        a.control.take(r1)
    with pytest.raises(ValueError):
        a.control.give(bg)
    a.control.release(r1)                                 # it hasn't got it, so nothing changes
    assert a.control.holder is r2


def test_a_background_job_has_no_hands_and_stays_that_way(make):
    a = make("ok", "ok", desktop=Hands())
    run = a.new_run("quiet", background=True)
    assert not [t for t in run.tools if t.startswith("desktop_")]
    run.execute()
    assert a.resume(run.id).background


def test_two_auras_at_once_share_one_mouse(tmp_path):
    code = ("import sys,time\nsys.path.insert(0, sys.argv[2])\nfrom pathlib import Path\nfrom types import SimpleNamespace as N\nfrom aura.control import Control\n"
            "c = Control(Path(sys.argv[1]))\nr = N(goal='the other job', id='x')\nassert c._try(r)\nprint('has', flush=True)\nsys.stdin.readline()\n")
    src = str(__import__("pathlib").Path(__file__).resolve().parents[1] / "src")
    p = subprocess.Popen([sys.executable, "-c", code, str(tmp_path), src], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert p.stdout.readline().strip() == "has"
        a = Aura(Config(home=tmp_path, workspace=tmp_path / "w", browser={"enabled": False}), models={"main": FakeModel("ok")}, desktop=Hands())
        run = a.new_run("mine")
        with pytest.raises(ToolError, match="the other job"):
            a.control.take(run)
        with pytest.raises(ValueError):
            a.control.give(run)
        p.stdin.write("\n")
        p.stdin.flush()
        p.wait(20)
        a.control.take(run)                               # let go when the other one ended
        assert a.control.holder is run
        a.close()
    finally:
        p.kill()


def test_control_is_freed_when_a_job_breaks(make):
    hands = Hands()
    a = make(models={"main": FakeModel(drive, lambda t: 1 / 0)}, desktop=hands)
    assert a.do("x").status == "failed" and a.control.holder is None and isinstance(a.control, Control)
