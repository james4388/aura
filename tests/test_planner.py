"""A bigger model that plans and steps in: only where it was picked, never acting, and never in the way."""

import json

from helpers import FakeModel, call

from aura.config import Config
from aura.models import ModelError


def test_it_plans_first_and_the_worker_sees_the_plan(make):
    worker, big = FakeModel(call("write_file", path="a.txt", text="x"), "Done."), FakeModel("1. Write a.txt\n2. Read it back", name="big")
    a = make(models={"main": worker, "planner": big})
    run = a.new_run("Write a.txt")
    o = run.execute()
    assert o.status == "done" and "1. Write a.txt" in worker.seen[0][-1].text and big.seen[0][-1].text.startswith("The job:\nWrite a.txt")
    assert json.loads(a.store.get_run(run.id)["data"])["roles"]["planner"]["calls"] == 1


def test_no_plan_for_a_small_job_and_a_planner_that_fails_is_left_out(make):
    worker = FakeModel("Hello.")
    make(models={"main": worker, "planner": FakeModel("No plan needed.")}).do("Say hello")
    assert "A plan for this" not in worker.seen[0][-1].text

    class Down(FakeModel):
        def complete(self, *a):
            raise ModelError("the server is off", "network")
    worker = FakeModel("Hello.")
    assert make(models={"main": worker, "planner": Down()}).do("Say hello").status == "done"


def test_it_steps_in_after_the_same_thing_goes_wrong(make):
    bad = [call("read_file", path="no.txt")] * 4
    worker, big = FakeModel(*bad, call("list_files"), "There is no such file."), FakeModel("1. Read it", "It isn't there. Look what is in the folder.", name="big")
    a = make(models={"main": worker, "planner": big})
    run = a.new_run("Read no.txt")
    o = run.execute()
    told = [t.text for t in worker.seen[-1] if "fresh eyes" in t.text]
    assert o.status == "done" and len(told) == 1 and "Look what is in the folder" in told[0]
    assert "no.txt" in big.seen[1][-1].text and "FAILED" in big.seen[1][-1].text and [r.get("stuck") for r in run.trace.rows() if r["kind"] == "plan"] == [None, True]


def test_without_one_nothing_changes(make):
    worker = FakeModel(*[call("read_file", path="no.txt")] * 4, "No.")
    make(models={"main": worker}).do("Read no.txt")
    assert not any("fresh eyes" in t.text or "A plan for this" in t.text for t in worker.seen[-1])


def test_it_counts_only_when_it_is_another_model(make, monkeypatch):
    monkeypatch.delenv("AURA_MODEL", raising=False)
    a = make()
    a._models = {}
    two = {n: {"kind": "chat", "model": n, "base_url": "http://127.0.0.1:1/v1"} for n in ("small", "big")}
    for roles, want in (({"main": "small"}, None), ({"main": "small", "planner": "small"}, None), ({"main": "small", "planner": "big"}, "big")):
        a.cfg.models, a.cfg.roles = two, roles
        a._models_cache.clear()
        got = a.planner()
        assert (got.name if got else None) == want
    assert isinstance(a.cfg, Config)
