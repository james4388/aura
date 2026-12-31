"""The desktop tools on a real Windows PC or Mac: the practice app, and with AURA_TRY_APPS=1 also Notepad or TextEdit.

These open windows and move the mouse, so they only run when asked: AURA_TRY_DESKTOP=1."""

import os
import sys

import pytest
from helpers import call
from test_browser import go, ref

if os.environ.get("AURA_TRY_DESKTOP") != "1" or sys.platform not in ("win32", "darwin"):
    pytest.skip("only when asked, on Windows or a Mac", allow_module_level=True)

from aura.desktop.hands import open_desktop  # noqa: E402
from aura.lab.run import Lab  # noqa: E402
from aura.lab.standin import StandIn  # noqa: E402
from aura.learn.lessons import Knowledge  # noqa: E402


@pytest.fixture(scope="module")
def desktop():
    d = open_desktop(strict=True)
    if d.sys.problem():
        pytest.skip(d.sys.problem())
    return d


@pytest.mark.parametrize("name", ["desk-add/practice", "desk-add/trial", "desk-add/exam", "desk-remove/practice", "desk-remove/trial", "desk-remove/exam"])
def test_practice_jobs(desktop, make, name):
    lab = Lab(make(desktop=desktop), lambda j, s, k: StandIn(s, 0, 0), standin=True, limit=0)
    job = next(j for j in lab.jobs if j.name == name)
    for seed in (1, 2):
        r = lab.once(job, seed, Knowledge("none"))
        assert r.ok, (r.detail, r.broke, r.trouble)


@pytest.mark.skipif(os.environ.get("AURA_TRY_APPS") != "1", reason="only when asked")
def test_the_systems_own_text_editor(desktop, make):
    app = "Notepad" if sys.platform == "win32" else "TextEdit"
    a = make(desktop=desktop)

    def box(t):
        page = t[-1].text
        for role in ("document", "text_field"):
            if (hit := [x for x in page.splitlines() if f"] {role} " in x]):
                return ref(hit[0], role)
        raise LookupError(page)

    def new(t):                                 # TextEdit may start with a list of files instead of an empty page
        return call("desktop_look") if "] text_field " in t[-1].text or "] document " in t[-1].text else call("desktop_press", keys="ctrl+n" if sys.platform == "win32" else "cmd+n")

    t = go(a, call("desktop_open", what=app), new,
           lambda t: call("desktop_type", ref=box(t), text="Hello from Aura\nSecond line: é ü ệ 😀"), call("desktop_look"), call("desktop_picture"))
    for x in t:
        print(x.text, "\n----")
    assert "Second line: é ü ệ 😀" in t[-2].text and t[-1].images


def test_a_script_of_steps_works_an_app(desktop, make):
    """Three people put in with one script: the model is asked once, the mouse and the keyboard do the same as ever."""
    from aura.lab.run import DeskApp
    import tempfile
    from pathlib import Path
    a = make(desktop=desktop)
    a.cfg.on = ["write-steps"]
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as top:
        app = DeskApp(Path(top), {"records": [], "saved": True, "on_disk": []})
        try:
            app.wait(desktop)
            t = go(a, call("desktop_look", window="Practice desk"), call("run_steps", code="""for name, size in [("Cy", "Medium"), ("Di", "Small"), ("Eva", "Large")]:
    desktop_type(find("Name"), name)
    desktop_click(find("Size"))
    desktop_click(find(size))
    desktop_click(find("Add"))
desktop_click(find("Save"))
print(page())"""))
            print(t[-1].text)
            assert t[-1].ok and [(r["name"], r["size"]) for r in app.state()["on_disk"]] == [("Cy", "Medium"), ("Di", "Small"), ("Eva", "Large")]
        finally:
            app.close()


MOVER = """
import ctypes, ctypes.util, time
q = ctypes.CDLL(ctypes.util.find_library("ApplicationServices"))
class P(ctypes.Structure): _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]
q.CGEventCreateMouseEvent.restype = ctypes.c_void_p
q.CGEventCreateMouseEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint32, P, ctypes.c_uint32]
q.CGEventPost.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
e = q.CGEventCreateMouseEvent(None, 5, P(333, 222), 0)
if e: q.CGEventPost(0, e)
q.CGWarpMouseCursorPosition.argtypes = [P]
q.CGWarpMouseCursorPosition(P(333, 222))
time.sleep(0.3)
print("tried")
"""


@pytest.mark.skipif(sys.platform != "darwin", reason="the Mac's own wall")
def test_a_script_behind_the_wall_cant_move_the_mouse(desktop, make):
    import subprocess
    desktop.sys.ax._mouse(5, 500, 500)
    a = make(sandbox="auto")
    assert a.new_run("x").sandbox.kind == "seatbelt"
    t = go(a, call("run_python", code=MOVER))
    print(t[-1].text)
    assert desktop.sys.pointer() == (500, 500)
    subprocess.run([sys.executable, "-c", MOVER], check=True, timeout=30)      # the same script without the wall does move it
    assert desktop.sys.pointer() == (333, 222)
