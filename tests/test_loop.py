import json
import threading
import time

from helpers import FakeModel, call, last_results

from aura.gate import Decision
from aura.models import ModelError, Reply, Usage


def results(aura, n=-1):
    return last_results(aura.model().seen[n])


def test_does_a_file_job_and_records_it(make):
    a = make(call("write_file", path="a.txt", text="hello"), call("read_file", path="a.txt"), "Made a.txt.")
    o = a.do("make a.txt")
    assert (o.status, o.answer) == ("done", "Made a.txt.")
    assert (a.cfg.workspace / "a.txt").read_text() == "hello"
    row = a.store.get_run(o.run)
    assert row["status"] == "done" and row["steps"] == 3
    kinds = [r["kind"] for r in a.runs[o.run].trace.rows()]
    assert kinds[0] == "start" and kinds[-1] == "end" and kinds.count("tool") == 2


def test_history_is_only_added_to(make):
    a = make(call("list_files"), call("list_files"), call("list_files"), "done")
    a.do("look")
    seen = a.model().seen
    for before, after in zip(seen, seen[1:]):
        assert after[: len(before)] == before and len(after) > len(before)
    assert len(set(a.model().systems)) == 1


def test_bad_arguments_and_unknown_tools_come_back_as_errors(make):
    a = make([call("read_file"), call("nope", x=1), call("read_file", path="x", foo=1)], call("list_files", deep="true"), "done")
    a.do("go")
    r = results(a, 1)
    assert not any(x.ok for x in r)
    assert "also needs: path" in r[0].text and "no tool called" in r[1].text and "no argument 'foo'" in r[2].text
    assert results(a, 2)[0].ok                      # "true" was understood


def test_risky_step_asks_and_no_means_no(make, person):
    person.answer = Decision(False, "keep it")
    a = make(call("delete_file", path="keep.txt"), "ok")
    (a.cfg.workspace / "keep.txt").write_text("x")
    a.do("clean up")
    assert (a.cfg.workspace / "keep.txt").exists()
    assert "keep it" in results(a)[0].text and person.cards[0].risks == ["delete"] and not person.cards[0].can_remember


def test_delete_goes_to_the_trash(make):
    a = make(call("delete_file", path="old.txt"), "ok")
    (a.cfg.workspace / "old.txt").write_text("precious")
    o = a.do("delete old.txt")
    assert not (a.cfg.workspace / "old.txt").exists()
    assert [p.read_text() for p in (a.cfg.home / "trash" / o.run).iterdir()] == ["precious"]


def test_outside_the_folders_asks_and_can_be_remembered(make, person, tmp_path):
    (tmp_path / "other").mkdir()
    for n in "ab":
        (tmp_path / "other" / f"{n}.txt").write_text(n)
    person.answer = Decision(True, remember=True)
    a = make(call("read_file", path=str(tmp_path / "other/a.txt")), call("read_file", path=str(tmp_path / "other/b.txt")), "ok")
    a.do("read")
    assert len(person.cards) == 1 and person.cards[0].risks == ["read_outside"]


def test_a_link_out_of_the_workspace_counts_as_outside(make, person, tmp_path):
    a = make(call("write_file", path="link/x.txt", text="hi"), "ok")
    (tmp_path / "secret").mkdir()
    (a.cfg.workspace / "link").symlink_to(tmp_path / "secret")
    person.answer = Decision(False)
    a.do("write")
    assert person.cards and not (tmp_path / "secret/x.txt").exists()


def test_edit_needs_a_fresh_read(make):
    a = make(call("edit_file", path="f.txt", old="a", new="b"), call("read_file", path="f.txt"), call("edit_file", path="f.txt", old="one", new="two"), "ok")
    f = a.cfg.workspace / "f.txt"
    f.write_text("one\none two")
    a.do("edit")
    assert "read f.txt first" in results(a, 1)[0].text
    assert "2 times" in results(a, 3)[0].text and f.read_text() == "one\none two"


def test_going_round_in_circles_ends_the_run(make):
    a = make(*[call("read_file", path="nope")] * 20)
    o = a.do("loop")
    assert o.status == "stuck" and o.steps <= 7
    assert any("same result" in t.text for t in a.model().seen[-1])


def test_step_limit(make, person):
    person.says = "Stop here"
    a = make(*[call("write_file", path=f"{n}", text="x") for n in range(30)], max_steps=5)
    assert a.do("many").status == "stuck"


def test_out_of_steps_asks_whether_to_go_on(make, person):
    person.says = "Go on"
    a = make(call("add_tasks", titles=["Read the letters", "Write the list"]), *[call("write_file", path=f"{n}", text="x") for n in range(7)], "done", max_steps=4)
    o = a.do("many")
    assert o.status == "done" and o.steps == 10 and len(person.questions) == 2
    assert "taken 4 steps so far. 0 of 2 tasks are done. Left: Read the letters; Write the list. Go on?" in str(person.questions[0])


def test_going_on_after_the_last_step_gives_new_ones(make, person):
    person.says = "Stop here"
    a = make(*[call("write_file", path=f"{n}", text="x") for n in range(5)], "done", max_steps=3)
    o = a.do("many")
    assert o.status == "stuck" and o.steps == 3
    assert a.resume(o.run_id if hasattr(o, "run_id") else next(iter(a.runs)), "Go on where you stopped.").execute().status == "done"


def test_spending_limit_asks_once(make, person):
    person.says = "Stop here"
    a = make(lambda t: Reply("", [], "end", usage=Usage(1, 1, 0, 3.0)), "x", max_cost=1.0)
    a.model().steps = [lambda t: _paid(call("list_files")), "never"]
    assert a.do("x").status == "budget" and len(person.questions) == 1


def _paid(c):
    from aura.models import Call
    return Reply("", [Call("c1", *c)], "tools", usage=Usage(1, 1, 0, 3.0))


def test_the_person_can_speak_during_a_run(make):
    a = make(call("list_files"), lambda t: "saw: " + t[-1].text)
    run = a.new_run("go")
    run.say("use blue")
    assert "The person says: use blue" in run.execute().answer


def test_stop_then_pick_up_again(make):
    a = make(call("write_file", path="1", text="x"))
    run = a.new_run("two files")
    a.model().steps = [call("write_file", path="1", text="x"), lambda t: (run.stop(), call("write_file", path="2", text="x"))[1]]
    assert run.execute().status == "stopped"
    assert not (a.cfg.workspace / "2").exists()
    a.model().steps = [call("write_file", path="2", text="x"), "both done"]
    again = a.resume(run.id)
    assert again.execute().answer == "both done" and (a.cfg.workspace / "2").exists()


def test_a_step_cut_off_by_a_crash_is_marked_not_repeated(make):
    a = make(call("write_file", path="1", text="x"), "done")
    o = a.do("x")
    tr = a.runs[o.run].trace
    lines = tr.path.read_text().splitlines()
    cut = next(n for n, line in enumerate(lines) if json.loads(line)["kind"] == "doing")
    tr.path.write_text("\n".join(lines[: cut + 1]) + "\n" + '{"n": 99, "kind": "to')     # killed mid-write
    run = a.resume(o.run)
    r = run.turns[-1].results[0]
    assert not r.ok and "may or may not have happened" in r.text


def test_fresh_start_when_the_conversation_gets_long(make):
    a = make()
    a.cfg.off = ["keep-room"]                        # how it was before; how it is now is in test_context.py
    a.model().context = 12_000
    big = "x" * 9000
    a.model().steps = [call("write_file", path=str(n), text=big) for n in range(5)] + ["never"]
    a.model().steps = [call("write_file", path="0", text=big), call("write_file", path="1", text=big), call("write_file", path="2", text=big),
                       call("write_file", path="3", text=big), "HANDOVER: files 0 to 3 are made", "all done"]
    o = a.do("make files")
    assert o.answer == "all done"
    last = a.model().seen[-1]
    assert len(last) == 1 and last[0].text.startswith("make files") and "HANDOVER: files 0 to 3 are made" in last[0].text


def test_too_long_falls_back_to_the_record(make):
    a = make(call("write_file", path="0", text="x"), ModelError("too long", "too_long"), "ok")
    assert a.do("go").answer == "ok"
    assert "write_file" in a.model().seen[-1][0].text


def test_model_failure_is_reported_and_resumable(make):
    a = make(call("list_files"), ModelError("down", "network"))
    o = a.do("go")
    assert o.status == "failed" and "down" in o.answer
    a.model().steps = ["back"]
    assert a.resume(o.run).execute().answer == "back"


def test_checker_sends_work_back(make):
    main = FakeModel(call("write_file", path="a", text="1"), "done", call("write_file", path="b", text="2"), "both done")
    checker = FakeModel('{"done": false, "problems": ["b is missing"]}', 'sure: {"done": true, "problems": []}')
    a = make(models={"main": main, "checker": checker}, check=True)
    o = a.do("make a and b")
    assert o.ok is True and o.by == "checker" and o.answer == "both done"
    assert "b is missing" in main.seen[2][-1].text
    assert "The worker's report" in checker.seen[0][0].text


def test_unclear_check_is_unknown_not_a_pass(make):
    a = make(models={"main": FakeModel(call("write_file", path="a", text="1"), "done"), "checker": FakeModel("looks great!")}, check=True)
    assert a.do("make a").ok is None


def test_helpers_work_at_the_same_time_and_report(make):
    together = threading.Barrier(3, timeout=20)          # opens only when all three are at work at once

    def model(turns):
        first = turns[0].text
        if first.startswith("piece"):
            if len(turns) == 1:
                together.wait()
                return call("write_file", path="out.txt", text=first[:7])
            return "made " + first[:7]
        if len(turns) == 1:
            return call("start_agents", jobs=[{"name": f"h{n}", "task": f"piece {n}"} for n in range(3)])
        if len(turns) == 3:
            return call("wait_agents")
        return turns[-1].results[0].text

    a = make()
    a.model().steps = [model] * 20
    o = a.do("split")
    assert all(f"made piece {n}" in o.answer for n in range(3))
    assert len(list((a.cfg.workspace / "helpers" / o.run).glob("*/out.txt"))) == 3
    assert o.usage.input == 100 * 9


def test_task_list(make):
    a = make(call("add_tasks", titles=["one", "two"]), call("set_task", id=1, status="done", note="easy"), call("set_task", id=99, status="done"), "ok")
    a.do("plan")
    assert "[x] #1 one  (easy)" in results(a, 2)[0].text and not results(a, 3)[0].ok


def test_secrets_never_reach_the_record(make):
    a = make(call("write_file", path="k", text="sk-abcdefghijklmnopqrstuvwxyz"), "ok")
    o = a.do("x")
    assert "sk-abc" not in a.runs[o.run].trace.path.read_text()


def test_nothing_after_a_failed_ui_step_runs(make):
    from aura.tools.base import Tool, ToolError
    done = []

    def bad(run):
        raise ToolError("missed")

    a = make([call("ui_bad"), call("ui_ok"), call("list_files")], "ok")
    run = a.new_run("click")
    run.tools["ui_bad"] = Tool("ui_bad", "", {}, bad, group="ui")
    run.tools["ui_ok"] = Tool("ui_ok", "", {}, lambda run: done.append(1) or "", group="ui")
    run.execute()
    r = results(a)
    assert not done and "Skipped" in r[1].text and r[2].ok


def test_a_file_comes_as_it_is_with_no_numbers_in_front(make):
    a = make(call("read_file", path="d.csv"), call("read_file", path="d.csv", start=2, lines=1), call("read_file", path="d.csv", start=9), "ok")
    (a.cfg.workspace / "d.csv").write_text("no,sum\n1,20\n2,30\n")
    run = a.new_run("Read it")
    run.execute()
    got = [r["result"] for r in run.trace.rows() if r["kind"] == "tool"]
    assert got == ["no,sum\n1,20\n2,30", "1,20\n[Lines 2 to 2 of 3; read on with start=3]", "[There is nothing from line 9 on. The file has 3 lines]"]
