"""The file of steps for finding a fault: what must be in it, and above all what must not."""

import json
import re
import sys
import zipfile

from helpers import call
from test_app import app, ask, browse  # noqa: F401
from test_browser import _crash, _then, chrome_path, ref, site, web  # noqa: F401

import pytest

from aura.export import Export, scrub
from aura.models import ModelError

#: Made-up things of a made-up person, put wherever a job can hold something private.
PRIVATE = ["Marigold", "Quillfeather", "zanzibar", "8231", "quill@", "Brambleton", "Wexcombe", "417.26", "Tangerine"]


def _private(a, tmp_path):
    (a.cfg.workspace / "Quillfeather").mkdir(parents=True)
    return [
        [call("add_tasks", titles=["Pay Marigold 417.26", "Write to quill@brambleton.example"])],
        call("read_file", path="Quillfeather/zanzibar-8231.txt"), call("write_file", path="Quillfeather/note.txt", text="Marigold lives in Wexcombe"),
        call("run_python", code="import json, subprocess\nraise ValueError('Tangerine 8231 for Marigold')"),
        call("run_command", command=("Get-Item Marigold.png" if sys.platform == "win32" else "sips --out Marigold.png") + "; ls /Quillfeather/zanzibar"),      # GitHub's Windows looks for two minutes for a command it doesn't know
        [call("start_agents", jobs=[{"name": "Marigold-receipts", "task": "Find Tangerine"}])], call("wait_agents", names=[]),
        call("made_up_tool", Quillfeather="zanzibar"), "Paid Marigold 417.26."]


def test_nothing_private_gets_into_the_steps(make, tmp_path, person):
    a = make(sandbox="none")
    person.says = "Tangerine street"
    a.model().steps = _private(a, tmp_path)
    o = a.do("Pay Marigold Quillfeather 417.26 at https://brambleton.example:8231/zanzibar")
    run = next(r for r in a.store.all("SELECT * FROM runs WHERE parent IS NULL"))["id"]
    run_ = Export(a, run)
    text = run_.text()
    print(text)
    for x in [*PRIVATE, str(tmp_path), "brambleton"]:
        assert x.lower() not in text.lower(), x
    rows = [json.loads(x) for x in text.splitlines()]
    assert rows[0]["kind"] == "about" and rows[0]["helpers"] == 1 and rows[0]["python"] and rows[0]["steps"] >= 9 and o.status == "done"
    py = next(r for r in rows if r.get("tool") == "run_python" and r["kind"] == "tool")
    assert not py["ok"] and "ValueError" in py["said"] and {"json", "subprocess"} <= set(py["args"]["uses"])
    assert {r["helper"] for r in rows if r["kind"] == "helper"} == {"helper 1"} and any(r["kind"] == "a helper's steps" for r in rows) and all(r["kind"] != "turn" for r in rows)
    assert next(r for r in rows if r.get("tool") == "read_file" and r["kind"] == "tool")["said"].startswith("there is no")


def test_a_crash_and_auras_own_words_do_get_in(web, site):  # noqa: F811
    if not chrome_path():
        pytest.skip("no Chrome here")
    a = web()
    a.model().steps = [call("browser_open", url=site + "/"), _then(a, _crash, call("browser_look")), call("browser_click", ref="e999"), call("browser_press", keys="Ctrl+End"), ModelError("the server at http://brambleton.example says no", "http")]
    a.do("x")
    e = Export(a, a.store.one("SELECT id FROM runs")["id"])
    rows = [json.loads(x) for x in e.text().splitlines()]
    crash = next(r for r in rows if r["kind"] == "crash")
    assert crash["count"] == 1 and "code" in crash and rows[0]["crashes"] == 1 and "/" in rows[0]["browser"]
    said = " ".join(str(r.get("said")) for r in rows)
    assert "The page crashed and was loaded again in the same tab" in said and "e999 isn’t on" in said and any(r.get("args") == {"keys": "Ctrl+End"} for r in rows)
    assert "Tea" not in e.text() and "127.0.0.1" not in e.text() and "brambleton" not in e.text()
    assert "crash" in " ".join(e.about()["holds"])


def test_scrubbing():
    assert scrub("couldn't open https://a.example/b: net::ERR_FAILED") == "couldn’t open … net::ERR_FAILED"
    assert scrub('"Kind" reads "Travel" now, not "Hotel".') == '"…" reads "…" now, not "…".'
    assert scrub("e17 isn't on this page. It was link \"Home\"\nsecond line") == 'e17 isn’t on this page. It was link "…"'
    assert not re.search(r"Zorblax|1234|56|2026", scrub("Zorblax Ltd paid 1,234.56 on 2026-12-31 by card 1234567812345678")) and scrub("x <outside a=b>all of this") == "x"


def test_everything_is_a_second_choice(make, tmp_path):
    a = make(call("write_file", path="Marigold.txt", text="Tangerine"), "Paid Marigold.")
    a.do("Pay Marigold")
    e = Export(a, a.store.one("SELECT id FROM runs")["id"])
    look, every = e.about(), e.about(True)
    assert "page text and what was typed" in look["leaves_out"] and look["sample"] and any("everything it typed" in x for x in every["holds"]) and not every["sample"]
    (tmp_path / "out").mkdir()
    f = e.save(to=tmp_path / "out")
    assert f.suffix == ".txt" and "Marigold" not in f.read_text(encoding="utf-8")
    z = zipfile.ZipFile(e.save(True, tmp_path / "out"))
    assert any(n.endswith("trace.jsonl") for n in z.namelist()) and b"Marigold" in z.read(next(n for n in z.namelist() if n.endswith("trace.jsonl")))
    assert sorted(p.suffix for p in (tmp_path / "out").iterdir()) == [".txt", ".zip"]


def test_saving_the_steps_from_the_window(app, browse, tmp_path, monkeypatch):  # noqa: F811
    from pathlib import Path
    (tmp_path / "home" / "Downloads").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    a, url = app
    a.aura.model("main").steps = [call("write_file", path="Marigold.txt", text="hi"), "Wrote it."]
    a.aura.do("Write to Marigold")
    h = browse
    h.page.goto(f"{url}/#{a.secret}")
    h.tap("Write to Marigold")
    h.tap("Save the steps to find a fault")
    h.has("It stays on this computer")
    h.tap('"Look inside"')
    h.has('"kind": "about"')
    assert "Marigold" not in h.js("document.querySelector('.qu pre').innerText")
    h.tap('"Everything instead')
    h.has("Save everything? This is private")
    h.tap('"Back"')
    h.has("It stays on this computer")
    (tmp_path / "export.jpg").write_bytes(h.page.picture().data)
    h.tap('"Save"')
    h.has("Nothing was sent")
    f, = (tmp_path / "home" / "Downloads").iterdir()
    assert f.suffix == ".txt" and "Marigold" not in f.read_text(encoding="utf-8")


def test_a_listing_of_files_does_not_give_the_company_away(monkeypatch):
    """`ls -l` on a company's computer names its network as the group of every file."""
    from aura import check
    line = r"-rw-r--r--  1 sam  ACMEINC\Domain Users  39 Jan  1 05:47 inbox, and acmeinc again, by Sam Example"
    assert "ACME" not in check.scrub(line).split("inbox")[0]
    monkeypatch.setattr(check, "_ties", lambda: ("ACMEINC", "Sam Example"))
    for text in (line, json.dumps(line), json.dumps(json.dumps(line))):
        got = check.scrub(text)
        assert "acme" not in got.lower() and "Sam Example" not in got and "Jan  1 05:47 inbox" in got
    assert json.loads(check.scrub(json.dumps("Call us\nsam@example.test\n\tor ruth@example.test"))) == "Call us\n<address>\n\tor <address>"
