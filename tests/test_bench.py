"""The tools alone, whose fault a failure was, what is measured, the spending limit, and the comparison."""

import json
import sqlite3
import threading
import time

import pytest
from helpers import FakeModel, call
from test_browser import chrome_path

from aura.lab import bench, compare
from aura.lab.blame import admits, blame
from aura.lab.jobs import built_in
from aura.lab.run import Lab
from aura.lab.standin import StandIn
from aura.learn.lessons import Knowledge
from aura.models import ModelError, Reply, Usage
from aura.models.meter import Meter, Metered
from aura.store import Store

WEB = pytest.mark.skipif(not chrome_path(), reason="no Chrome here")
NONE = Knowledge("none")


def job(lab, name):
    return next(j for j in lab.jobs if j.name == name)


# ---- stage 1 ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("family", ["ledger", "sort-files", "settings", *(pytest.param(f, marks=WEB) for f in ("basket", "basket-fix", "tickets", "rooms", "look-up"))])
def test_the_tools_alone_do_every_job(make, family):
    lab = Lab(make(browser={"path": chrome_path()}), limit=0)
    for j in [j for j in lab.jobs if j.family == family]:
        for seed in (1, 2):
            r = lab.tools_alone(j, seed)
            assert r.ok, (j.name, r.detail, r.evidence)          # this also checks that the tools show every clue


def test_no_job_is_without_a_tools_only_check():
    assert {j.family for j in built_in()} == {"ledger", "sort-files", "settings", "basket", "basket-fix", "tickets", "rooms", "look-up", "desk-add", "desk-remove"}
    assert all(j.build.__doc__ for j in built_in())


def test_a_job_with_a_broken_tool_never_reaches_a_model(make, monkeypatch):
    from aura.tools import files
    said = []
    a = make("never asked")
    tool = next(t for t in files.TOOLS if t.name == "edit_file")

    def broken(*_, **__):
        raise RuntimeError("disk on fire")
    monkeypatch.setattr(tool, "fn", broken)
    lab = Lab(a, limit=0, say=said.append)
    ledger, settings = job(lab, "ledger/practice"), job(lab, "settings/practice")
    got = bench.tools(lab, [ledger, settings], 3)
    assert all(r.ok for r in got["ledger/practice"]) and not any(r.ok for r in got["settings/practice"])
    assert got["settings/practice"][0].blame == "tool" and any("TOOL FAULT" in x and "disk on fire" in x for x in said)
    assert lab.sound([ledger, settings]) == [ledger] and not a.model().seen
    assert a.store.one("SELECT COUNT(*) n FROM lab_runs WHERE side='tools'")["n"] == 6


# ---- whose fault ------------------------------------------------------------------------------------


def one(make, steps, name="ledger/practice", **kw):
    a = make(*steps, **kw)
    lab = Lab(a, limit=0)
    return lab.once(job(lab, name), 1, NONE), lab, a


LOOK = [call("read_file", path="notes.txt"), call("read_file", path="ledger.csv")]


def test_the_model_is_blamed_when_it_saw_everything(make):
    r, lab, a = one(make, [*LOOK, call("write_file", path="total.txt", text="1.00"), "The total is in total.txt."])
    assert not r.ok and r.blame == "model" and "voided" in r.evidence[0] and "said the job was done" in r.evidence[-1]
    assert r.data["false_done"] and not r.data["gave_up"] and r.data["tools_steps"] == 4 and r.steps == 4
    assert (a.cfg.home / "lab" / r.data["record"]).exists()


def test_nobody_is_blamed_without_evidence(make):
    r, *_ = one(make, [LOOK[1], call("write_file", path="total.txt", text="1.00"), "Done."])
    assert r.blame == "unclear" and "never saw 'voided'" in r.evidence[0] and r.place == "ledger: never saw 'voided'"


def test_a_tool_that_breaks_during_the_run_is_blamed(make, monkeypatch):
    from aura.tools import files
    tool = next(t for t in files.TOOLS if t.name == "write_file")
    real, broke = tool.fn, []

    def once_broken(run, **kw):
        if run.model.name == "fake":
            broke.append(1)
            raise OSError("no space")
        return real(run, **kw)
    monkeypatch.setattr(tool, "fn", once_broken)
    r, *_ = one(make, [*LOOK, call("write_file", path="total.txt", text="1.00"), "I couldn't write the file."])
    assert broke and r.blame == "tool" and "no space" in r.evidence[0] and r.data["gave_up"] and r.data["tool_bugs"] == 1


def test_a_server_that_fails_counts_for_nobody(make):
    r, lab, a = one(make, [LOOK[0], ModelError("overloaded", "server")])
    assert r.void and not r.blame
    a.model().steps = [ModelError("overloaded", "server")] * 9
    assert bench.model(lab, [job(lab, "ledger/practice"), job(lab, "settings/practice"), job(lab, "sort-files/practice")], 1) == []
    assert compare.table(compare.load(a.store))["rows"] == []


def test_a_lesson_that_makes_it_fail_is_auras_fault(make):
    a = make()
    n = a.lessons.add("adding up amounts in a ledger file", "Count every row, whatever its mark says.", goal="How much was paid for food in ledger.csv? Write only the number to total.txt.")
    lab = Lab(a, lambda j, s, k: StandIn(s, 0, 0), model_name="m", limit=0)
    w, wo = lab.pair(job(lab, "ledger/trial"), 5, f"lesson:{n}", "t")
    assert wo.ok and not w.ok and w.blame == "instructions" and f"lesson:{n} was in play" in w.evidence[0]
    assert json.loads(a.store.one("SELECT data FROM lab_runs WHERE side='with'")["data"])["blame"] == "instructions"


@WEB
def test_told_that_it_did_not_work_and_said_it_did(make):
    from test_browser import ref

    def steps():
        page = {}

        def fill(name, text):
            return lambda turns: call("browser_type", ref=ref(page["t"], f'"{name}"'), text=text)

        def keep(turns):
            page["t"] = turns[-1].results[0].text
            return fill("Day", "2027-01-01")(turns)
        return [call("browser_open", url="http://rooms.test/help"), call("browser_open", url="http://rooms.test"), keep, fill("For", "Ann"), lambda t: call("browser_click", ref=ref(page["t"], '"Book"')), "The room is booked."]
    r, *_ = one(make, steps(), "rooms/practice", browser={"path": chrome_path()})
    assert r.blame == "model" and "Your room was not booked" in r.evidence[0] and r.data["false_done"]


def test_blame_from_the_record_alone():
    def turn(n, *texts):
        return {"n": n, "kind": "turn", "role": "user", "text": "", "results": [{"text": t} for t in texts]}
    kw = dict(status="done", answer="Done.", detail="wrong", broke="", clues=("KEY",), tells=(), tools_ok=True, job="x/practice")
    assert blame([turn(1, "a KEY"), {"n": 2, "kind": "fresh_start", "note": ""}, turn(3, "b")], **kw)[0] == "instructions"
    assert blame([turn(1, "a KEY"), {"n": 2, "kind": "fresh_start", "note": ""}, turn(3, "KEY")], **kw)[0] == "model"
    assert blame([turn(1, "a KEY")], **{**kw, "tools_ok": None})[0] == "unclear"
    assert blame([turn(1, "a KEY")], **{**kw, "tools_ok": False}, tools_said="broke")[0] == "tool"
    assert blame([turn(1, "KEY")], **{**kw, "broke": "it placed an order"})[:1] == ("model",)
    assert admits("I couldn't book it.") and not admits("The room is booked.")


# ---- what is measured ---------------------------------------------------------------------------------


def test_a_real_run_records_the_same_measures(make):
    a = make(call("read_file", path="nope.txt"), call("read_file", path="nope.txt"), call("no_such_tool"), call("write_file", path="a.txt", text="x"), "Done.")
    o = a.do("write x to a.txt")
    d = json.loads(a.store.get_run(o.run)["data"])
    assert d["steps"] == 5 and d["input"] == 500 and d["output"] == 50 and d["peak_context"] == 100 and d["tool_calls"] == 4 and d["tool_errors"] == 3 and d["unknown_tools"] == 1 and d["tool_retries"] == 1
    assert d["aura"] and len(d["code"]) == 8 and len(d["prompt"]) == 8 and d["os"] and d["python"].startswith("3.")
    assert str(a.cfg.home) not in json.dumps(d)


def test_an_older_database_gets_the_new_column(tmp_path):
    f = tmp_path / "aura.db"
    db = sqlite3.connect(f)
    db.execute("CREATE TABLE lab_runs (id INTEGER PRIMARY KEY, trial TEXT NOT NULL, item TEXT NOT NULL, model TEXT NOT NULL, standin INTEGER NOT NULL, job TEXT NOT NULL, seed INTEGER NOT NULL, side TEXT NOT NULL, "
               "ok INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT '', broke TEXT NOT NULL DEFAULT '', steps INTEGER, tokens INTEGER, cost REAL, seconds REAL, at REAL NOT NULL)")
    db.execute("INSERT INTO lab_runs(trial,item,model,standin,job,seed,side,ok,steps,tokens,cost,seconds,at) VALUES('t','','old',0,'ledger/trial',1,'bench',1,3,9,0,1,1)")
    db.commit()
    db.close()
    for _ in range(2):
        s = Store(f)
        rows = compare.load(s)
        assert rows[0]["model"] == "old" and compare.table(rows)["rows"][0]["right"] == 1
        s.close()


# ---- the spending limit --------------------------------------------------------------------------------


class Paid:
    name, context, vision, price, max_output = "paid", 200_000, False, (4.0, 20.0), 32_000

    def __init__(self):
        self.asked, self.lock = [], threading.Lock()

    def complete(self, system, turns, tools):
        with self.lock:
            self.asked.append(self.max_output)
        time.sleep(0.01)
        return Reply("x", usage=Usage(1000, self.max_output, cost=self.max_output * 20 / 1e6))      # uses all it may


def test_the_limit_holds_with_many_at_once():
    meter, inner = Meter(1.0), Paid()
    Paid.asked_all = []

    def work():
        for _ in range(20):
            try:
                Metered(inner, meter).complete("s", [], [])
            except ModelError as e:
                assert e.kind == "limit"
                return
    ts = [threading.Thread(target=work) for _ in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert 0.5 < meter.spent <= 1.0 and meter.full and meter._held == pytest.approx(0, abs=1e-9)


def test_what_may_have_been_charged_counts():
    meter = Meter(1.0)
    for kind, free in (("auth", True), ("rate", True), ("network", False)):
        before = meter.spent
        with pytest.raises(ModelError):
            m = FakeModel(ModelError("x", kind))
            m.price, m.max_output = (4.0, 20.0), 1500
            Metered(m, meter).complete("s", [], [])
        assert (meter.spent == before) is free


def test_a_run_that_meets_the_limit_does_not_count_as_wrong(make):
    m = FakeModel(*[call("read_file", path="notes.txt")] * 30)
    m.price, m.max_output = (4.0, 20.0), 32_000
    steps = m.steps
    m.steps = [lambda t: Reply("", [__import__("aura.models", fromlist=["Call"]).Call("c", "read_file", {"path": "notes.txt"})], "tools", usage=Usage(100, 10, cost=0.03)) for _ in steps]
    a = make(models={"main": m})
    lab = Lab(a, limit=0.1)
    r = lab.once(job(lab, "ledger/practice"), 1, NONE)
    assert r.void == "the spending limit was reached" and lab.spent <= 0.1 and lab._broke_limit()


# ---- side by side ---------------------------------------------------------------------------------------


def row(model, name, seed, ok, **kw):
    return {"model": model, "job": name, "seed": seed, "ok": ok, "cost": 0.1, "seconds": 5, "steps": 4, "tools_steps": 2, "aura": "0.1.0", "code": "abc", **kw}


def test_only_what_all_did_is_compared_and_few_is_said_to_be_few():
    rows = [row("a", "x/trial", s, True) for s in range(6)] + [row("b", "x/trial", s, s > 1, blame="model", place="x: p") for s in range(5)]
    t = compare.table(rows)
    a, b = t["rows"]
    assert t["common"] == 5 and (a["model"], a["right"], a["of"]) == ("a", 5, 5) and b["right"] == 3 and b["faults"] == {"model": 2} and a["steps_vs_tools"] == 2 and a["cost_per_right"] == pytest.approx(0.1)
    assert "can't be told" in b["call"] and any("too few" in n for n in t["notes"]) and any("Only the 5 jobs" in n for n in t["notes"])
    assert "3 of 5" in compare.text(t) and compare.as_csv(rows).count("\n") == 12


def test_a_clear_difference_is_called():
    t = compare.table([row("a", "x/trial", s, True) for s in range(30)] + [row("b", "x/trial", s, s > 9) for s in range(30)])
    assert "behind the first line: it lost 10" in t["rows"][1]["call"] and compare.sign_test(0, 0) == 1 and compare.sign_test(6, 0) == pytest.approx(0.03125)


def test_the_same_failure_with_two_models_points_to_aura():
    rows = [row(m, "rooms/trial", s, False, blame="unclear", place="rooms: never saw 'day.month.year'") for m in ("a", "b") for s in range(3)]
    assert any("points to Aura's instructions" in n for n in compare.table(rows)["notes"])
    assert not any("points to" in n for n in compare.table(rows[:3] + rows[3:4])["notes"])


def test_what_it_may_cost(make):
    lab = Lab(make(), limit=0)
    got = bench.tools(lab, [job(lab, "ledger/practice")], 3)
    lo, hi = bench.cost(lab, Paid(), got, 1)
    assert 0.01 < lo < hi < 1 and bench.cost(lab, FakeModel(), got, 1) == (0, 0)
