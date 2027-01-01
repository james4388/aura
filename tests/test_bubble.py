"""The bubble without a real desktop: its words, its page in a real browser, and that Aura's own hands never land in it. The real thing is in test_bubble_real.py."""

import json
import time

import pytest
from helpers import FakeModel, call
from test_browser import chrome_path

from aura.app.now import Now, own_words, sentence
from aura.app.server import App, start
from aura.bubble.shell import Stage, Watched, Web
from aura.config import Config
from aura.desktop.model import Bounds, WindowInfo


def test_every_tool_has_plain_words(make):
    a = make()
    run = a.new_run("x")
    for name in run.tools:
        s = sentence(run, name, {"path": "a/b.txt", "to": "c", "url": "https://www.example.com/x?y=1", "text": "hi", "keys": "Enter", "what": "TextEdit", "name": "n"})
        assert s and "_" not in s and len(s) < 90, (name, s)
    assert sentence(run, "browser_open", {"url": "https://www.example.com/x?token=1"}) == "Opening example.com"
    assert own_words("**Setting the day first.** Then the time.") == "Setting the day first" and own_words("x" * 200) == ""


def test_the_line_follows_the_job():
    n = Now()
    assert n.see(None, "r", {"kind": "think", "text": "Checking the prices first.", "calls": ["fetch_page"]})
    assert n.see(None, "r", {"kind": "now", "tool": "fetch_page", "args": {"url": "https://a.example"}})
    assert n.at["r"]["line"] == "Checking the prices first" and n.at["r"]["busy"] and n.at["r"]["kind"] == "web"
    assert n.see(None, "r", {"kind": "tool", "tool": "fetch_page"}) and not n.at["r"]["busy"]
    assert not n.see(None, "r", {"kind": "model_call"})


class FakeStage(Stage):
    def __init__(self):
        super().__init__(None, "")
        self.log, self.keys_here = [], False
        self.ready.set()

    def js(self, code):
        self.log.append(code)

    def on_main(self, fn, wait=True):
        fn()

    def origin(self):
        return 0, 0, 1

    def let_through(self, on):
        self.log.append(f"through {on}")

    def give_keys_back(self):
        self.keys_here = False

    def has_keys(self):
        return self.keys_here

    def mouse(self):
        return self.at[0], self.at[1], False

    def owner_at(self, x, y):
        return 1

    def bounds_of(self, sys_, window_id):
        return Bounds(100, 100, 400, 300)


def test_every_escape_counts_once_and_by_when_it_was_pressed():
    s = FakeStage()
    s.at, held = (-9, -9), [False]
    s.key_down = lambda: held[0]
    told = lambda: [json.loads(x[x.index("{"):x.rindex("}") + 1]) for x in s.log if '"esc"' in x]           # noqa: E731

    def look(down, wait=0.0):
        held[0] = down
        time.sleep(wait)
        s.tick()
    for down in (True, True, False, True, False):              # only looked at, as on Windows
        look(down)
    assert len(told()) == 2
    s.log.clear()
    s.hears = True
    for first in (True, False):                                # told by the system, just before the look or just after it
        for down in (True, False):
            if first and down:
                s.escape(time.monotonic())
            look(down)
            if not first and down:
                s.escape(time.monotonic())
        look(False, 0.16)
    assert len(told()) == 2
    s.log.clear()
    look(True)                                                 # not told, as long as macOS doesn't let Aura hear it
    look(False, 0.12)
    look(False, 0.16)
    assert len(told()) == 1
    s.log.clear()
    now = time.monotonic()                                     # the bubble was busy and hears late of two quick presses, the second still held
    s.escape(now - 0.6)
    s.escape(now - 0.3)
    look(True)
    look(True, 0.12)
    look(False)
    assert [b["at"] - a["at"] for a, b in [told()]] == [300]
    s.log.clear()
    with s.quiet():                                            # Aura's own Escape never counts, however late it is heard
        pressed = time.monotonic()
    s._own = pressed + 0.01
    time.sleep(0.02)
    s.escape(pressed)
    assert not told()


class FakeHands:
    def __init__(self, stage):
        self.stage, self.did = stage, []

    def windows(self):
        import os
        return [WindowInfo("1", "Notes", "Notes", Bounds(0, 0, 9, 9), pid=5), WindowInfo("2", "Aura · bubble", "python", Bounds(0, 0, 9, 9), pid=os.getpid())]

    def click(self, x, y, button, times):
        self.did.append(("click", self.stage.log[-1]))

    def type(self, text):
        self.did.append(("type", self.stage.keys_here))


def test_auras_hands_never_land_in_the_bubble(monkeypatch):
    monkeypatch.setattr("aura.bubble.shell.SHOW", 0.01)
    s = FakeStage()
    h = Watched(FakeHands(s), s)
    assert [w.title for w in h.windows()] == ["Notes"]
    s.solid = [(50, 50, 48, 48)]
    s.at = (60, 60)
    s.tick()
    assert "through False" in s.log                  # a person's mouse can press it
    h._at("1")
    h.click(60, 60)
    assert h._sys.did[-1] == ("click", "through True") and any('"aim"' in x for x in s.log)
    s.keys_here = s.typing = True
    s.typed = time.monotonic() - 3.8                 # the person stopped writing a moment ago
    h.type("hello")
    assert h._sys.did[-1] == ("type", False)
    s.work(None)
    assert s.log[-1].count('"work"') and '"w"' not in s.log[-1]


@pytest.mark.skipif(not chrome_path(), reason="no Chrome here")
def test_the_outline_goes_with_the_browser_when_it_is_moved():
    from types import SimpleNamespace as N
    stage, web = FakeStage(), {7: Bounds(20, 200, 900, 600), 8: Bounds(500, 0, 300, 200)}
    stage.boxes = lambda pid: web
    page = N(browser=N(pid=1, set={}), run=N(depth=0, background=False), cmd=lambda *a, **k: {"result": {"value": [20, 200, 900, 600, 900, 480, 2, 1]}})
    Web(stage)(page)
    stage.outline()
    assert stage._shown == (20, 200, 900, 600)
    web[7] = Bounds(35, 5, 900, 700)                 # between two steps the person puts it higher up
    stage.outline()
    assert stage._shown == (35, 5, 900, 700)
    del web[7]                                       # and away
    stage.outline()
    assert stage._shown is None


def test_a_job_through_the_bubble(make, tmp_path):
    def slow(x):
        return lambda turns: (time.sleep(0.4), x)[1]
    steps = [slow([call("add_tasks", titles=["Find it", "Throw it away"])]), slow(call("delete_file", path="old.txt")), slow([call("set_task", id=1, status="done"), call("set_task", id=2, status="done", note="in the trash")]),
             slow("The old file is in the trash.")] + [slow(call("find_text", pattern=f"w{n}")) for n in range(40)]
    a = App(Config(home=tmp_path / "h", workspace=tmp_path / "w", browser={"enabled": False}, sandbox="none", check=False, learn=False), models={"main": FakeModel(*steps)}, desktop=None)
    (tmp_path / "w").mkdir(exist_ok=True)
    (tmp_path / "w" / "old.txt").write_text("x")
    srv = start(a)
    b = make(browser={"path": chrome_path(), "headless": True, "allow_local": True})
    p = b.browser.page(b.new_run("drive the bubble"))
    p.goto(f"http://127.0.0.1:{srv.server_port}/bubble#{a.secret}")

    def js(x):
        return p.cmd("Runtime.evaluate", {"expression": x, "returnByValue": True})["result"].get("value")

    def state():
        return json.loads(js("JSON.stringify(aura.state())"))

    def until(what, wait=15):
        end = time.monotonic() + wait
        while not what():
            assert time.monotonic() < end, (state(), js("document.getElementById('card').innerText"))
            time.sleep(0.05)
    try:
        js("aura.tell({kind:'screen',top:28,right:0,bottom:70,left:0,keys:'Option Space',first:true})")
        assert state()["mode"] == "idle" and len(state()["shapes"]) == 1
        js("aura.tell({kind:'toggle'})")
        assert state()["open"] and len(state()["shapes"]) == 2
        js("document.getElementById('say1').value='Throw old.txt away';document.querySelector('.say').requestSubmit()")
        until(lambda: state()["mode"] == "ask")
        assert a.window.cards and "old.txt" in state()["line"] and js("document.querySelectorAll('#card li').length") == 2
        js("aura.tell({kind:'work',x:10,y:60,w:300,h:200});aura.tell({kind:'aim',x:80,y:90,ms:50})")
        assert js("document.getElementById('mine').classList.contains('on')") and len(state()["shapes"]) == 3
        js("document.querySelector('#card [data-do=yes]').click()")
        until(lambda: state()["mode"] == "done")
        assert not (tmp_path / "w" / "old.txt").exists() and "in the trash" in js("document.getElementById('card').innerText")
        js("document.querySelector('#card [data-do=right]').click()")
        until(lambda: a.aura.store.get_run(a.session[0])["outcome"] == "ok")
        until(lambda: state()["mode"] == "idle")
        # how much it asks: picked for the next job only, then for all
        (a.aura.cfg.home / "config.toml").write_text("")
        js("aura.tell({kind:'toggle'});document.querySelector('#card [data-do=modes]').click()")
        assert "Autopilot" in js("document.getElementById('card').innerText") and "can’t be undone" in js("document.getElementById('card').innerText")
        (tmp_path / "modes.jpg").write_bytes(p.picture().data)
        js("document.querySelector('#card [data-k=task]').click()")
        assert "Allow all in this job" in js("document.querySelector('#card [data-do=modes]').ariaLabel") and a.aura.cfg.permission == "ask"
        js("document.querySelector('#card [data-do=modes]').click();document.querySelector('#card [data-k=auto]').click()")
        until(lambda: a.aura.cfg.permission == "auto" and "Autopilot" in js("document.querySelector('#card [data-do=modes]').ariaLabel"))
        js("document.querySelector('#card [data-do=modes]').click();document.querySelector('#card [data-k=task]').click();document.querySelector('#card [data-do=shut]').click()")
        # another job: pause, go on, and Escape twice
        js("aura.tell({kind:'toggle'});document.getElementById('say1').value='Look around';document.querySelector('.say').requestSubmit()")
        until(lambda: a.live and state()["mode"] in ("work", "think"))
        js("document.querySelector('#card [data-do=hold]').click()")
        until(lambda: state()["mode"] == "held")
        run = next(iter(a.live.values()))
        assert run.permission == "task" and a.aura.cfg.permission == "auto"
        time.sleep(0.9)
        n = run.steps
        time.sleep(0.9)
        assert run.steps == n
        js("document.querySelector('#card [data-do=on]').click()")
        until(lambda: run.steps > n + 1)
        js("aura.tell({kind:'esc',mine:true});aura.tell({kind:'esc',mine:false})")
        until(lambda: not a.live)
        assert a.aura.store.get_run(run.id)["status"] == "stopped"
    finally:
        a.window.drop_all()
        a.aura.close()
        srv.shutdown()
