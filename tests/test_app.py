"""The window: who gets in, and one job from start to verdict through the real page in a real browser."""

import json
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest
from helpers import FakeModel, call
from test_browser import chrome_path
from test_connect import server  # noqa: F401 - a made-up model server

from aura.app import setup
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


@pytest.fixture
def browse(make):
    """A page in a real browser, with a few hands for it."""
    if not chrome_path():
        pytest.skip("no Chrome here")
    b = make(browser={"path": chrome_path(), "headless": True, "allow_local": True})
    p = b.browser.page(b.new_run("drive the page"))

    class Hands:
        page = p

        def js(self, code):
            r = p.cmd("Runtime.evaluate", {"expression": code, "awaitPromise": True, "returnByValue": True})
            assert "exceptionDetails" not in r, (code, r["exceptionDetails"])
            return r["result"].get("value")

        def until(self, code, wait=15):
            end = time.monotonic() + wait
            while not (got := self.js(code)):
                if time.monotonic() > end:
                    import traceback                             # what every thread of Aura is doing then, to see what it waits for
                    busy = "\n".join("".join(traceback.format_stack(f)[-6:]) for f in sys._current_frames().values() if any("aura" in s.filename for s in traceback.extract_stack(f)))
                    pytest.fail(f"never true: {code}\n" + self.js("document.body.innerText") + "\n" + busy)
                time.sleep(0.05)
            return got

        def has(self, words, wait=15):
            return self.until(f"document.body.innerText.includes({json.dumps(words)})", wait)

        def ref(self, words):
            return next(x for x in p.js("view", 20000)["lines"] if words in x and "[e" in x).split("[")[1].split("]")[0]

        def tap(self, words):
            """The page redraws as the job goes on, so a button may move between looking and clicking."""
            for _ in range(20):
                try:
                    return p.click(self.ref(words))
                except (StopIteration, ToolError):
                    time.sleep(0.1)
            raise AssertionError((words, p.js("view", 20000)["lines"]))

        def type(self, words, text):
            p.type(self.ref(words), text)
    return Hands()


def test_a_job_through_the_page(app, browse, tmp_path):
    a, url = app
    h = browse
    h.page.goto(f"{url}/#{a.secret}")
    h.type("What should Aura do", "Write hi to a.txt")
    h.page.press("Enter")
    h.has("Save a skill called hello?")
    # an answer from before the card came, arriving late, must not hide the card
    h.js("take({...S, at: S.at - 1, cards: []}, cur)")
    assert h.js("document.body.innerText.includes('Save a skill called hello?')")
    assert not a.aura.skills.get("hello")
    h.tap('"Yes"')
    h.has("Wrote a.txt.")
    assert (a.aura.cfg.workspace / "a.txt").read_text() == "hi"
    assert h.js("J.files.map(f => f.name).join()") == "a.txt" and h.js("document.querySelectorAll('ol.list li.done').length") == 2
    h.tap("Every step")
    h.has("Writing a.txt")
    (tmp_path / "page.jpg").write_bytes(h.page.picture().data)
    h.tap("something")
    h.type("What was wrong?", "it should say hello")
    h.tap('"Send"')
    h.has("You said this is wrong: it should say hello")
    row = a.aura.store.one("SELECT * FROM runs")
    assert (row["outcome"], row["note"]) == ("bad", "it should say hello")


def test_the_box_above_the_list_finds_jobs_and_documents(app, browse, monkeypatch):
    a, url = app
    h, shown = browse, []
    monkeypatch.setattr(setup, "_open", lambda path, show: shown.append((path, show)))
    lease = a.aura.cfg.workspace / "scan 12.txt"
    lease.write_text("The tenant may keep bees on the roof. <b>Rent</b> is 900.")
    for k in range(3):
        a.aura.store.start_run(f"j{k}", ["Sort the photos", "Find out who paints fences", "Order bread"][k], "m", None, [])
        a.aura.store.set_run(f"j{k}", status="done", answer=["Sorted.", "Moss and Sons do.", "Ordered."][k], ended=1.0)
    a.aura.recall.catch_up()
    a.aura.recall.document(lease, "", [("", lease.read_text())])
    h.page.goto(f"{url}/#{a.secret}")
    h.type("Find a job or document", "moss")
    h.until("document.querySelectorAll('#jobs .job').length == 1")
    h.tap("Find out who paints fences")
    h.has("Moss and Sons do.")
    assert h.js("document.querySelector('#seek').value") == "moss"
    h.type("Find a job or document", "bees")
    h.has("Documents it opened")
    assert "<b>Rent</b>" in h.js("document.querySelector('#jobs').innerText")
    h.js("document.querySelector('#jobs .job').click()")
    for _ in range(40):
        if shown:
            break
        time.sleep(0.05)
    assert shown == [(str(lease), True)]
    assert "error" in json.loads(ask(url + "/api/show_document", a.secret, {"path": str(a.aura.cfg.home / "aura.db")})[1])
    h.type("Find a job or document", "submarine")
    h.has("Nothing has these words")
    h.type("Find a job or document", "")
    h.until("document.querySelectorAll('#jobs .job').length == 3")


def test_connecting_models_and_sharing_the_work(tmp_path, browse, server, monkeypatch):
    """From nothing to two models with their own parts, all through the page."""
    from test_connect import green
    monkeypatch.delenv("AURA_MODEL", raising=False)
    server.pages.update({"/api/tags": {"models": [{"name": "small", "size": 17e9}, {"name": "big", "size": 20e9}]}, "/api/ps": {"models": [{"name": "small", "context_length": 65536}, {"name": "big", "context_length": 65536}]},
                         "/api/show": {"capabilities": ["completion", "tools"], "model_info": {"x.context_length": 262144}}, "/v1/chat/completions": green})
    ws = tmp_path / "w"
    a = App(Config(home=tmp_path / "h", workspace=ws, browser={"enabled": False}, sandbox="none"), desktop=None)
    srv = start(a)
    h = browse
    try:
        h.page.goto(f"http://127.0.0.1:{srv.server_port}/#{a.secret}")
        h.has("Connect a model")
        h.type("Address", server.url)
        h.type('"Name"', "Home server")
        h.tap('"Connect"')
        h.has("Connected. 2 models")
        h.tap("small")
        h.tap("Start using Aura")
        h.has("What should I do?")
        assert a.aura.cfg.model_name() == "local-small" and a.aura.cfg.workspace == ws.resolve() and a.aura.model().name == "local-small"
        h.tap("Settings")
        h.tap("Connect a model")
        h.type("Address", server.url)
        h.tap('"Connect"')
        h.has("Connected. 2 models")
        h.tap('"big')
        h.tap("Add this model")
        h.until("!F && S.setup.models.length == 2")
        assert a.aura.cfg.model_name() == "local-small"            # added, and nothing else changed
        h.tap("Deep plan")
        h.tap("See if they fit together")
        h.has("They fit")
        h.tap('"Save"')
        h.until("S.setup.mode == 'deep'")
        assert a.aura.cfg.roles == {"main": "local-small", "planner": "local-big", "checker": "local-big"} and a.aura.planner().name == "local-big"
        h.tap("Remove big")
        h.until("S.setup.models.length == 1")
        assert a.aura.cfg.roles == {"main": "local-small"} and a.aura.planner() is None
        more = tmp_path / "more"
        more.mkdir()
        h.tap("Allow another folder")
        h.type("The whole path", str(more))
        h.tap("Use it")
        h.until("S.setup.folders.length == 1")
        assert a.aura.cfg.folders == [more.resolve()]
        h.js("document.querySelector('[data-k=learn]').click()")
        h.until("S.setup.learn === false")
        assert a.aura.cfg.learn is False
    finally:
        a.close()
        srv.shutdown()


def test_what_it_learned_can_be_changed_and_forgotten(app, browse):
    a, url = app
    n = a.aura.lessons.add("adding up a ledger", "leave out rows marked V", goal="Sum up March")
    h = browse
    h.page.goto(f"{url}/#{a.secret}")
    h.tap("What it learned")
    h.has("leave out rows marked V")
    h.tap("Change it")
    h.type("Do this", "leave out rows marked V or X")
    h.tap("Keep my wording")
    h.has("leave out rows marked V or X")
    assert a.aura.lessons.get(n)["dropped"] == "you wrote it anew" and a.aura.lessons.status(n + 1, "fake") == "new"
    h.tap("Forget it")
    h.has("You removed it")
    assert a.aura.lessons.get(n + 1)["dropped"]


def test_only_a_jobs_own_files_open_and_never_a_program(tmp_path, monkeypatch):
    w = tmp_path / "w"
    w.mkdir()
    for f in ("a.txt", "run.sh", "other.txt"):
        (w / f).write_text("x")
    rows = [{"kind": "start", "folder": str(w)}, *({"kind": "tool", "ok": True, "tool": "write_file", "args": {"path": f}} for f in ("a.txt", "run.sh", "gone.txt"))]
    assert [(f["name"], f["opens"]) for f in setup.made(rows)] == [("a.txt", True), ("run.sh", False)]
    ran = []
    monkeypatch.setattr(setup.subprocess, "run", lambda c, **k: ran.append(c))
    monkeypatch.setattr(setup.sys, "platform", "darwin")
    a, sh = ((w / f).resolve() for f in ("a.txt", "run.sh"))
    setup.open_file(str(a), rows, False)
    setup.open_file(str(sh), rows, False)
    assert ran == [["/usr/bin/open", str(a)], ["/usr/bin/open", "-R", str(sh)]]
    for bad in (w / "other.txt", tmp_path / "x", "/etc/passwd"):
        with pytest.raises(ValueError):
            setup.open_file(str(bad), rows, False)


def test_a_folder_that_is_everything_is_refused(app):
    a, url = app
    a.aura.cfg.home.mkdir(exist_ok=True)
    (a.aura.cfg.home / "config.toml").write_text("")
    from pathlib import Path
    for bad in (str(Path.home()), Path.home().anchor, "/no/such/folder"):
        assert ask(url + "/api/folder", a.secret, {"path": bad})[0] == 400


def test_closing_waits_until_what_a_job_did_is_written_down(tmp_path):
    a = App(Config(home=tmp_path / "h", workspace=tmp_path / "w", browser={"enabled": False}, sandbox="none", check=False, learn=False),
            models={"main": FakeModel(lambda t: time.sleep(0.4) or call("list_files"), *[lambda t: time.sleep(0.2) or call("list_files")] * 50)}, desktop=None)
    rid = a.do("run", {"goal": "Look around"})["run"]
    time.sleep(0.2)
    a.close()
    from aura.store import Store
    assert Store(tmp_path / "h" / "aura.db").get_run(rid)["status"] == "stopped"


def test_files_dropped_pasted_and_picked(tmp_path, browse):
    """What a person hands over shows above the box, goes with the job, and is read without a question."""
    from aura.lab import papers
    ws, out = tmp_path / "w", tmp_path / "Downloads"
    out.mkdir()
    (out / "bill.docx").write_bytes(papers.docx(["Pay 61 by Friday."]))
    model = FakeModel(lambda turns: call("read_file", path=str(out / "bill.docx")), "61 by Friday.", "Seen.")
    a = App(Config(home=tmp_path / "h", workspace=ws, browser={"enabled": False}, check=False, learn=False), models={"main": model}, desktop=None)
    a.pick_folder, a.pick_files = lambda: "", lambda: [str(out / "bill.docx")]
    srv = start(a)
    h = browse
    try:
        h.page.goto(f"http://127.0.0.1:{srv.server_port}/#{a.secret}")
        h.has("What should I do?")
        h.tap("Attach a file")
        h.has("bill.docx")
        drop = """(()=>{const d=new DataTransfer();d.items.add(new File(['a,b\\n1,2'],'../my:list.csv'));d.items.add(new File(['x'],'no.txt'));dispatchEvent(new DragEvent('drop',{dataTransfer:d,bubbles:true,cancelable:true}))})()"""
        h.js(drop)
        h.has("no.txt")
        (tmp_path / "chips.jpg").write_bytes(h.page.picture().data)
        h.js("[...document.querySelectorAll('.given span')].find(x=>x.innerText.includes('no.txt')).querySelector('button').click()")
        slow = threading.Event()                     # Go is pressed while a file is still on its way: the job starts with it once it is there
        keep, a.keep = a.keep, lambda *x: slow.wait(20) and keep(*x)
        h.js(drop.replace("no.txt", "late.txt").replace("../my:list.csv", "late.csv"))
        h.type("What should Aura do", "What do I owe?")
        h.page.press("Enter")
        time.sleep(0.5)
        assert not a.aura.store.one("SELECT * FROM runs") and h.js("document.querySelector('#text').value") == "What do I owe?"
        slow.set()
        h.has("61 by Friday.", 40)
        assert (ws / "Given to Aura" / "_my_list.csv").read_text() == "a,b\n1,2"
        row = a.aura.store.one("SELECT * FROM runs")
        from aura.trace import Trace
        rows = Trace(tmp_path / "h" / "runs" / row["id"]).rows()
        told = next(r for r in rows if r["kind"] == "turn")["text"]
        assert str(out / "bill.docx") in told and "my_list.csv" in told and "no.txt" not in told and "late.csv" in told and "late.txt" in told
        assert [r["ok"] for r in rows if r["kind"] == "tool"] == [True]
        assert not h.js("document.querySelectorAll('.given span').length")
    finally:
        a.close()
        srv.shutdown()


def test_the_list_folds_what_is_done_and_the_job_has_a_short_name(app, browse, tmp_path):
    a, url = app
    goal = "Sort the letters in my folder by day, and then write a list of all of them with who wrote each one, and when"
    a.aura.model("main").steps = [
        call("add_tasks", titles=["Read the letters", "Write the list", "Look it over"], job="A list of my letters"), call("set_task", id=1, status="done", note="Nine letters, three days"), call("set_task", id=2, status="doing"),
        call("add_tasks", titles=["Find who wrote each one"]), call("set_task", id=4, status="done", note="All signed"), "I stopped half way.", "I stopped half way."]
    a.aura.do(goal)
    h = browse
    h.page.goto(f"{url}/#{a.secret}")
    h.tap("A list of my letters")
    h.has(goal)
    assert h.js("document.querySelector('h1').innerText") == "A list of my letters"
    order = h.js("[...document.querySelectorAll('ol.list li')].map(x=>x.innerText.split('\\n')[0]).join('|')")
    assert order == "Read the letters|Write the list|Find who wrote each one|Look it over"
    assert not h.js("document.body.innerText.includes('Nine letters')")
    (tmp_path / "list.jpg").write_bytes(h.page.picture().data)
    h.tap('button "Read the letters"')
    h.has("Nine letters, three days")
