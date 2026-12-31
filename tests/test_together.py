"""The task list of a session: parts that run together, parts that wait, helpers tied to their lines."""

import json
import threading
import time

from helpers import FakeModel, call


def who(turns):
    return turns[0].text.split("\n")[0]


def lines(a, run):
    return {t["id"]: t for t in a.store.tasks(run)}


def test_steps_wait_for_the_ones_before_unless_they_go_together(make):
    a = make(call("add_tasks", titles=["north", "island", "blue"], together=True), call("add_tasks", titles=["pick", "write"]),
             call("add_tasks", titles=["also this"], after=[1]), call("add_tasks", titles=["free"], after=[]), call("add_tasks", titles=["no"], after=[99]),
             *[call("set_task", id=n, status="done") for n in (1, 2, 3, 4, 5, 6, 7)], "ok")
    o = a.do("plan")
    after = {t["title"]: json.loads(t["after"]) for t in a.store.tasks(o.run)}
    assert after == {"north": [], "island": [], "blue": [], "pick": [1, 2, 3], "write": [4], "also this": [1], "free": []}
    said = [r["result"] for r in a.runs[o.run].trace.rows() if r["kind"] == "tool"]
    assert "[ ] #4 pick  (waits for #1, #2, #3)" in said[1] and "there is no task #99" in said[4]
    assert "#4 pick  (waits for #3)" in said[6] and "[ ] #4 pick\n" in said[7]


def test_helpers_run_together_then_in_order_and_hand_on_what_they_found(make):
    both, seen = threading.Barrier(2, timeout=20), []

    def model(turns):
        me = who(turns)
        if me.startswith("look up"):
            both.wait()                                     # opens only when the two are at work at once
            return {"look up north": "north costs 52", "look up island": "island costs 46"}[me]
        if me.startswith("compare"):
            seen.append(turns[0].text)
            return "island is cheapest"
        return [call("add_tasks", titles=["north", "island"], together=True), call("add_tasks", titles=["compare"]),
                call("start_agents", jobs=[{"name": "c", "task": "compare the prices", "step": 3}, {"name": "n", "task": "look up north", "step": 1}, {"name": "i", "task": "look up island", "step": 2}]),
                call("wait_agents"), "done"][len(turns) // 2]
    a = make(models={"main": FakeModel(*[model] * 12)})
    o = a.do("ferries")
    assert "#1 north: north costs 52" in seen[0] and "#2 island: island costs 46" in seen[0]
    t = lines(a, o.run)
    assert [t[n]["status"] for n in (1, 2, 3)] == ["done"] * 3 and t[3]["note"] == "island is cheapest" and t[1]["helper"] == "n"
    rows = a.runs[o.run].trace.rows()
    assert "c will begin when the steps before are done" in next(r["result"] for r in rows if r["kind"] == "tool" and r["tool"] == "start_agents")
    assert [r["name"] for r in rows if r["kind"] == "helper_done"][-1] == "c"


def test_one_failure_keeps_the_rest_and_can_be_tried_again(make):
    tries = []

    def model(turns):
        me = who(turns)
        if me == "bad piece":
            tries.append(1)
            if len(tries) == 1:
                raise RuntimeError("boom")
            return "second time fine"
        if me == "good piece":
            return "good found it"
        if me == "after both":
            return "never"
        return [call("add_tasks", titles=["good", "bad"], together=True), call("add_tasks", titles=["both"]),
                call("start_agents", jobs=[{"name": "g", "task": "good piece", "step": 1}, {"name": "b", "task": "bad piece", "step": 2}, {"name": "z", "task": "after both", "step": 3}]),
                call("wait_agents"), call("start_agents", jobs=[{"name": "b", "task": "bad piece", "step": 2}]), call("wait_agents", names=["b"]),
                call("start_agents", jobs=[{"name": "g", "task": "good piece"}]), call("set_task", id=3, status="done"), "done"][len(turns) // 2]
    a = make(models={"main": FakeModel(*[model] * 20)})
    o = a.do("x")
    said = [r["result"] for r in a.runs[o.run].trace.rows() if r["kind"] == "tool"]
    assert "good found it" in said[3] and "## b (#2): failed" in said[3] and "what the others found still counts" in said[3]
    assert "## z (#3): not started" in said[3] and "#2 bad, which didn't work out" in said[3]
    assert "second time fine" in said[5] and "already a helper called g" in said[6]
    assert lines(a, o.run)[2]["status"] == "done" and o.status == "done"


def test_a_helper_that_waits_for_the_job_itself_is_said_so_at_once(make):
    def model(turns):
        if who(turns) == "write it up":
            return "written: " + turns[0].text.split("found:\n")[1]
        return [call("add_tasks", titles=["my part", "write"]), call("start_agents", jobs=[{"name": "w", "task": "write it up", "step": 2}]), call("wait_agents", seconds=300),
                call("set_task", id=1, status="done", note="it is 7"), call("wait_agents"), "done"][len(turns) // 2]
    a = make(models={"main": FakeModel(*[model] * 9)})
    t0 = time.monotonic()
    o = a.do("x")
    said = [r["result"] for r in a.runs[o.run].trace.rows() if r["kind"] == "tool"]
    assert time.monotonic() - t0 < 20 and "It waits for #1, which no helper is doing: do that yourself" in said[2] and "written: #1 my part: it is 7" in said[4]


def test_open_lines_are_pointed_out_once(make):
    a = make(call("add_tasks", titles=["one", "two"]), call("set_task", id=1, status="done"), "All done!", call("set_task", id=2, status="done"), "Really done.")
    o = a.do("x")
    assert o.answer == "Really done." and "still has open lines" in a.runs[o.run].turns[-4].text + a.runs[o.run].turns[-3].text + a.runs[o.run].turns[-5].text
    b = make(call("add_tasks", titles=["one"]), "All done!", "Leave it.")
    assert b.do("x").answer == "Leave it."


def test_the_list_goes_on_when_more_is_asked(make):
    a = make(call("add_tasks", titles=["one"]), call("set_task", id=1, status="done"), "first done", call("set_task", id=2, status="done"), "second done")
    o = a.do("x")
    run = a.resume(o.run, "and also\nthis")
    assert run.execute().answer == "second done"
    assert [(t["title"], t["status"]) for t in a.store.tasks(o.run)] == [("one", "done"), ("and also this", "done")]
    assert any("[ ] #2 and also this" in t.text for t in run.turns)


def test_an_old_list_from_before_still_opens(tmp_path):
    import sqlite3

    from aura.store import Store, task_lines
    db = sqlite3.connect(tmp_path / "a.db")
    db.execute("CREATE TABLE tasks (id INTEGER PRIMARY KEY, parent INTEGER, run TEXT, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'todo', note TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL)")
    db.execute("INSERT INTO tasks(run,title,created,updated) VALUES('r','old',1,1)")
    db.commit()
    db.close()
    s = Store(tmp_path / "a.db")
    assert task_lines(s.tasks("r")) == "[ ] #1 old"
    s.close()


def test_what_is_needed_on_the_way_goes_under_the_task_it_is_needed_for(make):
    a = make(call("add_tasks", titles=["Sort the letters", "Write the list", "Send nothing"], job="Sort letters into a list"), call("set_task", id=1, status="done", note="| a | b |\n|---|---|\n\nSorted them by day. More text."), call("set_task", id=2, status="doing"),
             call("add_tasks", titles=["Open the sheet", "Find the free line"]), call("add_tasks", titles=["Tidy up"], later=True), call("set_task", id=4, status="done"),
             *[call("set_task", id=n, status="done") for n in (5, 2, 3, 6)], "ok")
    goal = "Please sort all the letters in my folder by day and then write a list of them in a sheet, thanks"
    o = a.do(goal)
    t = lines(a, o.run)
    assert {t[n]["title"]: t[n]["parent"] for n in t} == {"Sort the letters": None, "Write the list": None, "Send nothing": None, "Open the sheet": 2, "Find the free line": 2, "Tidy up": None}
    assert json.loads(t[5]["after"]) == [4] and t[1]["note"] == "Sorted them by day."
    row = a.store.get_run(o.run)
    assert row["title"] == "Sort letters into a list" and row["goal"] == goal


def test_a_helpers_steps_go_under_its_own_line(make):
    def model(turns):
        if who(turns) == "read nine letters":
            return [call("add_tasks", titles=["Open them", "Note the days"]), "Nine letters, three days."][len(turns) // 2 if len(turns) < 3 else 1]
        return [call("add_tasks", titles=["Read", "Write"]), call("start_agents", jobs=[{"name": "r", "task": "read nine letters", "step": 1}]), call("wait_agents"), "done"][len(turns) // 2]
    a = make(models={"main": FakeModel(*[model] * 12)})
    t = lines(a, a.do("letters").run)
    assert [t[n]["parent"] for n in t if t[n]["title"] in ("Open them", "Note the days")] == [1, 1]


def test_the_list_is_in_the_order_the_work_goes():
    from aura.store import in_order
    row = lambda n, status, parent=None, updated=0: {"id": n, "status": status, "parent": parent, "updated": updated}          # noqa: E731
    rows = [row(1, "todo"), row(2, "done", updated=9), row(3, "done", updated=5), row(4, "todo"), row(5, "doing", 4), row(6, "todo", 4), row(7, "blocked")]
    assert [r["id"] for r in in_order(rows)] == [3, 2, 7, 4, 5, 1, 6]


def test_a_long_request_gets_a_short_name(make):
    from aura.tools.base import short_title
    assert short_title('**Title: "Sort the receipts by day"**\nbla') == "Sort the receipts by day" and short_title("See https://a.example") == "" and short_title("word " * 12) == "" and short_title("") == ""
    long = "This is about my letters: can you put them in order by day and then make a table with the totals"
    a = make("done", "Letters in a table")
    a.name_jobs = True
    o = a.do(long)
    assert a.store.get_run(o.run)["title"] == "Letters in a table" and [r["role"] for r in a.runs[o.run].trace.rows() if r["kind"] == "model_call"] == ["title"]
    b = make("done", "never asked")
    b.name_jobs = True
    assert b.store.get_run(b.do("short job").run)["title"] == ""
