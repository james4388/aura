"""Finding earlier jobs and documents again by their words."""

import os
import time

from aura.lab import papers
from aura.recall import Recall
from aura.tools import before, files
from helpers import call


def test_an_earlier_job_is_found_and_read_in_full(make):
    a = make(call("write_file", path="fence.md", text="cedar"), "The fence needs 14 boards of cedar.", call("look_back", words="boards fence"), "It was 14.")
    first = a.do("Work out how many boards the front fence needs")
    r = a.new_run("How many boards was that again?")
    r.execute()
    seen = next(x.text for t in r.turns for x in t.results)
    assert first.run in seen and "14 boards" in seen and "<outside" in seen and r.id not in seen
    full = before.look_back(r, job=first.run)
    assert "The answer:\nThe fence needs 14 boards" in full and "write_file" in full and "fence.md" in full
    assert "Nothing from before" in before.look_back(r, words="submarine")


def test_documents_are_found_by_what_they_said_and_not_by_their_name(make):
    a = make()
    r = a.new_run("Read them")
    for n, say in enumerate(["Dogs are welcome in the yard.", "The boiler is serviced in March.", "Nothing here."]):
        (r.folder / f"scan{n}.docx").write_bytes(papers.docx([f"# Paper {n}", say]))
        files.read_file(r, f"scan{n}.docx")
    (r.folder / "note.txt").write_text("Đường đi Huế, gặp Łukasz lúc chín giờ", encoding="utf-8")
    files.read_file(r, "note.txt")
    find = lambda w: [os.path.basename(h["ref"]) for h in a.recall.find(w)]
    assert find("when is the boiler serviced") == ["scan1.docx"] and find("dog")[0] == "scan0.docx"
    assert find("duong hue") == find("Đường") == find("lukasz") == ["note.txt"]
    # a change is taken in, and a file that was thrown away is thrown away here too
    (r.folder / "scan1.docx").write_bytes(papers.docx(["# Paper 1", "The boiler was sold."]))
    files.read_file(r, "scan1.docx")
    assert find("serviced March") == [] and find("boiler") == ["scan1.docx"]
    (r.folder / "scan1.docx").unlink()
    assert find("boiler") == [] and not a.store.all("SELECT * FROM known_words WHERE known_words MATCH 'boiler'")


def test_most_of_the_words_beat_one_rare_one(make):
    k = make().recall
    k._keep("job", "a", "", [("", "Sort the photos of the harbour", "Done.")])
    k._keep("job", "b", "", [("", "Zanzibar", "Zanzibar zanzibar.")])
    k._keep("job", "c", "", [("", "Photos", "None from Zanzibar.")])
    assert [h["ref"] for h in k.find("photos of the harbour, not zanzibar")][0] == "a"
    assert k.find('") OR * NEAR( " ; --') == [] and k.find("") == []


def test_it_can_be_forgotten_and_switched_off(make, tmp_path):
    a = make()
    a.recall._keep("job", "a", "", [("", "Order seeds", "sk-ant-api03-abcdefghijklmnopqrstuvwxyz0123456789 is the key")])
    assert "sk-ant" not in str(a.store.all("SELECT body FROM known_words"))
    assert a.recall.forget("a") == 1 and a.recall.find("seeds") == []
    off = Recall(a.store, on=False)
    (tmp_path / "x.txt").write_text("tulips")
    off.document(tmp_path / "x.txt", "", [("", "tulips")])
    assert off.find("tulips") == []
    a.cfg.remember = False
    assert "look_back" not in a.new_run("x").tools


def test_jobs_from_before_this_was_here_are_taken_in_once(make):
    a = make()
    a.store.start_run("old", "Find a plumber", "m", None, [])
    a.store.set_run("old", status="done", answer="Ortiz, on Monday", ended=time.time())
    a.store._db.execute("PRAGMA user_version=0")
    assert [h["ref"] for h in Recall(a.store).find("ortiz")] == ["old"]
    a.recall.forget()
    assert Recall(a.store).find("ortiz") == []
