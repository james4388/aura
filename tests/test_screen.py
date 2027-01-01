"""A whole desktop in a container, worked with Aura's own desktop tools. Needs Docker and a few minutes to build it the first time, so it runs only when AURA_TEST_DESKTOP is set."""

import os
import re
import threading
import time
from pathlib import Path

import pytest
from helpers import FakeModel, call

from aura.desktop.model import Action, Bounds, Role
from aura.lab import bench
from aura.lab.outside import docker as dockers
from aura.lab.outside import osworld, screen
from aura.lab.outside.remote import Remote
from aura.lab.run import Lab
from aura.lab.show import Show

TASKS = [("os-11111111", {"instruction": "Make a folder called Plans on the Desktop.", "config": [{"type": "execute", "parameters": {"command": "echo before; mkdir ~/Desktop/Old", "shell": True, "stdout": "said.txt"}}],
                          "evaluator": {"func": "exact_match", "result": {"type": "vm_command_line", "command": "ls ~/Desktop", "shell": True}, "expected": {"type": "rule", "rules": {"expected": "Old\nPlans\n"}}}}),
         ("os-22222222", {"instruction": "Impossible.", "evaluator": {"func": "infeasible"}})]


@pytest.fixture(scope="module")
def docker():
    if not os.environ.get("AURA_TEST_DESKTOP"):
        pytest.skip("AURA_TEST_DESKTOP isn't set")
    dockers.docker.cache_clear()
    d = dockers.docker()
    d.tidy()
    away = screen.ready(d, print)
    yield d
    away()
    d.tidy()


@pytest.fixture
def made_up(monkeypatch):
    def compare(cfg, d, folder):
        e = d["evaluator"]
        return float(e["result"]["_text"] == e["expected"]["rules"]["expected"]), ""
    monkeypatch.setattr(screen, "_tasks", lambda cfg: TASKS)
    monkeypatch.setattr(osworld, "compare", compare)


def ref(turns, what):
    text = "\n".join(r.text for t in turns for r in t.results)
    return re.findall(r"\[(d\d+)\][^\n]*" + what, text)[-1]


def test_a_task_on_the_desktop_is_done_scored_and_can_be_watched(docker, made_up, make):
    jobs = screen.jobs(make().cfg)
    assert [j.family for j in jobs] == ["desktop-os-11111111"]
    seen = []
    steps = [[call("desktop_open", what="Terminal"), call("desktop_wait", text="user@ubuntu:~$"), call("desktop_look")],
             lambda turns: [call("desktop_type", ref=ref(turns, '"Terminal".*holds'), text="mkdir Desktop/Plans", enter=True)],
             lambda turns: (seen.append(next(iter(lab.show.live.values())).pics), time.sleep(2), [call("desktop_look", window="Desktop")])[2],
             lambda turns: (seen.append(turns[-1].results[0].text), time.sleep(1), "Done.")[2]]
    lab = Lab(make(), lambda j, s, k: FakeModel(*steps), model_name="m", limit=0)
    lab.look = False
    lab.show = Show("x")
    runs = bench.model(lab, jobs, 1, "d@1", "outside")
    assert [(r.ok, r.detail) for r in runs] == [(True, "")], runs[0].trouble
    assert "Plans" in seen[1]                                    # its own tools see what came of it
    assert lab.show.pictures and lab.show.past[0]["kind"] == "browser"
    assert "the system 1 of 1" in bench.outside(lab, runs, 1, "desktop")
    assert not docker("ps", "-aq", "--filter", f"label={dockers.LABEL}={os.getpid()}")
    got = screen.sound(make().cfg, lambda s: None)
    assert got == {"os-11111111": ("OSWorld's code gives it 0 of 1", "")}


def test_the_hands_reach_into_the_container(docker):
    c = screen.Computer(docker)
    try:
        c.put(Path(__file__), "/home/user/Documents/a letter.txt")
        assert c.run(["stat", "-c", "%U", "/home/user/Documents/a letter.txt"])[1] == "user\n"
        s = c.screen
        with pytest.raises(KeyError):
            s.tree("1.1")
        with pytest.raises(RuntimeError, match="no app called"):
            s.open_app("Nothing like this")
        s.open_app("Text Editor")
        end = time.monotonic() + 20
        while not (w := next((w for w in s.windows() if w.app == "gedit" and w.focused), None)) and time.monotonic() < end:
            time.sleep(0.3)
        box = next(n for n in s.tree(w.window_id).walk() if Action.SET_VALUE in n.actions and n.bounds and n.bounds.height > 100)
        s.click(*box.bounds.center)
        s.type("Grüße aus Đà Nẵng, 42")
        s.press(["ctrl"], "a")
        time.sleep(0.5)
        assert "Grüße aus Đà Nẵng, 42" in [n.value for n in s.tree(w.window_id).walk() if n.value]
        im, area = s.grab(Bounds(10, 10, 300, 200))
        assert im.size == (300, 200) and area.x == 10
        assert any(n.role is Role.BUTTON for n in s.tree(w.window_id).walk())
        s._p.kill()
        s._p.wait()                                         # the other end went away: it starts again by itself
        assert s.pointer()
        dead = threading.Thread(target=docker, args=("rm", "-f", c.id))
        dead.start()
        dead.join()
        with pytest.raises(RuntimeError, match="didn't answer"):
            s.windows()
    finally:
        c.close()


def test_what_is_left_out_says_why():
    assert "on purpose" in screen.left_out(*TASKS[1]) and not screen.left_out(*TASKS[0])
    assert "sound" in screen.left_out("impress-c59742c0", TASKS[0][1]) and isinstance(Remote("docker", "x").argv, list)


def test_office_apps_are_read_and_worked(docker, make, tmp_path):
    """A sheet is a million rows deep, and a paragraph has its words in no name: Aura must see what a person sees, and land where it clicks."""
    import docx
    import openpyxl
    wb = openpyxl.Workbook()
    for row in (["Shop", "May", "June"], ["Harbor", 1200, 1350], ["Hill", 900, 870]):
        wb.active.append(row)
    wb.save(tmp_path / "Shops.xlsx")
    d = docx.Document()
    d.add_paragraph("The garden opens in May.")
    d.save(tmp_path / "Letter.docx")
    c = screen.Computer(docker)
    try:
        aura = make()
        aura._desktop, aura.elsewhere = screen.Desktop(c.screen), c.box
        run = aura.new_run("x")

        def use(tool, **a):
            r = run.tools[tool].fn(run, **a)
            return getattr(r, "text", r)

        def at(what):
            return re.findall(r"\[(d\d+)\][^\n]*?" + what, use("desktop_look"))[-1]
        c.put(tmp_path / "Shops.xlsx", "Shops.xlsx")
        c.open("/home/user/Shops.xlsx")
        seen = use("desktop_look")
        assert 'cell "A3" = "Hill"' in seen and 'cell "D4"' in seen and 'cell "E1"' not in seen and "Email Document" not in seen
        assert '"D1" now reads "Total"' in use("desktop_type", ref=at('cell "D1"'), text="Total", enter=True)
        said = use("desktop_fill", fields=[{"ref": at('cell "D2"'), "text": "=SUM(B2:C2)"}, {"ref": at('cell "D3"'), "text": "=SUM(B3:C3)"}])
        assert '"D2" now reads "2550"' in said and '"D3" now reads "1770"' in said and "not quite" not in said
        use("desktop_press", keys="Ctrl+S")
        time.sleep(1.5)
        (tmp_path / "back.xlsx").write_bytes(c.box.sh("cat /home/user/Shops.xlsx"))
        assert [r[3] for r in openpyxl.load_workbook(tmp_path / "back.xlsx").active.values] == ["Total", "=SUM(B2:C2)", "=SUM(B3:C3)"]
        c.put(tmp_path / "Letter.docx", "Letter.docx")
        c.open("/home/user/Letter.docx")
        assert "in June" in use("desktop_type", ref=at("opens in May"), text="The garden opens in June.")
    finally:
        c.close()


def test_libreoffice_saves_a_finished_file(docker, tmp_path):
    import openpyxl

    from aura.lab.outside import office
    had = docker("image", "ls", "-q")
    o, away = office.ready(print)
    try:
        wb = openpyxl.Workbook()
        wb.active["A1"], wb.active["A2"] = 2, "=A1*21"
        wb.save(tmp_path / "my sums.xlsx")
        o.save(tmp_path / "my sums.xlsx")
        assert openpyxl.load_workbook(tmp_path / "my sums.xlsx", data_only=True).active["A2"].value == 42
        (tmp_path / "odd.pptx").write_bytes(b"this is no deck")
        with pytest.raises(RuntimeError):
            o.save(tmp_path / "odd.pptx")
    finally:
        away()
    assert not docker("ps", "-aq", "--filter", f"label={dockers.LABEL}={os.getpid()}") and sorted(docker("image", "ls", "-q")) == sorted(had)
