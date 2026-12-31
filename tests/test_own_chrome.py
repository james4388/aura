"""Aura as a guest in the Chrome the person already uses. Here that is a Chromium of the test's own, with a page of "theirs" open in it."""

import json
import subprocess
import time

import pytest
from helpers import FakePerson, call
from test_browser import _rows, chrome_path, go, ref, site  # noqa: F401

from aura.browser import chrome as C
from aura.browser.cdp import CDP

import httpx2


@pytest.fixture
def theirs(tmp_path, site):  # noqa: F811
    if not chrome_path():
        pytest.skip("no Chrome here")
    d = tmp_path / "their profile"
    p = subprocess.Popen([chrome_path(), "--headless=new", "--no-sandbox", "--disable-gpu", "--remote-debugging-port=0", f"--user-data-dir={d}", "--no-first-run", site + "/two"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    end = time.monotonic() + 30
    while not C._port_of(str(d)) and time.monotonic() < end:
        time.sleep(0.05)
    port = C._port_of(str(d)).split(":")[2].split("/")[0]

    def tabs():
        return [t["url"] for t in httpx2.get(f"http://127.0.0.1:{port}/json/list", trust_env=False).json() if t["type"] == "page"]
    while not any(u.endswith("/two") for u in tabs()) and time.monotonic() < end:
        time.sleep(0.05)
    yield d, tabs, p
    p.kill()
    p.wait()


def guest(make, d, **kw):
    a = make(browser={"allow_local": True, "profile": str(d), "throwaway": True, "path": chrome_path()}, **kw)
    a.cfg.own_chrome = True
    return a


def test_it_works_in_a_tab_of_its_own_and_leaves_theirs_alone(make, theirs, site):  # noqa: F811
    d, tabs, chrome = theirs
    a = guest(make, d)
    before = tabs()
    t = go(a, call("browser_open", url=site + "/"), lambda t: call("browser_click", ref=ref(t[0].text, '"More info"')), call("browser_tabs"))
    assert "Tea shop" in t[0].text and "opened!" in t[1].text and "/two" not in t[2].text       # it doesn't even see theirs
    now = tabs()
    assert len(now) == len(before) + 1 and all(now.count(u) >= before.count(u) for u in before)
    assert any(u.endswith("/") for u in now)         # the job is over, and its page is still there for the person
    b = a.browser
    assert b.own and b.pid == chrome.pid and b._proc is None
    a.close()
    assert chrome.poll() is None and len(tabs()) == len(now)       # neither their Chrome nor the page is closed
    assert next(r for r in _rows(a) if r["kind"] == "browser")["own_window"] is False
    assert "Chrome this person uses themselves" in a.model().systems[-1]


def test_their_downloads_stay_where_they_go(make, theirs, site, monkeypatch):  # noqa: F811
    asked = []
    real = CDP.call
    monkeypatch.setattr(CDP, "call", lambda self, m, *a, **k: (asked.append(m), real(self, m, *a, **k))[1])
    go(guest(make, theirs[0]), call("browser_open", url=site + "/"))
    assert "Target.createTarget" in asked and not [m for m in asked if m.startswith(("Browser.setDownload", "Browser.close", "Storage.", "Network.getCookies", "Network.getAllCookies"))]


def test_when_chrome_isnt_open_for_it_the_person_decides(make, person, tmp_path, site):  # noqa: F811
    if not chrome_path():
        pytest.skip("no Chrome here")
    a = guest(make, tmp_path / "nothing here")
    person.says = "Use Aura's own window"
    a.browser.set["path"] = chrome_path()
    a.browser.set["args"] = ["--headless=new"]
    t = go(a, call("browser_open", url=site + "/"), call("browser_look"))
    q, options = person.questions[0]
    assert len(person.questions) == 1 and "chrome://inspect/#remote-debugging" in q and options == ["Try again", "Use Aura's own window"]
    assert "Tea shop" in t[0].text and not a.browser.own and a.browser._proc is not None
    a.close()
    b = guest(make, tmp_path / "nothing here")
    person.says = ""                                 # nobody is there: it never helps itself to another way in
    t = go(b, call("browser_open", url=site + "/"))
    assert not t[0].ok and "didn't say to use Aura's own window" in t[0].text and b.browser._proc is None


def test_a_no_in_chrome_is_a_no(make, person, theirs, site, monkeypatch):  # noqa: F811
    from websockets.exceptions import InvalidHandshake

    def refuse(self, url, wait=15):
        raise InvalidHandshake("403")
    monkeypatch.setattr(CDP, "__init__", refuse)
    says = iter(["Try again", ""])
    person.says = lambda q: next(says)
    t = go(guest(make, theirs[0]), call("browser_open", url=site + "/"))
    assert not t[0].ok and len(person.questions) == 2 and "press Allow" in person.questions[0][0]




def test_it_is_off_until_the_person_switches_it_on(tmp_path):
    from aura.config import Config, set_top
    (tmp_path / "config.toml").write_text('workspace = "w"\n\n[roles]\nmain = "x"\n')
    assert not Config.load(tmp_path).own_chrome
    set_top(tmp_path, "own_chrome", True)
    assert Config.load(tmp_path).own_chrome


def test_letting_a_program_in_is_for_the_person():
    from aura.gate import OPENS_BROWSER, SIGN_IN, Gate, Theirs, button_risks
    says = "Allow remote debugging? An external app wants full control over this Chrome session"
    assert button_risks("Allow", says, modal=True, app="Google Chrome") == {OPENS_BROWSER}
    assert button_risks("Allow remote debugging for this browser instance", role="checkbox") == {OPENS_BROWSER}
    assert not button_risks("Cancel", says, modal=True)
    with pytest.raises(Theirs):
        Gate(FakePerson()).check("r", "app_click", "click Allow", {OPENS_BROWSER})
    assert button_risks("Allow", "Allow Notes to use the camera?", modal=True) == {SIGN_IN} == button_risks("Always allow")
    assert not button_risks("Allow all", "We use cookies") and not button_risks("Allowance") and not button_risks("Learn about remote debugging", role="link")
