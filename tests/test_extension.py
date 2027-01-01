"""Aura in one group of tabs, through its extension. A Chrome for Testing of the test's own, with a page of "theirs" open in it: set AURA_TEST_CHROME_FULL to its path.
Google's ordinary Chrome takes no extension from a command line, and the small Chromium of the other tests has none at all."""

import json
import os
import subprocess
import time

import pytest
from helpers import call
from test_browser import PAGES, _rows, go, ref, site  # noqa: F401

from aura.browser import link
from aura.browser.cdp import CDP, CDPError
from aura.browser.chrome import _port_of


FULL = os.environ.get("AURA_TEST_CHROME_FULL", "")


class Theirs:
    """Their Chrome, and what they do in it by hand."""

    def __init__(self, d, home, url, *args, beside=None):
        self.d, self.home = d, home
        ext = link.install(home, d)
        ext = f"{ext},{beside}" if beside else ext
        self.p = subprocess.Popen([FULL, "--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=0", f"--user-data-dir={d}", "--no-first-run", f"--load-extension={ext}",
                                   "--disable-features=DisableLoadExtensionCommandLineSwitch", *args, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.until(lambda: _port_of(str(d)))
        self.c = CDP(_port_of(str(d)))
        self.until(lambda: self.worker())
        self.s = self.c.call("Target.attachToTarget", {"targetId": self.worker(), "flatten": True})["sessionId"]
        self.until(lambda: link.places(home))
        self.developer_mode()

    def developer_mode(self):
        """The switch the person turned on when they added the extension: without it, Chrome keeps one like this off once it starts again."""
        t = self.c.call("Target.createTarget", {"url": "chrome://extensions", "background": True})["targetId"]
        s = self.c.call("Target.attachToTarget", {"targetId": t, "flatten": True})["sessionId"]
        code = "new Promise(r=>chrome.developerPrivate.updateProfileConfiguration({inDeveloperMode:true},()=>chrome.developerPrivate.getProfileConfiguration(x=>r(x.inDeveloperMode))))"
        self.until(lambda: self.c.call("Runtime.evaluate", {"expression": "!!globalThis.chrome?.developerPrivate"}, s)["result"].get("value"))
        assert self.c.call("Runtime.evaluate", {"expression": code, "awaitPromise": True, "returnByValue": True}, s)["result"].get("value") is True
        self.c.call("Target.closeTarget", {"targetId": t})

    def until(self, what, secs=30):
        end = time.monotonic() + secs
        while not (got := what()):
            assert time.monotonic() < end, "waited in vain"
            time.sleep(0.05)
        return got

    def worker(self):
        return next((t["targetId"] for t in self.c.call("Target.getTargets")["targetInfos"] if t["type"] == "service_worker" and link.ID in t["url"]), "")

    def do(self, code):
        r = self.c.call("Runtime.evaluate", {"expression": f"(async()=>{{{code}}})()", "awaitPromise": True, "returnByValue": True}, self.s)
        assert "exceptionDetails" not in r, r
        return r["result"].get("value")

    def tabs(self):
        """Their numbers, addresses and the name of the group each is in."""
        names = self.do("const g=Object.fromEntries((await chrome.tabGroups.query({})).map(x=>[x.id,x.title+' '+x.color]));return (await chrome.tabs.query({})).map(t=>[t.id,g[t.groupId]||''])")
        urls = self.do("return (await chrome.debugger.getTargets()).filter(t=>t.type=='page').map(t=>[t.tabId,t.url,t.attached])")
        return {t: (next((u for n, u, _ in urls if n == t), ""), name, next((a for n, _, a in urls if n == t), False)) for t, name in names}


#: On Windows all of these tests share one entry in the registry.
pytestmark = pytest.mark.xdist_group("extension")


@pytest.fixture
def theirs(tmp_path, site):  # noqa: F811
    if not FULL:
        pytest.skip("no Chrome here that takes an extension")
    t = Theirs(tmp_path / "their profile", tmp_path / "home0", site + "/two")
    yield t
    t.p.kill()
    t.p.wait()


VAULT = """// like a password manager: a frame of its own on a page where someone signs in, and for a moment beside a box
const put = () => { const f = document.createElement('iframe'); f.src = chrome.runtime.getURL('menu.html'); document.body.append(f); return f; };
if (document.querySelector('.sign-in')) put();
document.getElementById('brief')?.addEventListener('click', () => { const f = put(); setTimeout(() => f.remove(), 900); });
"""


@pytest.fixture
def with_vault(tmp_path, site):  # noqa: F811
    """Their Chrome with another extension in it too, which puts frames of its own into pages. Chrome lets no debugger near those."""
    if not FULL:
        pytest.skip("no Chrome here that takes an extension")
    v = tmp_path / "vault"
    v.mkdir()
    (v / "manifest.json").write_text(json.dumps({"manifest_version": 3, "name": "Made-up vault", "version": "1", "content_scripts": [{"matches": ["<all_urls>"], "js": ["in.js"]}],
                                                 "web_accessible_resources": [{"resources": ["menu.html"], "matches": ["<all_urls>"]}]}))
    (v / "menu.html").write_text("<p>menu</p>")
    (v / "in.js").write_text(VAULT)
    PAGES["/sign-in"] = "<title>Sign in</title><h1>Sign in</h1><form class=sign-in><input aria-label=User><input type=password><button>Go</button></form>"
    PAGES["/brief"] = "<title>Brief</title><h1>Brief</h1><button id=brief onclick=\"this.after('it was pressed')\">Press</button>"
    t = Theirs(tmp_path / "their profile", tmp_path / "home0", site + "/two", beside=v)
    yield t
    t.p.kill()
    t.p.wait()


def linked(make, **kw):
    a = make(browser={"allow_local": True, "throwaway": True, "path": FULL}, **kw)
    a.cfg.own_chrome = True
    return a


def test_it_works_in_a_group_of_its_own_and_asks_nobody(make, theirs, site, person):  # noqa: F811
    a = linked(make)
    t = go(a, call("browser_open", url=site + "/"), lambda t: call("browser_type", ref=ref(t[0].text, '"Name"'), text="Ann"), lambda t: call("browser_click", ref=ref(t[0].text, '"More info"')),
           lambda t: call("browser_click", ref=ref(t[0].text, '"Second page"')), call("browser_tabs"))
    assert "Tea shop" in t[0].text and '"Ann"' in t[1].text and "opened!" in t[2].text and "new tab opened" in t[3].text, [x.text for x in t]
    assert t[4].text.count("/two") == 1 and not person.questions
    now = theirs.tabs()
    assert sorted((u.rsplit("/", 1)[1], g, on) for u, g, on in now.values()) == [("", "Aura cyan", False), ("two", "", False), ("two", "Aura cyan", False)]      # the job is over, so nothing holds them
    assert a.browser.own and a.browser.linked and a.browser.pid == theirs.p.pid and a.browser._proc is None
    assert next(r for r in _rows(a) if r["kind"] == "browser")["group"] is True
    assert "a group called Aura" in a.model().systems[-1]
    a.close()                                        # Aura goes: its tabs stay, and nothing holds them
    theirs.until(lambda: not any(on for _, _, on in theirs.tabs().values()))
    assert theirs.p.poll() is None and len(theirs.tabs()) == 3


def test_a_tab_is_given_and_taken_back(make, theirs, site):  # noqa: F811
    a = linked(make)
    mine = next(iter(theirs.tabs()))

    def give(_):
        theirs.do(f"await chrome.tabs.group({{tabIds:{mine},groupId:group}})")
        theirs.until(lambda: any(p.given for x in a.browser.pages.values() for p in x))
        return call("browser_look")

    def take(_):
        theirs.do(f"await chrome.tabs.ungroup({mine})")
        theirs.until(lambda: not theirs.tabs()[mine][2] and not any(p.given and not p.gone for x in a.browser.pages.values() for p in x))         # Aura hears of it a moment later
        return call("browser_look")
    t = go(a, call("browser_open", url=site + "/"), give, call("browser_tabs"), lambda t: call("browser_tabs", go_to=next(int(x.split(".")[0]) for x in t[2].text.splitlines() if "/two" in x)), take)
    assert "gave you a tab" in t[1].text and "/two" in t[2].text and "/two" in t[3].text and "Tea shop" in t[4].text, [x.text for x in t]
    assert theirs.tabs()[mine][1:] == ("", False)


def test_where_chrome_keeps_aura_out_it_stays_with_its_tab(make, with_vault, site, person):  # noqa: F811
    """A page with something of another extension on it. Aura took the tab for closed there, and opened a new one each time."""
    a, theirs = linked(make), with_vault

    def signed_in(_):
        """They did it themselves, and the page moved on."""
        tab = next(n for n, (_, g, _) in theirs.tabs().items() if g)
        theirs.do(f"await chrome.tabs.update({tab},{{url:'{site}/two'}})")
        theirs.until(lambda: theirs.tabs()[tab][0].endswith("/two"))
        return call("browser_look")
    t = go(a, call("browser_open", url=site + "/"), call("browser_open", url=site + "/sign-in"), call("browser_look"), call("browser_tabs"), signed_in, call("browser_open", url=site + "/sign-in"),
           call("browser_open", url=site + "/"), lambda t: call("browser_type", ref=ref(t[6].text, '"Name"'), text="Ann"))
    for n in (1, 2, 5):
        assert not t[n].ok and "still open" in t[n].text and "/sign-in" in t[n].text and "hand_over" in t[n].text and "password manager" in t[n].text, t[n].text
    assert t[3].text.startswith("1. (here)") and "/sign-in" in t[3].text and len(t[3].text.splitlines()) == 1
    assert "/two" in t[4].text and "Tea shop" in t[6].text and '"Ann"' in t[7].text, [x.text for x in t]
    assert len(theirs.tabs()) == 2 and not person.questions
    said = [r["text"] for r in _rows(a) if r["kind"] == "note"]
    assert any("let go of the tab" in x for x in said) and any("another extension" in x for x in said) and "took the tab up again" in said, said


def test_it_works_behind_another_tab(make, theirs, site, person):  # noqa: F811
    """The person looks at something else meanwhile. Chrome draws nothing in a tab nobody sees, and a picture of it used to take half a minute, or never came."""
    a = linked(make)
    mine = next(iter(theirs.tabs()))

    def away(t):
        theirs.do(f"await chrome.tabs.update({mine},{{active:true}})")
        time.sleep(1.5)
        return call("browser_picture")
    t = go(a, call("browser_open", url=site + "/"), away, lambda t: call("browser_click", ref=ref(t[0].text, '"More info"')), lambda t: call("browser_type", ref=ref(t[0].text, '"Name"'), text="Ann"), call("browser_open", url=site + "/two"), call("browser_picture"), call("browser_tabs"))
    assert all(x.ok for x in t) and "opened!" in t[2].text and '"Ann"' in t[3].text, [x.text for x in t]
    took = [r["seconds"] for r in _rows(a) if r["kind"] == "tool"]
    assert max(took) < 5, took
    assert len(t[6].text.splitlines()) == 1 and theirs.do(f"return (await chrome.tabs.get({mine})).active") is True      # and it never came to the front by itself


def test_the_person_does_their_part_with_aura_off_the_tab(make, theirs, site, person):  # noqa: F811
    a = linked(make)
    PAGES["/check"] = """<title>Just a moment...</title><h1>shop.example</h1><p>Checking that you are a person.</p><input type=hidden name=cf-turnstile-response><div id=challenge-stage></div>"""
    seen = []

    def says(question):
        now = theirs.tabs()
        seen.append([(u.rsplit("/", 1)[1], on) for u, g, on in now.values() if g])
        tab = next(n for n, (_, g, _) in now.items() if g)
        theirs.do(f"await chrome.tabs.update({tab},{{url:'{site}/two'}})")
        theirs.until(lambda: theirs.tabs()[tab][0].endswith("/two"))
        return "Done"
    person.says = says
    t = go(a, call("browser_open", url=site + "/check"), call("browser_open", url=site + "/check?again", new_tab=True), call("hand_over", step="Show that you are a person"), call("browser_look"), call("browser_tabs"))
    assert "theirs to do: use hand_over" in t[0].text and "theirs to do" in t[1].text and seen == [[("check?again", False)]], (seen, [x.text for x in t])
    assert "/two" in t[3].text and "hand_over" not in t[3].text and len(t[4].text.splitlines()) == 1
    assert [r["text"] for r in _rows(a) if r["kind"] == "note" and "tab" in r["text"]] == ["opened a tab: it had none"]


def test_the_next_job_goes_on_in_the_tab_of_the_last_one(make, theirs, site):  # noqa: F811
    a = linked(make)
    go(a, call("browser_open", url=site + "/"))
    n = len(theirs.tabs())
    t = go(a, call("browser_open", url=site + "/two"), call("browser_tabs"))
    assert "/two" in t[0].text and len(t[1].text.splitlines()) == 1 and len(theirs.tabs()) == n


def test_what_another_extension_shows_for_a_moment_is_waited_out(make, with_vault, site):  # noqa: F811
    a = linked(make)
    t = go(a, call("browser_open", url=site + "/brief"), lambda t: call("browser_click", ref=ref(t[0].text, '"Press"')))
    assert t[1].ok and "it was pressed" in t[1].text, t[1].text
    assert len(with_vault.tabs()) == 2


def test_a_given_tab_with_such_a_page_isnt_lost(make, with_vault, site):  # noqa: F811
    a, theirs = linked(make), with_vault
    mine = next(iter(theirs.tabs()))
    theirs.do(f"await chrome.tabs.update({mine},{{url:'{site}/sign-in'}});await put({mine},(await chrome.tabs.get({mine})).windowId)")
    theirs.until(lambda: theirs.tabs()[mine][0].endswith("/sign-in"))
    time.sleep(0.5)
    t = go(a, call("browser_look"), call("browser_open", url=site + "/two"))
    assert "/sign-in" in t[0].text and "still open" in t[0].text and "/two" in t[1].text and len(theirs.tabs()) == 1, [x.text for x in t]


def test_at_the_end_only_the_page_it_ended_on_stays(make, theirs, site):  # noqa: F811
    a = linked(make)
    go(a, call("browser_open", url=site + "/"), lambda t: call("browser_click", ref=ref(t[0].text, '"Second page"')))
    theirs.until(lambda: sum(bool(g) for _, g, _ in theirs.tabs().values()) == 1)
    assert sorted(u.rsplit("/", 1)[1] for u, g, _ in theirs.tabs().values()) == ["two", "two"]      # and theirs


def test_their_cancel_is_final(make, theirs, site):  # noqa: F811
    a = linked(make)

    def cancel(_):
        theirs.do("const t=[...mine.keys()][0];chrome.debugger.onDetach.dispatch({tabId:t},'canceled_by_user')")
        theirs.until(lambda: not any(g for _, g, _ in theirs.tabs().values()))
        return call("browser_tabs")
    t = go(a, call("browser_open", url=site + "/"), cancel)
    assert t[1].text == "No tabs open."


def test_the_button_gives_a_tab_and_the_job_starts_in_it(make, theirs):
    a = linked(make)
    mine = next(iter(theirs.tabs()))
    theirs.do(f"await put({mine},(await chrome.tabs.get({mine})).windowId)")
    t = go(a, call("browser_look"))
    assert "/two" in t[0].text and "the person gave you" in t[0].text and len(theirs.tabs()) == 1
    a.browser.close_tabs(next(iter(a.browser.pages)))
    assert len(theirs.tabs()) == 1                   # theirs is never closed


def test_the_extension_holds_the_limit_whatever_aura_asks(theirs, site):  # noqa: F811
    c = CDP(link.places(theirs.home)[0])
    c.call("Target.setDiscoverTargets", {"discover": True})
    other = next(t["targetId"] for t in theirs.c.call("Target.getTargets")["targetInfos"] if t["url"].endswith("/two"))
    no = [("Target.attachToTarget", {"targetId": other}, ""), ("Target.closeTarget", {"targetId": other}, ""), ("Storage.getCookies", {}, ""), ("Browser.close", {}, "")]
    t = c.call("Target.createTarget", {"url": "about:blank"})["targetId"]
    s = c.call("Target.attachToTarget", {"targetId": t})["sessionId"]
    tab = int(s[1:])
    other_tab = next(n for n in theirs.tabs() if n != tab)
    no += [("Network.getCookies", {}, s), ("Network.getAllCookies", {}, s), ("Target.attachToTarget", {"targetId": other}, s), ("Page.navigate", {"url": "file:///etc/hosts"}, s), ("Page.navigate", {"url": "chrome://settings"}, s),
           ("Page.navigate", {"url": "javascript:1"}, s), ("Runtime.evaluate", {"expression": "1"}, f"t{other_tab}"), ("Fetch.enable", {}, s), ("Page.addScriptToEvaluateOnNewDocument", {"source": "1"}, s)]
    for m, p, on in no:
        with pytest.raises(CDPError):
            c.call(m, p, on, timeout=5)
    assert c.call("Target.getTargets")["targetInfos"][0]["targetId"] == t and len(c.call("Target.getTargets")["targetInfos"]) == 1
    with pytest.raises(CDPError, match="too long"):
        c.call("Runtime.evaluate", {"expression": f"'{'é' * 400_000}'.length"}, s, timeout=5)
    assert c.call("Runtime.evaluate", {"expression": "1+1"}, s)["result"]["value"] == 2
    theirs.do("await chrome.tabs.ungroup((await chrome.tabs.query({groupId:group})).map(t=>t.id))")
    theirs.until(lambda: not theirs.tabs()[tab][2])
    with pytest.raises(CDPError):
        c.call("Runtime.evaluate", {"expression": "1"}, s, timeout=5)
    c.close()


def test_nobody_else_gets_in(theirs):
    from websockets.exceptions import WebSocketException
    from websockets.sync.client import connect
    url = link.places(theirs.home)[0]
    base = url.rsplit("/", 1)[0]
    for u, kw in ((base + "/", {}), (base + "/wrong", {}), (url, {"origin": "https://bad.example"}), (url, {"origin": f"chrome-extension://{'a' * 32}"})):
        with pytest.raises(WebSocketException):
            connect(u, proxy=None, open_timeout=5, **kw).__enter__()
    one = CDP(url)
    one.call("Browser.getVersion")
    with pytest.raises((CDPError, WebSocketException)):      # one Aura at a time
        CDP(url).call("Browser.getVersion", timeout=5)
    one.call("Browser.getVersion")
    one.close()
    f = next(x for x in (theirs.home / "chrome").glob("*.json") if x.stem.isdigit())
    assert f.stat().st_mode & 0o77 == 0 or f.drive
    says = json.loads((theirs.home / "chrome" / f"{link.NAME}.json" if os.name == "nt" else theirs.d / "NativeMessagingHosts" / f"{link.NAME}.json").read_text(encoding="utf-8"))
    assert says["allowed_origins"] == [f"chrome-extension://{link.ID}/"]
    theirs.c.call("Browser.close")
    theirs.until(lambda: not link.places(theirs.home))        # nothing is left lying about


def test_the_number_follows_from_the_key():
    import base64
    import hashlib
    m = json.loads((link.SOURCE / "manifest.json").read_text())
    assert "".join(chr(97 + int(x, 16)) for x in hashlib.sha256(base64.b64decode(m["key"])).hexdigest()[:32]) == link.ID
    assert not m.get("host_permissions") and not m.get("content_scripts") and "externally_connectable" not in m and not {"tabs", "cookies", "history", "downloads"} & set(m["permissions"])


def test_after_an_update_of_aura_the_extension_is_the_new_one(make, theirs):
    from aura.browser import chrome as C
    f = link.folder(theirs.home) / "manifest.json"
    old = json.loads(f.read_text(encoding="utf-8"))
    f.write_text(json.dumps(old | {"version": "0.0.1"}), encoding="utf-8")
    mine = next(iter(theirs.tabs()))
    theirs.do(f"await put({mine},(await chrome.tabs.get({mine})).windowId)")
    before = link.places(theirs.home)
    a = linked(make)
    b = C.Browser(a.cfg)
    assert b._through_extension() and b.linked and link.places(theirs.home)[0] not in before
    assert json.loads(f.read_text(encoding="utf-8"))["version"] == old["version"]
    assert len(b.given) == 1                         # and the group from before is still Aura's
    b.close()


def test_it_finds_its_way_back_by_itself(make, theirs, site, person):  # noqa: F811
    """The program between them went away. The extension starts it again, and Aura waits for that instead of asking."""
    import signal
    a = linked(make)
    f = next(x for x in (theirs.home / "chrome").glob("*.json") if x.stem.isdigit())
    os.kill(int(f.stem), signal.SIGTERM)
    time.sleep(0.2)
    f.unlink(missing_ok=True)
    t = go(a, call("browser_open", url=site + "/"))
    assert "Tea shop" in t[0].text and not person.questions
    rows = _rows(a)
    assert any(r["kind"] == "note" and "waiting for the extension" in r["text"] for r in rows) and next(r for r in rows if r["kind"] == "browser")["waited"] < 5


def test_a_chrome_that_doesnt_answer_doesnt_hold_it_up(make, theirs, site, person):  # noqa: F811
    from websockets.sync.server import serve
    with serve(lambda ws: [None for _ in ws], "127.0.0.1", 0) as stuck:
        import threading
        threading.Thread(target=stuck.serve_forever, daemon=True).start()
        a, t0 = linked(make), time.monotonic()
        (theirs.home / "chrome" / "1.json").write_text(json.dumps({"port": stuck.socket.getsockname()[1], "secret": "x"}))
        t = go(a, call("browser_open", url=site + "/"))
        assert "Tea shop" in t[0].text and time.monotonic() - t0 < 15 and not person.questions
        assert any(r["kind"] == "note" and "gave no answer" in r["text"] for r in _rows(a))
        stuck.shutdown()


def test_the_setting_puts_it_there_and_takes_it_away(tmp_path, monkeypatch):
    from aura.app import setup
    shown = []
    monkeypatch.setenv("HOME", str(tmp_path / "person"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "person"))
    monkeypatch.setattr(link, "show", shown.append)
    home = tmp_path / "it's Aura"
    home.mkdir()
    (home / "config.toml").write_text("")

    class A:
        class aura:
            class cfg:
                pass
            reload = staticmethod(lambda: None)

        class window:
            push = staticmethod(lambda *a: None)
    A.aura.cfg.home = home
    assert setup.do(A, "extension", {}) == {} and shown == [link.folder(home)] and link.installed(home) and "own_chrome = true" in (home / "config.toml").read_text()
    if os.name == "posix":
        r = subprocess.run([str(home / "chrome" / "start.sh"), "someone else"], capture_output=True, text=True)
        assert r.returncode == 1 and "nothing to run here" in r.stderr
    setup.do(A, "extension", {"remove": True})
    assert not link.installed(home) and not list((tmp_path / "person").rglob("*.json")) and not link.places(home)


def test_a_new_tab_that_cant_join_the_group_isnt_left_behind(make, theirs, site):  # noqa: F811
    from aura.browser.cdp import CDPError
    a = linked(make)
    go(a, call("browser_open", url=site + "/"))
    n, run = len(theirs.tabs()), a.new_run("x")
    theirs.do("globalThis.real=chrome.tabs.group;globalThis.tries=0;chrome.tabs.group=async x=>{if(++tries<3)throw new Error('Tabs cannot be edited right now (user may be dragging a tab).');return real.call(chrome.tabs,x)}")
    a.browser.open_tab(run)                          # the person drags a tab for a moment
    assert len(theirs.tabs()) == n + 1
    theirs.do("chrome.tabs.group=async x=>{throw new Error('no')}")
    with pytest.raises(CDPError):
        a.browser.open_tab(run)
    assert len(theirs.tabs()) == n + 1
    theirs.do("chrome.tabs.group=real")
