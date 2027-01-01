"""Work in a container: Aura's own tools over there, and a terminal benchmark around it."""

import os
import sys
import time

import pytest
from helpers import FakeModel, call

from aura.container import Container
from aura.lab import bench
from aura.lab.outside import docker as dockers
from aura.lab.outside import terminal
from aura.lab.run import Lab
from aura.tools.base import ToolError

IMAGE = "debian:bookworm-slim"


@pytest.fixture(scope="module")
def docker():
    dockers.docker.cache_clear()
    try:
        d = dockers.docker()
        if not d.has("image", IMAGE):
            d("pull", "-q", IMAGE, timeout=300)
    except RuntimeError as e:
        pytest.skip(f"no Docker to try it with: {e}")
    return d


@pytest.fixture
def box(docker):
    i = docker("run", "-d", "--init", "--label", f"{dockers.LABEL}={os.getpid()}", "-w", "/work", IMAGE, "sleep", "600")[:12]
    yield Container(docker.exe, i, "/work", "Debian")
    docker("rm", "-f", i)


def use(run, name, **a):
    r = run.tools[name].fn(run, **a)
    return getattr(r, "text", r)


def test_the_same_tools_work_in_a_container(box, make):
    aura = make()
    aura.elsewhere = box
    run = aura.new_run("x")
    assert set(run.tools) == {"run_command", "read_file", "ask_table", "write_file", "edit_file", "add_tasks", "set_task"}         # none that touches this computer
    assert use(run, "write_file", path="a b/new.txt", text="one\ntwo\n").startswith("Made /work/a b/new.txt")
    assert use(run, "run_command", command="cat 'a b/new.txt'; pwd; echo bad >&2") == "one\ntwo\n/work\nbad"
    with pytest.raises(ToolError, match="read /work/a b/new.txt first|read .*first"):
        use(aura.new_run("y"), "edit_file", path="a b/new.txt", old="one", new="1")
    assert use(run, "edit_file", path="/work/a b/../a b/new.txt", old="two", new="zwei")
    use(run, "run_command", command="chmod 750 'a b/new.txt'; echo three >> 'a b/new.txt'")
    with pytest.raises(ToolError, match="changed since you read it"):
        use(run, "edit_file", path="a b/new.txt", old="one", new="1")
    assert use(run, "read_file", path="a b/new.txt") == "one\nzwei\nthree"
    use(run, "edit_file", path="a b/new.txt", old="three", new="drei")
    assert use(run, "run_command", command="tail -1 'a b/new.txt'; stat -c %a 'a b/new.txt'") == "drei\n750"                       # still as open as it was
    assert "new.txt" in use(run, "read_file", path="a b")
    with pytest.raises(ToolError, match="there is no file /work/nothing"):
        use(run, "read_file", path="nothing")
    use(run, "run_command", command="printf 'name,n\\nx,2\\ny,5\\n' > t.csv")
    assert "7" in use(run, "ask_table", path="t.csv", sql="SELECT SUM(num(n)) FROM t1")


def test_a_command_there_can_be_cut_off_and_can_leave_something_running(box, make):
    aura = make()
    aura.elsewhere = box
    run = aura.new_run("x")
    assert use(run, "run_command", command="nohup sh -c 'sleep 1; echo up > /tmp/up' > /dev/null 2>&1 & echo started", seconds=20) == "started"
    with pytest.raises(ToolError, match="(?s)stopped after .*begun"):
        use(run, "run_command", command="echo begun; sleep 60", seconds=2)
    assert use(run, "run_command", command="cat /tmp/up") == "up"
    with pytest.raises(ToolError, match="(?s)ended with code 3.*no"):
        use(run, "run_command", command="echo no; exit 3")


def _task(folder, name, test, memory=256):
    for f, text in {"task.toml": f'[metadata]\ncategory = "made-up"\n[agent]\ntimeout_sec = 60\n[verifier]\ntimeout_sec = 60\n[environment]\ndocker_image = "{IMAGE}"\ncpus = 1\nmemory_mb = {memory}\n',
                    "instruction.md": "Write the word green in /root/color.txt.", "solution/solve.sh": "echo green > /root/color.txt", "tests/test.sh": test}.items():
        (folder / name / f).parent.mkdir(parents=True, exist_ok=True)
        (folder / name / f).write_text(text, newline="\n")


TEST = 'if [ "$(cat /root/color.txt)" = green ]; then echo "1 passed in 0.01s"; echo 1; else echo "FAILED /tests/x.py::test_color"; echo "1 failed in 0.01s"; echo 0; fi | tee /dev/stderr | tail -1 > /logs/verifier/reward.txt'


@pytest.fixture
def tasks(docker, tmp_path, monkeypatch):
    _task(tmp_path, "good", TEST)
    _task(tmp_path, "no-net", "echo > /etc/resolv.conf; echo 'could not resolve host'; echo 0 > /logs/verifier/reward.txt")
    _task(tmp_path, "huge", TEST, memory=10**9)
    monkeypatch.setattr(terminal, "folder", lambda cfg: tmp_path)
    monkeypatch.setattr(terminal, "ALL", 3)
    monkeypatch.setattr(terminal.time, "sleep", lambda s, real=time.sleep: real(min(s, 0.1)))
    monkeypatch.setattr(docker, "arm", False)
    return tmp_path


def test_a_terminal_task_is_done_scored_and_cleared_away(docker, tasks, make):
    foreign = docker("run", "-d", IMAGE, "sleep", "300")[:12]
    left = docker("run", "-d", "--label", f"{dockers.LABEL}=99999999", IMAGE, "sleep", "300")[:12]           # from a run that was cut off
    try:
        said, seen = [], []
        jobs = {j.family.removeprefix("terminal-"): j for j in terminal.jobs(make().cfg, said.append)}
        assert set(jobs) == {"good", "no-net"} and "huge: it needs" in said[0]
        there = docker("ps", "-q").split()
        assert foreign in there and left not in there
        answers = iter([[call("run_command", command="cat /tests/* ; echo green > ~/color.txt")], "Done.", [call("run_command", command="echo red > ~/color.txt")], "Done.", "Done."])

        def says(*a):
            seen.append(a)
            return next(answers)
        lab = Lab(make(), lambda j, s, k: FakeModel(says), model_name="m", limit=0, say=said.append)
        lab.look = False
        runs = bench.model(lab, [jobs["good"]], 1, "t@1", "outside")
        assert [(r.ok, r.detail) for r in runs] == [(True, "")]
        runs = bench.model(lab, [jobs["good"]], 1, "t@2", "outside")
        assert [(r.ok, r.detail) for r in runs] == [(False, "its tests didn't pass: test_color")]
        assert not bench.model(lab, [jobs["no-net"]], 1, "t@3", "outside") and any("its tests never began" in x for x in said)
        assert docker("ps", "-q").split() == [foreign] or foreign in docker("ps", "-q").split()
        assert not docker("ps", "-aq", "--filter", f"label={dockers.LABEL}={os.getpid()}") and docker.has("image", IMAGE)        # an image that was there before stays
        assert "Terminal-Bench 2.1: right in 0 of 1" in bench.outside(lab, runs, 3, "terminal")
    finally:
        docker("rm", "-f", foreign)


def test_the_tasks_are_tried_without_a_model(tasks, make):
    got = terminal.sound(make().cfg, lambda s: None, lambda n: n != "huge")
    assert got["good"] == ("its tests didn't pass: test_color", "") and got["no-net"][1].startswith(terminal.NO)


@pytest.mark.skipif(sys.platform == "win32", reason="made-up programs are shell scripts")
@pytest.mark.parametrize("have,says", [({}, "There is no docker command"), ({"docker": "exit 1"}, "doesn't answer"), ({"nerdctl": "exit 0"}, "set to containerd"), ({"docker": "exit 1", "nerdctl": "exit 0"}, "set to containerd"),
                                       ({"docker": """echo '{"ServerVersion":"1","OSType":"windows"}'"""}, "Windows containers"), ({"docker": """echo '{"ServerVersion":"1","OSType":"linux","NCPU":4,"MemTotal":6000000000,"Architecture":"aarch64"}'"""}, "")])
def test_what_is_missing_is_said_plainly(have, says, tmp_path, monkeypatch):
    for n, body in have.items():
        (tmp_path / n).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / n).chmod(0o755)
    monkeypatch.setattr(dockers, "find", lambda n: str(tmp_path / n) if n in have else "")
    dockers.docker.cache_clear()
    try:
        if says:
            with pytest.raises(RuntimeError, match=says):
                dockers.docker()
        else:
            d = dockers.docker()
            assert d.arm and d.memory == 5722 and d.cpus == 4
            assert terminal.left_out("x", {"environment": {"memory_mb": 8192}}, d) == "it needs 8 GB of memory and Docker here has 5.6"
    finally:
        dockers.docker.cache_clear()
