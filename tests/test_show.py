"""Watching a test run on a page: everything is there to see, and nothing about the run changes."""

import json
import re
import threading
import time
import urllib.error
import urllib.request

import pytest
from helpers import FakeModel, FakePerson
from test_browser import chrome_path

from aura.agent import Aura
from aura.config import Config
from aura.lab import bench
from aura.lab.run import Lab
from aura.lab.show import Show
from aura.lab.standin import StandIn

web = pytest.mark.skipif(not chrome_path(), reason="no Chrome here")


def get(show, path, secret=None, host=None):
    r = urllib.request.Request(f"http://127.0.0.1:{show.srv.server_port}{path}", headers={"X-Aura": show.secret if secret is None else secret, **({"Host": host} if host else {})})
    with urllib.request.urlopen(r, timeout=30) as f:
        return f.read()


def lab_of(a, names, heard=None, wait=0.0, **kw):
    def model(j, s, k):
        m = StandIn(f"{j.name}/{s}")
        ask = m.complete

        def complete(system, turns, tools):
            if heard is not None:
                heard.append(json.dumps([system, [[t.text, *[r.text for r in t.results]] for t in turns]]))
            time.sleep(wait)
            return ask(system, turns, tools)
        m.complete = complete
        return m
    lab = Lab(a, model, model_name="stand-in", standin=True, **kw)
    lab.explain = True
    return lab, [next(j for j in lab.jobs if j.name == n) for n in names]


@pytest.fixture
def show():
    s = Show("test")
    yield s
    s.close()


def test_every_step_and_how_it_ended(make, show):
    lab, jobs = lab_of(make(), ["ledger/practice", "sort-files/practice"])
    lab.show, show.lab = show, lab
    bench.tools(lab, jobs, 1)
    d = json.loads(get(show, "/state"))
    assert d["part"]["name"].startswith("The tools alone") and (d["part"]["done"], d["part"]["right"], d["part"]["of"]) == (2, 2, 2) and not d["live"]
    runs = bench.model(lab, jobs, 1)
    d = json.loads(get(show, f"/state?at=-1&past={len(d['past'])}"))
    assert [(x["job"], x["ok"], x["count"]) for x in d["past"]] == [(r.job, r.ok, r.steps) for r in runs] and not any(x["alone"] for x in d["past"])
    assert d["part"]["done"] == 2 and d["part"]["right"] == sum(r.ok for r in runs)
    x = d["past"][0]
    assert x["goal"] and any("ledger.csv" in s["line"] for s in x["steps"]) and "ledger.csv" in x["last"][0]["with"] and "amount" in x["last"][0]["got"]
    rep = bench.report(lab, lab.aura.model("main"), {}, runs, 2)
    assert rep["watched"] is True and all(r["watched"] for r in rep["runs"])
    lab.show = None
    runs = bench.model(lab, jobs, 1)
    rep = bench.report(lab, lab.aura.model("main"), {}, runs, 2)
    assert "watched" not in rep and not any(r["watched"] for r in rep["runs"])


def test_only_this_computer_with_the_secret_and_only_to_look(show):
    assert b"<title>Aura \xc2\xb7 " in get(show, "/", "") and show.secret.encode() not in get(show, "/", "")       # "Aura ·": the windows that Aura itself never sees or works
    for kw in ({"secret": "wrong"}, {"secret": ""}, {"host": "evil.example"}):
        with pytest.raises(urllib.error.HTTPError) as e:
            get(show, "/state", **kw)
        assert e.value.code == 403
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(urllib.request.Request(show.url.split("#")[0] + "state", b"{}", headers={"X-Aura": show.secret}), timeout=10)
    assert e.value.code == 501                       # there is nothing to send it


def test_a_page_that_breaks_cannot_break_a_job(make, show, monkeypatch):
    lab, jobs = lab_of(make(), ["sort-files/practice"])
    lab.show, show.lab = show, lab
    monkeypatch.setattr("aura.lab.show.steps", lambda rows: 1 / 0)
    with pytest.raises(ZeroDivisionError):           # so it does break
        show.begin(jobs[0], "", False).view()
    show.live.clear()
    r = lab.tools_alone(jobs[0], 1000)
    assert r.ok and not show.live


@web
def test_watched_or_not_the_job_is_the_same(make, show):
    heard = {False: [], True: []}
    got = {}
    for watched in (False, True):
        lab, jobs = lab_of(make(browser={"path": chrome_path()}), ["basket/practice", "rooms/practice", "tickets/practice"], heard[watched])
        lab.show = show if watched else None
        got[watched] = [(r.job, r.ok, r.steps, r.broke or r.detail) for r in bench.model(lab, jobs, 1)]
    assert got[True] == got[False]
    same = lambda xs: [re.sub(r"aura-lab-\w+|\d\d:\d\d\b", "", x) for x in xs]                       # noqa: E731
    assert same(heard[True]) == same(heard[False])   # word for word what the model is told


@web
def test_the_page_shows_the_work(make, tmp_path, show):
    """The page in a browser of its own, beside the browser it shows."""
    lab, jobs = lab_of(make(browser={"path": chrome_path()}), ["rooms/practice"], wait=1.0)
    lab.show, show.lab = show, lab
    show.stage("stand-in", 1)
    viewer = Aura(Config(home=tmp_path / "v", workspace=tmp_path / "vw", check=False, learn=False, browser={"path": chrome_path(), "headless": True, "allow_local": True}), FakePerson(), models={"main": FakeModel()}, desktop=None)
    try:
        page = viewer.browser.page(viewer.new_run("x"))
        page.goto(show.url)

        def see(js, want=True, wait=20):
            end = time.monotonic() + wait
            while (got := page.cmd("Runtime.evaluate", {"expression": js, "returnByValue": True})["result"].get("value")) != want:
                assert time.monotonic() < end, (js, got, page.cmd("Runtime.evaluate", {"expression": "document.body.innerText", "returnByValue": True})["result"].get("value"))
                time.sleep(0.05)
        out = []
        t = threading.Thread(target=lambda: out.extend(bench.model(lab, jobs, 1)))
        t.start()
        see("document.getElementById('now').innerText.includes('Thinking')")
        see("(document.querySelector('#stage img')||{}).naturalWidth>600", wait=30)
        see("document.getElementById('steps').innerText.includes('rooms.test')")
        see("!document.getElementById('dot').hidden")            # where it pressed
        t.join(60)
        see("document.getElementById('end').innerText.startsWith('Wrong')" if not out[0].ok else "document.getElementById('end').innerText.startsWith('Right')")
        s = next(iter(show.pictures.values()))
        assert s["size"][0] and page.cmd("Runtime.evaluate", {"expression": "document.querySelector('#stage img').naturalWidth"})["result"]["value"] == 1280
        show.tell("The Terminal asks if it may go on")
        see("document.getElementById('says').innerText", "The Terminal asks if it may go on")
        show.close()
        see("document.getElementById('part').innerText", "The test is over")
        see("document.querySelectorAll('.job').length", 2)           # the job, and the tools alone on the same one
        assert not page.news
    finally:
        viewer.close()


@web
def test_the_last_picture_is_how_it_ended(make, show):
    """The page that came after the last press is in the picture, also when a lot moved just before."""
    lab, jobs = lab_of(make(browser={"path": chrome_path()}), ["basket/practice"], wait=0.7)
    lab.show = show
    seen = []
    was = show.ended
    show.ended = lambda s, r: (seen.append(s.pics), was(s, r))
    bench.model(lab, jobs, 1)
    assert seen and seen[0] >= 4


def test_the_switch_opens_the_page_once(tmp_path, monkeypatch, capsys):
    from aura import cli
    opened = []
    monkeypatch.setenv("AURA_HOME", str(tmp_path / "h"))
    (tmp_path / "h").mkdir()
    (tmp_path / "h" / "config.toml").write_text(f"workspace = {json.dumps(str(tmp_path / 'w'))}\n[browser]\nenabled = false\n", encoding="utf-8")
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url) or True)
    assert cli.main(["lab", "bench", "--standin", "--watch", "--yes", "--no-mouse", "--family", "sort-files", "--repeats", "1", "--report", str(tmp_path / "r.json")]) == 0
    out = capsys.readouterr().out
    assert len(opened) == 1 and opened[0] in out and json.loads((tmp_path / "r.json").read_text())["watched"] is True
    with pytest.raises(OSError):                     # it is gone with the run
        urllib.request.urlopen(opened[0].split("#")[0], timeout=3)
