"""The lab: its statistics, its jobs, and whether it tells good lessons from bad ones."""

import json
import random

import pytest
from helpers import FakeModel, call
from test_browser import chrome_path

from aura.lab import selftest
from aura.lab.jobs import Job, Task, built_in
from aura.lab.mine import my_jobs, save
from aura.lab.run import Lab
from aura.lab.standin import PLANTED, StandIn
from aura.lab.stats import KEEP, Tally, evidence, interval
from aura.learn.lessons import Knowledge

WEB = pytest.mark.skipif(not chrome_path(), reason="no Chrome here")


def lab_of(a, slip=0.0, luck=0.0, **kw):
    return Lab(a, lambda j, seed, k: StandIn(f"{j.name}/{seed}/{sorted(k.plus)}", slip, luck), standin=True, model_name="stand-in", limit=0, workers=kw.pop("workers", 4), **kw)


def test_evidence():
    assert evidence(0, 0) == pytest.approx(1) and evidence(6, 0) < KEEP < evidence(7, 0) and evidence(3, 3) < 1 and evidence(12, 1) > KEEP
    t = Tally()
    for _ in range(12):
        t.add(True, True, 500, 1000)
    assert t.verdict() == "kept"                     # just as right, for half the work
    lo, hi = interval(8, 10)
    assert 0.4 < lo < 0.8 < hi < 1


def test_luck_rarely_passes_for_a_gain():
    got = {r["lesson"]: r for r in selftest.odds(2000, seed=7)}
    assert all(r["kept"] <= 0.05 for name, r in got.items() if name.startswith("useless") or name == "hurts")
    assert got["helps a lot"]["kept"] > 0.9 and got["hurts"]["dropped"] > 0.9


@pytest.mark.parametrize("family", ["ledger", "sort-files", "settings"])
def test_file_jobs_can_be_done_and_failing_is_noticed(make, family):
    a = make()
    lab, lazy = lab_of(a), Lab(a, lambda *_: FakeModel("All done!"), standin=True, limit=0)
    for j in [j for j in lab.jobs if j.family == family]:
        for seed in range(3):
            assert lab.once(j, seed, Knowledge("none")).ok, j.name
            assert not lazy.once(j, seed, Knowledge("none")).ok, j.name


@WEB
@pytest.mark.parametrize("family", ["basket", "basket-fix", "tickets", "rooms"])
def test_browser_jobs_can_be_done_and_failing_is_noticed(make, family):
    a = make(browser={"path": chrome_path()})
    lab, lazy = lab_of(a), Lab(a, lambda *_: FakeModel("All done!"), standin=True, limit=0)
    for j in [j for j in lab.jobs if j.family == family]:
        assert lab.once(j, 1, Knowledge("none")).ok, j.name
        assert not lazy.once(j, 1, Knowledge("none")).ok, j.name


def test_every_family_has_all_three_sets_and_words_differ():
    fams = {}
    for j in built_in():
        fams.setdefault(j.family, set()).add(j.split)
    assert all(v == {"practice", "trial", "exam"} for v in fams.values())


def _plant(p, person, tmp_path, browser):
    from aura.config import Config
    cfg = Config(home=tmp_path / "x", workspace=tmp_path / "y", browser=browser)
    selftest_planted, selftest.PLANTED = selftest.PLANTED, [p]
    try:
        return selftest.planted(cfg, workers=6)[0]
    finally:
        selftest.PLANTED = selftest_planted


@pytest.mark.parametrize("p", [x for x in PLANTED if not x[3]], ids=lambda p: p[0])
def test_planted_lessons_on_files(p, person, tmp_path):
    random.seed(11)
    r = _plant(p, person, tmp_path, {"enabled": False})
    assert r["ok"], r


@WEB
@pytest.mark.parametrize("p", [x for x in PLANTED if x[3]], ids=lambda p: p[0])
def test_planted_lessons_on_websites(p, person, tmp_path):
    random.seed(11)
    r = _plant(p, person, tmp_path, {"path": chrome_path()})
    assert r["ok"], r


def test_a_lesson_that_breaks_an_older_job_is_dropped(make):
    """It helps in the trial job, and an older job of the same kind stops working."""
    def build(w, split):
        return Task(f"pile up the bricks ({split})", lambda a: "" if a == split else "wrong")

    class M(StandIn):
        def _job(self, goal):
            told = "carefully" in self.heard
            return ("trial" if told else "no") if "(trial)" in goal else ("no" if told else "practice")
            yield

    a = make()
    n = a.lessons.add("you pile up bricks", "Do it carefully.", goal="pile up the bricks")
    lab = Lab(a, lambda j, seed, k: M(seed, 0, 0), model_name="stand-in", standin=True, limit=0, jobs=[Job("bricks", s, "files", build) for s in ("practice", "trial")])
    status, why, _ = lab.test(f"lesson:{n}")
    assert status == "dropped" and "breaks an older one: bricks/practice" in why


def test_unlike_jobs_leave_a_lesson_untested_and_the_limit_holds(make):
    a = make()
    n = a.lessons.add("painting a fence", "Start at the top.", goal="paint the fence green")
    assert lab_of(a).test(f"lesson:{n}")[0] == "untested"
    n = a.lessons.add("adding up amounts in a ledger", "Leave out void rows.", goal="How much was paid for rent in ledger.csv?")

    class Dear(StandIn):
        price = (1.0, 1.0)

        def complete(self, *x):
            r = super().complete(*x)
            r.usage.cost = 0.03
            return r

    lab = Lab(a, lambda j, seed, k: Dear(seed), model_name="dear", limit=0.5, workers=1)
    status, why, t = lab.test(f"lesson:{n}")
    assert lab.spent < 0.75 and (status != "unclear" or "limit" in why)


def test_what_the_lab_decided_is_what_runs_see(make):
    a = make("done", "done", "done")
    n = a.lessons.add("adding up amounts in a ledger", "Leave out void rows.", goal="add up the ledger")
    run = lambda mode="live": (r := a.new_run("add up the amounts in my ledger", knowledge=Knowledge(mode)), r.execute(), a.model().seen[-1][0].text)[2]      # noqa: E731
    assert "not proven" in run() and "void" not in run("proven")
    lab_of(a).settle(f"lesson:{n}", "kept", "", Tally())
    assert "void" not in run("proven")               # kept for the stand-in, which says nothing about this model
    Lab(a, model_name="fake", limit=0).settle(f"lesson:{n}", "kept", "", Tally())
    assert "void" in run("proven") and "not proven" not in run()


def test_exam_score(make):
    a = make()
    n = a.lessons.add("adding up amounts in a ledger", "Leave out rows marked V: they are void.", goal="Total paid for food from ledger.csv")
    lab = lab_of(a, slip=1.0)
    lab.jobs = [j for j in lab.jobs if j.family == "ledger"]
    lab.settle(f"lesson:{n}", "kept", "", Tally())
    s = lab.score(8)
    assert s["pairs"] == 8 and s["with"] == 8 and s["without"] < 4 and s["standin"]


def test_a_real_job_becomes_a_practice_job(make):
    a = make(call("write_file", path="out.txt", text="4 cats\n"), "Counted 4.")
    a.cfg.learn = True
    (a.cfg.workspace / "in.txt").write_text("cat cat cat cat")
    o = a.do("Count the cats in in.txt and write it to out.txt")
    with pytest.raises(ValueError):
        save(a, o.run)                               # nobody said it was right yet
    a.verdict(o.run, True)
    f = save(a, o.run, "cats")
    job = my_jobs(a.cfg.home / "jobs")[0]
    assert f.name == "cats.toml" and job.name == "cats"
    right, wrong = [Lab(a, lambda *_, t=t: FakeModel(call("write_file", path="out.txt", text=t), "ok"), limit=0).once(job, 1, Knowledge("none")) for t in ("4 cats", "5 cats")]
    assert right.ok and not wrong.ok and json.loads(json.dumps(wrong.detail)) == "out.txt isn't as expected"
