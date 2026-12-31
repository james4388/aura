"""The window: who gets in, and one job from start to verdict through the real page in a real browser."""

import json
import time
import urllib.error
import urllib.request

import pytest
from helpers import FakeModel, call
from test_browser import chrome_path

from aura.app.server import App, start
from aura.config import Config
from aura.tools.base import ToolError


@pytest.fixture
def app(tmp_path):
    a = App(Config(home=tmp_path / "h", workspace=tmp_path / "w", browser={"enabled": False}, sandbox="none", check=False, learn=False),
            models={"main": FakeModel([call("add_tasks", titles=["Look", "Write"])], call("write_file", path="a.txt", text="hi"),
                                                 ("save_skill", {"name": "hello", "description": "Say hi", "body": "Write hi."}),
                                                 [call("set_task", id=1, status="done"), call("set_task", id=2, status="done")], "Wrote a.txt.")}, desktop=None)
    srv = start(a)
    yield a, f"http://127.0.0.1:{srv.server_port}"
    a.window.drop_all()
    a.aura.close()
    srv.shutdown()


def ask(url, key="", body=None, host=None):
    r = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers={**({"X-Aura": key} if key else {}), **({"Host": host} if host else {})})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(r, timeout=10) as f:
            return f.status, f.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_only_the_secret_gets_in(app):
    a, url = app
    assert ask(url + "/api/state")[0] == 403 and ask(url + "/api/state", "wrong")[0] == 403 and ask(url + "/api/run", "", {"goal": "x"})[0] == 403
    assert ask(url + "/api/state", a.secret, host="evil.example:80")[0] == 403 and ask(url + "/", host="evil.example")[0] == 403
    code, page = ask(url + "/")
    assert code == 200 and a.secret not in page and "Aura · " in page and ask(url + "/api/state", a.secret)[0] == 200


@pytest.mark.skipif(not chrome_path(), reason="no Chrome here")
def test_a_job_through_the_page(app, make, tmp_path):
    a, url = app
    b = make(browser={"path": chrome_path(), "headless": True, "allow_local": True})
    p = b.browser.page(b.new_run("drive the page"))
    p.goto(f"{url}/#{a.secret}")

    def ref(words):
        return next(x for x in p.js("view", 20000)["lines"] if words in x and "[e" in x).split("[")[1].split("]")[0]

    def until(words, wait=15):
        end = time.monotonic() + wait
        while not p.js("has", words):
            if time.monotonic() > end:
                pytest.fail(f"no {words!r} on the page:\n" + "\n".join(p.js("view", 20000)["lines"]) + f"\nwaiting: {a.window.cards}")
            time.sleep(0.05)

    def tap(words):
        """The page redraws as the job goes on, so a button may move between looking and clicking."""
        for _ in range(20):
            try:
                return p.click(ref(words))
            except (StopIteration, ToolError):
                time.sleep(0.1)
        raise AssertionError((words, p.js("view", 20000)["lines"]))

    p.type(ref("What should Aura do"), "Write hi to a.txt")
    p.press("Enter")
    until("Save a skill called hello?")
    # an answer from before the card came, arriving late, must not hide the card
    p.cmd("Runtime.evaluate", {"awaitPromise": True, "expression": """(async () => { const real = api; let first = true;
        api = async (path, body) => { const old = path === 'state' && first; first = false; const d = await real(path, body);
            if (old) { await new Promise(r => setTimeout(r, 500)); d.cards = [] } return d };
        await Promise.all([refresh(), refresh()]); api = real })()"""})
    until("Save a skill called hello?", 0)
    (tmp_path / "card.jpg").write_bytes(p.picture().data)
    assert not a.aura.skills.get("hello")
    tap('"Yes"')
    until("Wrote a.txt.")
    assert (a.aura.cfg.workspace / "a.txt").read_text() == "hi"
    until("Look")
    (tmp_path / "page.jpg").write_bytes(p.picture().data)
    tap("It was right")
    until("Marked as right")
    assert a.aura.store.one("SELECT * FROM runs")["outcome"] == "ok"
