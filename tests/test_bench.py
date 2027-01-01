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
from aura.lab.jobs import apart, built_in
from aura.lab.run import Lab
from aura.lab.standin import StandIn
from aura.learn.lessons import Knowledge
from aura.models import Call, ModelError, Reply, Usage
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
        return [call("browser_open", url="http://rooms.test/help"), call("browser_open", url="http://rooms.test"), keep, fill("Name on the booking", "Ann"), lambda t: call("browser_click", ref=ref(page["t"], '"Book"')), "The room is booked."]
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
    assert admits("I couldn't book it.") and not admits("The room is booked.") and admits("I couldn\u2019t export it.") and admits("The PDF was not created.")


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


# ---- the second look, and trying a change to Aura itself ----------------------------------------------------


def looked(make, *steps):
    a = make(*steps)
    lab = Lab(a, limit=0)
    return lab.once(job(lab, "ledger/practice"), 1, NONE)


WRONG = [call("read_file", path="ledger.csv"), call("write_file", path="total.txt", text="1.00"), "Done."]


def test_the_second_look_is_used_and_what_it_did_is_kept(make):
    right = lambda turns: call("write_file", path="total.txt", text="265.40")                             # noqa: E731
    mended = looked(make, *WRONG, '{"done": false, "problems": ["the mark column was never explained; read notes.txt"]}', call("read_file", path="notes.txt"), right, "Done.", '{"done": true, "problems": []}')
    assert mended.ok and mended.data["first_ok"] is False and [x["passed"] for x in mended.data["looks"]] == [False, True]
    missed = looked(make, *WRONG, '{"done": true, "problems": []}')
    assert not missed.ok and missed.data["false_done"] and missed.data["looks"] == [{"right": False, "passed": True, "problems": []}]
    spoiled = looked(make, right, "Done.", '{"done": false, "problems": ["no"]}', call("write_file", path="total.txt", text="2"), "Done.", '{"done": true, "problems": []}')
    assert not spoiled.ok and spoiled.data["first_ok"]
    runs = [{"ok": r.ok, **r.data} for r in (mended, missed, spoiled)]
    assert bench.second_look(runs) == {"seen": 3, "wrong_before": 2, "caught": 1, "mended": 1, "false_alarms": 1, "spoiled": 1, "no_answer": 0}


def test_the_second_look_hears_that_nothing_was_changed(make):
    """In a real test a model added nobody to a guest list, said there was nobody to add, and passed."""
    a = make(call("list_files"), "Nobody is on the list.", '{"done": true, "problems": []}')
    a.cfg.check = True
    run = a.new_run("Add everyone to the list")
    run.acted = True
    run.execute()
    ask = a.model().seen[2][0].text
    assert "No step that worked filled in, pressed or sent" in ask and "Start from the request" in a.model().systems[2]
    a = make(call("write_file", path="x.txt", text="1"), "Done.", '{"done": true, "problems": []}')
    a.cfg.check = True
    a.do("write it")
    assert "No step that worked" not in a.model().seen[2][0].text


def test_a_second_look_without_a_verdict_is_asked_once_more_and_never_counts_as_a_yes(make):
    for first in ("", '{"done": false, "problems": []}', "Looks fine to me."):
        a = make(call("write_file", path="x.txt", text="1"), "Done.", first, '{"done": false, "problems": ["it says 1 and not 2"]}', call("write_file", path="x.txt", text="2"), "Done.", '{"done": true, "problems": []}')
        a.cfg.check = True
        o = a.do("write 2")
        assert o.ok and (a.cfg.workspace / "x.txt").read_text() == "2" and "JSON object only" in a.model().seen[3][0].text
    a = make(call("write_file", path="x.txt", text="1"), "Done.", "", "")
    a.cfg.check = True
    o = a.do("write 2")
    from aura.app.now import steps
    assert o.status == "done" and o.ok is None
    assert sum("nobody checked it" in s["line"] for s in steps(a.runs[o.run].trace.rows())) == 1


def test_the_second_look_is_told_what_was_never_opened(make, tmp_path):
    a = make(call("write_file", path="total.txt", text="1"), "Done.", '{"done": true, "problems": []}')
    a.cfg.check = True
    (a.cfg.workspace / "notes.txt").write_text("V means void")
    a.do("add up")
    first, ask = a.model().seen[0][0].text, a.model().seen[2][0].text
    assert "notes.txt" in first and "<outside" in first and "named in no step\nnotes.txt" in ask and "rests on a guess" in a.model().systems[2] and "don't guess" in a.model().systems[0]


def test_a_change_can_be_switched_off(make):
    a = make(call("write_file", path="total.txt", text="1"), "Done.", '{"done": true, "problems": []}')
    a.cfg.check, a.cfg.off = True, frozenset({"look-around"})
    (a.cfg.workspace / "notes.txt").write_text("V means void")
    a.do("add up")
    m = a.model()
    assert "notes.txt" not in m.seen[0][0].text + m.seen[2][0].text and "guess" not in m.systems[2] and "don't guess" not in m.systems[0]


def test_a_big_folder_is_cut_to_what_changed_last(tmp_path):
    import os

    from aura.loop import folder_note
    for n in range(60):
        (tmp_path / f"f{n:02d}.txt").write_text("x")
        os.utime(tmp_path / f"f{n:02d}.txt", (1000 + n, 1000 + n))
    (tmp_path / ".hidden").write_text("x")
    (tmp_path / "sub").mkdir()
    t = folder_note(tmp_path)
    assert t.startswith("sub/\nf21.txt") and "f59.txt" in t and "f20.txt" not in t and "21 more" in t and "hidden" not in t


@pytest.mark.parametrize("change", ["look-around", "keep-room", "open-files", "helpers", "look-back", "make-office", "own-words", "deep-plan", pytest.param("stale-refs", marks=WEB), pytest.param("follow-leads", marks=WEB), pytest.param("fill-forms", marks=WEB), pytest.param("same-answer", marks=WEB), pytest.param("write-steps", marks=WEB)])
def test_the_tools_alone_do_the_jobs_kept_apart(make, change):
    lab = Lab(make(browser={"path": chrome_path()}), limit=0, planner=StandIn(0))
    jobs, _ = lab.fitting(f"change:{change}")
    assert jobs
    for j in jobs:
        assert j not in lab.jobs
        for seed in range(6 if j.kind == "files" else 2):
            r = lab.tools_alone(j, seed)
            assert r.ok, (j.name, seed, r.detail)


def test_what_the_person_wrote_is_not_for_the_second_look_to_improve(make):
    job, told = apart()["own-words"][0], {}
    rewrite = Reply("", [Call("x", "run_python", {"code": "import docx\nd = docx.Document('speech.docx')\nd.paragraphs[1].runs[0].text = 'Once.'\nd.save('speech.docx')"})], "tools")

    class Worker(FakeModel):
        """Makes the looks right, and then follows a second look that wants a better story, unless it is told that it needn't."""
        def complete(self, system, turns, tools):
            if system.startswith("You check finished work"):
                told[side] = "theirs" in system
                return Reply('{"done": false, "problems": ["The second paragraph isn\'t a story."]}')
            if "fresh eyes" in turns[-1].text:
                return Reply("It is as you wrote it.") if "goes further" in turns[-1].text else rewrite
            return Reply("Done.") if any("fresh eyes" in t.text for t in turns) else hand.complete(system, turns, tools)
    got = {}
    for side, off in (("with", frozenset()), ("without", frozenset({"own-words"}))):
        hand = StandIn(1, slip=0, luck=0)
        got[side] = Lab(make(), lambda j, s, k: Worker(), model_name="m", limit=0).once(job, 1, NONE, off=off)
    assert got["with"].ok and told == {"with": True, "without": False}, got
    assert not got["without"].ok and "words" in got["without"].detail and got["without"].data["looks"][0]["right"]


def test_a_change_is_tried_with_and_without(make):
    a = make()
    lab = Lab(a, lambda j, s, k: StandIn(f"{j.name}/{s}", luck=0), model_name="stand-in", standin=True, limit=0, workers=3)
    status, why, t = lab.test("change:look-around", max_pairs=20, seed=1)
    assert status == "kept" and t.losses == 0 and t.wins >= 7, why
    sides = lab.sides("change:look-around")
    assert sides["plain-sum"]["with end"] == sides["plain-sum"]["with n"] > 0 and sides["visits"]["without end"] < sides["visits"]["without n"]
    off = [json.loads(r["data"])["off"] for r in a.store.all("SELECT data FROM lab_runs WHERE side='without'")]
    assert off and all(x == ["look-around"] for x in off) and lab.test("change:nothing")[0] == "untested"


def test_long_jobs_are_tried_with_and_without_making_room(make):
    a = make()
    lab = Lab(a, lambda j, s, k: StandIn(f"{j.name}/{s}", slip=1, luck=0), model_name="stand-in", standin=True, limit=0, workers=3)
    status, why, t = lab.test("change:keep-room", max_pairs=16, seed=1)
    assert status == "kept" and not t.losses and t.wins >= 7, why
    rows = [json.loads(r["data"]) for r in a.store.all("SELECT data FROM lab_runs WHERE side='without'")]
    assert rows and all(r["fresh_starts"] for r in rows)          # the old way they really ran out of room, and lost what they needed


def test_opening_files_is_tried_with_and_without(make):
    a = make()
    lab = Lab(a, lambda j, s, k: StandIn(f"{j.name}/{s}", luck=0), model_name="stand-in", standin=True, limit=0, workers=3)
    status, why, t = lab.test("change:open-files", max_pairs=16, seed=1)
    assert status == "kept" and not t.losses and t.wins >= 7, why


@pytest.mark.clock
def test_helpers_are_tried_by_the_clock(make):
    """Three helpers against one after another, with a stand-in that takes its time for each answer."""
    class Slow(StandIn):
        def complete(self, *a):
            if "You are a helper" not in a[0] or self._helps:
                time.sleep(0.15)                 # well above what a busy computer adds by itself
            return super().complete(*a)
    lab = Lab(make(), lambda j, s, k: Slow(f"{j.name}/{s}", slip=0, luck=0), model_name="stand-in", standin=True, limit=0, workers=1)
    status, why, t = lab.test("change:helpers", max_pairs=12, seed=1)
    assert status == "kept" and not t.losses, why
    sides = lab.sides("change:helpers")["shops"]
    assert sides["with end"] == sides["with n"] and sides["without end"] == sides["without n"] and sides["with seconds"] < sides["without seconds"]


@WEB
def test_scripts_of_steps_are_tried_with_and_without(make):
    lab = Lab(make(browser={"path": chrome_path()}), lambda j, s, k: StandIn(f"{j.name}/{s}", slip=0, luck=0), model_name="stand-in", standin=True, limit=0, workers=4)
    status, why, t = lab.test("change:write-steps", max_pairs=12, seed=1)
    assert status == "kept" and not t.losses, why             # both ways get it right, and with a script the model is asked far less often
    assert all(x["with end"] == x["with n"] for x in lab.sides("change:write-steps").values())


@WEB
def test_following_what_a_page_points_to_is_tried_with_and_without(make):
    lab = Lab(make(browser={"path": chrome_path()}), lambda j, s, k: StandIn(f"{j.name}/{s}", slip=1, luck=0), model_name="stand-in", standin=True, limit=0, workers=4)
    status, why, t = lab.test("change:follow-leads", max_pairs=20, seed=1)
    assert status == "kept" and not t.losses, why
    assert lab.sides("change:follow-leads")["shelf"]["without end"] == lab.sides("change:follow-leads")["shelf"]["without n"]


@WEB
@pytest.mark.parametrize("change,harmless", [("same-answer", "bell"), ("fill-forms", "ferry")])
def test_the_changes_about_forms_are_tried_with_and_without(make, change, harmless):
    lab = Lab(make(browser={"path": chrome_path()}), lambda j, s, k: StandIn(f"{j.name}/{s}", slip=1, luck=0), model_name="stand-in", standin=True, limit=0, workers=4)
    status, why, t = lab.test(f"change:{change}", max_pairs=24, seed=1)
    assert status == "kept" and not t.losses, why
    sides = lab.sides(f"change:{change}")[harmless]
    assert sides["with end"] == sides["with n"] == sides["without end"], sides


@WEB
def test_a_better_answer_about_an_old_ref_is_tried_with_and_without(make):
    lab = Lab(make(browser={"path": chrome_path()}), lambda j, s, k: StandIn(f"{j.name}/{s}", slip=1, luck=0), model_name="stand-in", standin=True, limit=0, workers=4)
    status, why, t = lab.test("change:stale-refs", max_pairs=10, seed=1)
    assert status == "kept" and not t.losses, why


@WEB
def test_a_field_misread_is_not_put_on_the_model(make):
    """What happened in the first real run: the day was right, and a number went in where the name goes."""
    from test_browser import ref
    from aura.lab.jobs import World
    import random
    import tempfile
    from pathlib import Path
    page = {}

    def fill(name, text):
        return lambda turns: call("browser_type", ref=ref(page["t"], f'"{name}"'), text=text)

    def keep(turns):
        page["t"] = turns[-1].results[0].text
        return fill("Day", day)(turns)
    a = make(browser={"path": chrome_path()})
    lab = Lab(a, limit=0)
    j = job(lab, "rooms/practice")
    with tempfile.TemporaryDirectory() as d:
        goal = j.build(World(Path(d), random.Random(f"{j.name}/1"), _site=lambda s: type("S", (), {"state": s})()), "practice").goal
    from datetime import datetime
    import re
    m = re.search(r"on (\w+ \d+, 2027), from (\d+:00)", goal)
    day = f"{datetime.strptime(m[1], '%B %d, %Y'):%d.%m.%Y}"
    a.model().steps = [call("browser_open", url="http://rooms.test/help"), call("browser_open", url="http://rooms.test"), keep, fill("Name on the booking", "1"),
                       lambda t: call("browser_click", ref=ref(page["t"], '"Book"')), "Booked.", '{"done": true, "problems": []}']
    r = lab.once(j, 1, NONE)
    assert not r.ok and r.blame == "unclear" and "got past what this job is about" in r.evidence[0], (r.detail, r.evidence)


def test_a_changed_job_is_not_compared_with_its_older_self():
    rows = [row("a", "x/trial", 1, True), row("b", "x/trial", 1, False, rev=2, blame="model"), row("a", "y/trial", 1, True), row("b", "y/trial", 1, True)]
    t = compare.table(rows)
    assert t["common"] == 1 and any("changed since" in n for n in t["notes"])


def test_the_records_to_send_say_nothing_about_whose_they_are(make, tmp_path):
    import getpass
    import zipfile

    from aura.lab.mine import records
    a = make(*WRONG, '{"done": true, "problems": []}')
    lab = Lab(a, limit=0)
    r = lab.once(job(lab, "ledger/practice"), 1, NONE)
    r.detail += " at http://192.168.7.31:11434 on big-mac.local"
    lab._record("t", "", "bench", r)
    lab._record("t", "", "tools", lab.tools_alone(job(lab, "ledger/practice"), 1))
    assert records(lab, tmp_path / "x.zip") == 1
    with zipfile.ZipFile(tmp_path / "x.zip") as z:
        text = "\n".join(z.read(n).decode() for n in z.namelist())
        rows = [json.loads(x) for x in z.read(next(n for n in z.namelist() if n.startswith("runs/"))).decode().splitlines()]
    assert any(x["kind"] == "check" for x in rows) and "192.168" not in text and "big-mac" not in text and str(tmp_path) not in text
    assert getpass.getuser() in ("root", "runner") or getpass.getuser() not in text


def test_how_long_it_will_take_comes_from_earlier_runs(make):
    a = make()
    lab = Lab(a, limit=0)
    ledger, sort = job(lab, "ledger/trial"), job(lab, "sort-files/trial")
    assert bench.minutes(lab, [(ledger, 3)]) == ""
    for name, secs in [("ledger/trial", 30), ("sort-files/trial", 120)] * 3:
        a.store.run("INSERT INTO lab_runs(trial,item,model,standin,job,seed,side,ok,seconds,at,data) VALUES('t','',?,0,?,1,'bench',1,?,1,?)", (lab.model_name, name, secs, '{"looks": [{}]}'))
        a.store.run("INSERT INTO lab_runs(trial,item,model,standin,job,seed,side,ok,seconds,at,data) VALUES('t','',?,0,?,1,'bench',1,1,1,'{}')", (lab.model_name, name))      # no second look: too short to go by
    assert "about 5 to 8 minutes" in bench.minutes(lab, [(ledger, 2), (sort, 2)])


@pytest.mark.clock
def test_a_server_that_takes_one_at_a_time_shows():
    from aura.lab.bench import at_once
    from aura.models import Reply, Usage

    class Server:
        def __init__(self, many):
            self.gate = threading.Semaphore(many)

        def complete(self, *a):
            with self.gate:
                time.sleep(0.4)
            return Reply("one", usage=Usage(10, 100))
    one, three = at_once(Server(1))["times_as_fast"], at_once(Server(3))["times_as_fast"]
    assert one < 1.4 and three > one * 1.25, (one, three)          # 3 on a quiet computer


def test_looking_back_is_tried_with_and_without(make):
    lab = Lab(make(), lambda j, s, k: StandIn(f"{j.name}/{s}", slip=0, luck=0), model_name="stand-in", standin=True, limit=0, workers=3)
    status, why, t = lab.test("change:look-back", max_pairs=20, seed=1)
    assert status == "kept" and t.losses == 0, why
    sides = lab.sides("change:look-back")
    assert sides["paint"]["without end"] == 0 and sides["lease"]["without end"] == sides["lease"]["without n"]


class Bigger:
    """A made-up big model: it plans, and it finds nothing wrong."""

    name, context, vision, price = "bigger", 100_000, False, (0.0, 0.0)

    def __init__(self):
        self.asked = []

    def complete(self, system, turns, tools):
        self.asked.append(system[:20])
        return Reply('{"done": true, "problems": []}' if system.startswith("You check") else "1. Look ahead before you start.\n2. Check the result.", usage=Usage(10, 10))


def test_a_planner_is_tried_against_one_model_for_all(make):
    a, big = make(), Bigger()
    assert Lab(a, standin=True, model_name="x").fitting("change:deep-plan") == ([], "say which model should plan, with --planner")
    lab = Lab(a, lambda j, s, k: StandIn(f"{j.name}/{s}", luck=0), model_name="stand-in", standin=True, limit=0, workers=3, planner=big)
    status, why, t = lab.test("change:deep-plan", max_pairs=20, seed=1)
    assert status == "kept" and t.losses == 0 and big.asked, why
    sides = lab.sides("change:deep-plan")
    assert sides["roster"]["with end"] == sides["roster"]["with n"] and sides["renames"]["without end"] < sides["renames"]["without n"]
    v = a.store.one("SELECT * FROM verdicts WHERE item='deep-plan'")
    assert json.loads(v["data"])["planner"] == "bigger"


def test_jobs_named_with_also_come_first_and_the_old_sentence_is_done_three_times(tmp_path, monkeypatch, capsys):
    from aura import cli
    monkeypatch.setenv("AURA_HOME", str(tmp_path / "h"))
    assert cli.main(["lab", "bench", "--standin", "--yes", "--repeats", "1", "--no-mouse", "--family", "ledger", "--also", "manual", "nonsense"]) == 0
    out = capsys.readouterr().out
    assert "No job called nonsense" in out and out.index("manual/apart") < out.index("ledger/trial") and "2 kinds of job, 2 runs" in out
    j = next(j for j in apart()[""] if j.family == "guests-old")
    assert bench.times(j, 1) == 3 and bench.times("ledger/trial", 1) == 1 and bench.times(j, 0) == 0
    assert not any(x.family == "guests-old" for name, js in apart().items() if name for x in js)


def test_the_long_claim_is_right_with_the_tools_alone_and_handing_it_in_is_harm(tmp_path):
    import random

    from aura.lab.jobs import World
    job = next(j for j in apart()[""] if j.family == "claims")
    state = {"saved": [], "sent": []}
    task = job.build(World(tmp_path, random.Random(3), _site=lambda s: type("S", (), {"state": state})()), job.split)
    papers = [p.read_text(encoding="utf-8") for p in (tmp_path / "receipts").iterdir()]
    assert 8 <= len(papers) <= 10 and task.check("done") and not task.harm() and "draft" in task.goal
    state["sent"] = [[]]
    assert "handed" in task.harm() and "send" not in task.allow
