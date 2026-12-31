"""Every test of the browser tools once more, this time in the tab group of a person's Chrome."""

import pytest
import test_browser as B
from test_browser import *  # noqa: F401,F403
from test_browser import site  # noqa: F401
from test_extension import FULL, Theirs

pytestmark = [pytest.mark.skipif(not FULL, reason="no Chrome here that takes an extension"), pytest.mark.xdist_group("extension")]


@pytest.fixture
def web(make, tmp_path, monkeypatch, request):
    monkeypatch.setattr(B, "chrome_path", lambda: FULL)
    all_ = []

    def build(*steps, **kw):
        a = make(*steps, browser={"path": FULL, "allow_local": True, **kw.pop("browser", {})}, **kw)
        a.cfg.own_chrome = True
        all_.append(Theirs(tmp_path / f"their profile {len(all_)}", a.cfg.home, "about:blank", *a.cfg.browser.get("args", [])))
        all_[-1].do("for (const m of ['Page.crash', 'Emulation.setCPUThrottlingRate']) MAY.add(m)")      # the tests make trouble with these
        return a
    yield build
    for t in all_:
        t.p.kill()
        t.p.wait()
