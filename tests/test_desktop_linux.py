"""The desktop tools on a real window: a GTK app on a virtual X screen. Skipped where those aren't installed."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from helpers import call, last_results
from test_browser import go, ref

from aura.gate import Decision

needs = ("Xvfb", "dbus-daemon", "openbox", "xdotool")
if any(not shutil.which(n) for n in needs):
    pytest.skip("needs " + ", ".join(needs), allow_module_level=True)
pytest.importorskip("gi")
APP = Path(__file__).parents[1] / "src/aura/lab/practice_app/linux.py"


@pytest.fixture(scope="module")
def screen():
    n = 90 + os.getpid() % 400
    procs = [subprocess.Popen(["Xvfb", f":{n}", "-screen", "0", "1280x900x24", "-nolisten", "tcp"], stderr=subprocess.DEVNULL)]
    os.environ["DISPLAY"] = f":{n}"
    bus = subprocess.Popen(["dbus-daemon", "--session", "--print-address", "--nofork"], stdout=subprocess.PIPE, text=True)
    os.environ["DBUS_SESSION_BUS_ADDRESS"] = bus.stdout.readline().strip()
    procs.append(bus)
    time.sleep(0.4)
    procs.append(subprocess.Popen(["openbox"], stderr=subprocess.DEVNULL))
    time.sleep(0.4)
    from aura.desktop.hands import Desktop
    from aura.desktop.linux import Linux
    d = Desktop(Linux())
    d.display = os.environ["DISPLAY"]
    yield d
    for p in reversed(procs):
        p.terminate()


@pytest.fixture
def desk(screen, tmp_path):
    f = tmp_path / "state.json"
    f.write_text(json.dumps({"records": [{"name": "Ann", "size": "Small"}, {"name": "Bob", "size": "Large"}], "saved": True}))
    p = subprocess.Popen([sys.executable, str(APP), str(f)])
    end = time.monotonic() + 6
    while not any(w.title == "Practice desk" for w in screen.windows()) and time.monotonic() < end:
        time.sleep(0.1)
    screen._mouse = None
    yield screen, lambda: json.loads(f.read_text())
    p.kill()
    p.wait()
    while any(w.title == "Practice desk" for w in screen.windows()):
        time.sleep(0.05)


def test_reads_the_window(desk, make):
    t = go(make(desktop=desk[0]), call("desktop_look", window="practice"), call("desktop_windows"))[0].text
    print(t)
    for want in ('text_field "Name"', 'combobox "Size"', 'checkbox "Urgent"', "(off)", 'button "Save"', "Ann, Small", "Ready", "secret: the person fills this in", 'menu_item "File"', '"Notes"'):
        assert want in t, want


def test_fill_in_and_add(desk, make):
    d, state = desk
    t = go(make(desktop=d), call("desktop_look"),
           lambda t: call("desktop_type", ref=ref(t[0].text, '"Name"'), text="Chloé Trịnh"),
           lambda t: call("desktop_type", ref=ref(t[0].text, '"Notes"'), text="two\nlines"),
           lambda t: call("desktop_click", ref=ref(t[0].text, '"Size"')),
           lambda t: call("desktop_look"),
           lambda t: call("desktop_click", ref=ref(t[4].text, '"Medium"')),
           lambda t: call("desktop_click", ref=ref(t[0].text, '"Urgent"')),
           lambda t: call("desktop_click", ref=ref(t[0].text, '"Add"')))
    print("\n----\n".join(x.text for x in t))
    assert state()["records"][-1] == {"name": "Chloé Trịnh", "email": "", "size": "Medium", "urgent": True, "notes": "two\nlines"}
    assert "Added Chloé Trịnh" in t[-1].text


def test_delete_dialog_asks_and_no_is_no(desk, make, person):
    d, state = desk
    person.approve = lambda c: (person.cards.append(c), Decision("OK" not in c.summary))[1]
    t = go(make(desktop=d), call("desktop_look"), lambda t: call("desktop_click", ref=ref(t[0].text, '"Bob, Large"')),
           lambda t: call("desktop_click", ref=ref(t[0].text, '"Remove"')), lambda t: call("desktop_click", ref=ref(t[2].text, '"OK"')))
    print("\n----\n".join(x.text for x in t), person.cards)
    assert not t[-1].ok and len(state()["records"]) == 2 and person.cards[-1].risks == ["delete"]


def test_delete_dialog_yes(desk, make, person):
    d, state = desk
    go(make(desktop=d), call("desktop_look"), lambda t: call("desktop_click", ref=ref(t[0].text, '"Bob, Large"')),
       lambda t: call("desktop_click", ref=ref(t[0].text, '"Remove"')), lambda t: call("desktop_click", ref=ref(t[2].text, '"OK"')))
    assert [r["name"] for r in state()["records"]] == ["Ann"]


def test_menu(desk, make):
    d, state = desk
    t = go(make(desktop=d), call("desktop_look"), lambda t: call("desktop_click", ref=ref(t[0].text, '"File"')), call("desktop_look"),
           lambda t: call("desktop_click", ref=ref(t[2].text, '"Export list"')))
    print("\n----\n".join(x.text for x in t))
    assert "Exported" in t[-1].text


def test_password_refused_and_stale_ref_refused(desk, make):
    d, _ = desk
    t = go(make(desktop=d), call("desktop_look"), lambda t: call("desktop_type", ref=ref(t[0].text, '"Password"'), text="x"),
           lambda t: call("desktop_click", ref="d99999"))
    assert "never type" in t[1].text and "no control" in t[2].text


def test_picture_and_click_by_place(desk, make, person):
    d, state = desk
    a = make(desktop=d)

    def press(t):
        w = next(w for w in d.windows() if w.title == "Practice desk")
        n = next(n for n in d.sys.tree(w.window_id).walk() if n.name == "Press me")
        area, k = d.views[a.runs[max(a.runs)].id].picture
        x, y = n.bounds.center
        return call("desktop_click_at", x=round((x - area.x) * k), y=round((y - area.y) * k))

    t = go(a, call("desktop_look"), call("desktop_picture"), press)
    print(t[-1].text)
    assert t[1].images[0].data[:2] == b"\xff\xd8" and state()["pressed"] == 1 and person.cards[0].risks == ["blind_click"]


def test_keys_and_mouse_corner_stop(desk, make):
    d, state = desk
    a = make(desktop=d)
    t = go(a, call("desktop_look"), lambda t: call("desktop_type", ref=ref(t[0].text, '"Name"'), text="Zed"), call("desktop_press", keys="ctrl+a"), call("desktop_press", keys="Backspace"), call("desktop_look"))
    assert 'text_field "Name"' in t[-1].text and "Zed" not in t[-1].text
    a.model().steps = [call("desktop_look"), lambda turns: (d.sys._x("mousemove", 0, 0), call("desktop_press", keys="Tab"))[1], "end"]
    d._mouse = (300, 300)
    assert a.do("x").status == "stopped"


def test_find_again(desk, make):
    d, _ = desk
    a = make(desktop=d)
    r = a.new_run("x")
    text = d.look(r)
    w, n, root, s = d.control(r, ref(text, '"Bob, Large"'))
    target = d.target(w, root, n, s)
    assert d.seen[d.find_again(a.new_run("y"), target)].name == "Bob, Large"


def test_practice_jobs_on_the_desktop(screen, make, monkeypatch):
    from aura.lab.run import Lab
    from aura.lab.standin import StandIn
    from aura.learn.lessons import Knowledge
    screen._mouse = None
    monkeypatch.setenv("DISPLAY", screen.display)
    a = make(desktop=screen)
    lab = Lab(a, lambda j, s, k: StandIn(s, 0, 0), standin=True, limit=0)
    todo = [j for j in lab.jobs if j.kind == "desktop"]
    assert len(todo) == 6
    for j in todo:
        r = lab.once(j, 3, Knowledge("none"))
        assert r.ok, (j.name, r)


def test_a_form_for_each_person_with_and_without_filling_it_in_at_once(screen, make, monkeypatch):
    from aura.lab.run import Lab
    from aura.lab.standin import StandIn
    screen._mouse = None
    monkeypatch.setenv("DISPLAY", screen.display)
    lab = Lab(make(desktop=screen), lambda j, s, k: StandIn(f"{j.name}/{s}", 0, 0), model_name="stand-in", standin=True, limit=0, workers=1)
    job = lab.fitting("change:together")[0][0]
    assert lab.tools_alone(job, 1).ok
    from aura.learn.lessons import Knowledge
    at_once, one_by_one = (lab.once(job, 1, Knowledge("none"), off=off) for off in (frozenset(), frozenset({"together"})))
    print(at_once, one_by_one, sep="\n")
    assert at_once.ok and one_by_one.ok and at_once.steps * 2 < one_by_one.steps and at_once.seconds < one_by_one.seconds


def test_never_works_its_own_window(desk, make):
    from aura.desktop.model import WindowInfo
    from aura.tools.base import ToolError
    with pytest.raises(ToolError):
        desk[0]._guard(WindowInfo("1", "Aura · approve", "Chrome"))
    _ = last_results


def test_a_script_adds_three_people_and_a_no_ends_it(desk, make, person):
    d, state = desk
    a = make(desktop=d)
    a.cfg.on = ["write-steps"]
    person.approve = lambda c: (person.cards.append(c), Decision("OK" not in c.summary))[1]
    t = go(a, call("desktop_look"), call("run_steps", code="""for name, size in [("Cy", "Medium"), ("Di", "Small"), ("Eva", "Large")]:
    desktop_type(find("Name"), name)
    desktop_click(find("Size"))
    desktop_click(find(size))
    desktop_click(find("Add"))
desktop_click(find("Save"))
print("Not saved" in page())"""), call("run_steps", code="""desktop_click(find("Bob, Large"))
desktop_click(find("Remove"))
desktop_click(find("OK"))
desktop_click(find("Save"))"""))
    print("\n----\n".join(x.text for x in t))
    assert [(r["name"], r["size"]) for r in state()["on_disk"]] == [("Ann", "Small"), ("Bob", "Large"), ("Cy", "Medium"), ("Di", "Small"), ("Eva", "Large")]
    assert not t[-1].ok and "did not approve" in t[-1].text and len(state()["records"]) == 5


def test_a_form_with_a_list_in_one_step(desk, make):
    d, state = desk
    form = lambda t, name, size: call("desktop_fill", fields=[{"ref": ref(t[0].text, '"Name"'), "text": name}, {"ref": ref(t[0].text, '"Size"'), "text": size}], click=ref(t[0].text, 'button "Add"'))          # noqa: E731
    t = go(make(desktop=d), call("desktop_look"), lambda t: form(t, "Cy", "Medium"), lambda t: form(t, "Di", "Small"), lambda t: form(t, "Eva", "Enormous"), lambda t: form(t, "Eva", "Large"),
           lambda t: call("desktop_click", ref=ref(t[0].text, '"Save"')))
    print("\n----\n".join(x.text for x in t))
    assert [x.ok for x in t] == [True, True, True, False, True, True] and '"Medium"' in t[3].text and "Nothing was clicked" in t[3].text
    assert [(r["name"], r["size"]) for r in state()["on_disk"]] == [("Ann", "Small"), ("Bob", "Large"), ("Cy", "Medium"), ("Di", "Small"), ("Eva", "Large")]
