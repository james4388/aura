"""Public benchmarks in Aura's lab, with a made-up one of a single page. The real one is fetched from its makers and isn't part of these tests."""

import json

import pytest
from helpers import FakeModel
from test_browser import chrome_path

from aura.lab import bench
from aura.lab.outside import fetch, miniwob
from aura.lab.jobs import Job, Task
from aura.lab.run import Lab
from aura.models import Call, Reply, Usage

CORE = """var core={EPISODE_MAX_TIME:10,EP_TIMER:null};Math.seedrandom=s=>{core.seed=s};var WOB_RAW_REWARD_GLOBAL=0;
core.startEpisode=()=>{const d=document.createElement('div');d.id='sync-task-cover';d.textContent='START';d.style='position:fixed;inset:0';document.body.append(d)};
core.startEpisodeReal=()=>{genProblem();core.EP_TIMER=setTimeout(()=>0,core.EPISODE_MAX_TIME)};
core.endEpisode=(r)=>{if(core.EP_TIMER===null)return;core.EP_TIMER=null;WOB_RAW_REWARD_GLOBAL=r;core.startEpisode()};"""
PAGE = """<!doctype html><title>Pick</title><script src="../core/core.js"></script><script>var genProblem=()=>{const w=core.seed%2?'left':'right';document.getElementById('query').textContent='Press the '+w+' button.';
for(const x of ['left','right'])document.getElementById(x).onclick=()=>core.endEpisode(x==w?1:-1)};onload=()=>core.startEpisode()</script><div id=query></div><button id=left>Left</button><button id=right>Right</button>"""


class Presser:
    """Opens the page and presses a button: the one it asks for, or always the left one."""
    name, context, vision, price = "presser", 100_000, False, (0.0, 0.0)

    def __init__(self, reads):
        self.reads, self.n, self.opened = reads, 0, 0

    def complete(self, system, turns, tools):
        self.n += 1
        names = {t.name for t in tools}
        assert "browser_script" not in names and "browser_mouse" in names
        last = turns[-1].results
        if self.n == 1 or last and not last[0].ok:       # a computer with too much to do can take longer than a page is given; then it opens it again
            self.opened += 1
            return Reply("", [Call("1", "browser_open", {"url": turns[0].text.split("Open ")[1].split(" and do")[0]})], "tools", usage=Usage(1, 1))
        page = last[0].text
        want = "Right" if self.reads and "Press the right" in page else "Left"
        ref = next(x for x in page.splitlines() if f'"{want}"' in x).split("[")[1].split("]")[0]
        return Reply("", [Call("2", "browser_click", {"ref": ref})], "tools", usage=Usage(1, 1))


@pytest.mark.skipif(not chrome_path(), reason="no Chrome here")
@pytest.mark.parametrize("reads", [True, False])
def test_a_task_scores_itself_once(make, tmp_path, monkeypatch, reads):
    root = tmp_path / "html"
    (root / "miniwob").mkdir(parents=True)
    (root / "core").mkdir()
    (root / "core" / "core.js").write_text(CORE)
    (root / "miniwob" / "pick.html").write_text(PAGE)
    (root / "miniwob" / "simon-says.html").write_text(PAGE)
    monkeypatch.setattr(miniwob, "files", lambda cfg: root)
    monkeypatch.setattr(miniwob, "ALL", 1)
    a = make(browser={"path": chrome_path()})
    asked = []
    lab = Lab(a, lambda j, s, k: asked.append(Presser(reads)) or asked[-1], model_name="presser", limit=0)
    jobs = miniwob.jobs(a.cfg)
    assert [j.about for j in jobs] == ["pick"]
    runs = bench.model(lab, jobs, 6, "miniwob@1", "outside")
    assert len(runs) == 6 and [r.steps for r in runs] == [m.n for m in asked], [(r.detail, r.trouble) for r in runs]
    assert all(m.n == m.opened + 1 for m in asked), "the model is asked again after the page has taken the answer"
    assert all(r.ok for r in runs) if reads else 0 < sum(r.ok for r in runs) < 6
    assert "Beside public scores" in bench.outside(lab, runs, 6) and "right in 6 of 6" in bench.outside(lab, runs, 6) or not reads
    assert len(bench.model(lab, jobs, 6, "miniwob@1", "outside")) == 6                    # it goes on where it was, and did all of them already
    rows = a.store.all("SELECT side, data FROM lab_runs")
    assert {r["side"] for r in rows} == {"outside"} and len(rows) == 6 and not a.store.all("SELECT * FROM lessons")
    assert not json.loads(rows[0]["data"]).get("void")


def test_only_the_very_file_is_used(tmp_path, monkeypatch):
    class Got:
        content = b"something else"

        def raise_for_status(self):
            pass
    monkeypatch.setattr(fetch.httpx2, "get", lambda *a, **k: Got())
    with pytest.raises(RuntimeError, match="isn't the file"):
        fetch.fetch("https://example.org/x.whl", "0" * 64, tmp_path / "x", ("a/",))
    assert not (tmp_path / "x").exists()


def test_office_tasks_get_their_files_and_are_scored(tmp_path, monkeypatch):
    """With made-up files: the real ones are fetched only when a person runs the benchmark."""
    import json

    import openpyxl

    from aura.config import Config
    from aura.lab.jobs import World
    from aura.lab.outside import osworld
    code, cfg = tmp_path / "code", Config(home=tmp_path / "h", workspace=tmp_path / "w")
    (code / "evaluation_examples/examples/libreoffice_calc").mkdir(parents=True)
    task = {"instruction": "Add up the rows.", "config": [{"type": "download", "parameters": {"files": [{"url": "u/book.xlsx", "path": "/home/user/Desktop/book.xlsx"}]}}, {"type": "open", "parameters": {}}],
            "evaluator": {"func": "compare_table", "result": {"type": "vm_file", "path": "/home/user/Desktop/book.xlsx", "dest": "book.xlsx"}, "expected": {"type": "cloud_file", "path": "u/gold.xlsx", "dest": "gold.xlsx"}}}
    (code / "evaluation_examples/examples/libreoffice_calc/abcdef12-0.json").write_text(json.dumps(task))
    book = tmp_path / "book.xlsx"
    openpyxl.Workbook().save(book)
    monkeypatch.setattr(osworld, "files", lambda cfg: code)
    monkeypatch.setattr(osworld, "get", lambda cfg, url: book)
    monkeypatch.setattr(osworld, "TASKS", {"calc": "abcdef12"})
    monkeypatch.setattr(osworld, "ALL", 1)
    seen = []
    monkeypatch.setattr(osworld, "compare", lambda cfg, d, folder: (seen.append(folder), (0.5, "half of it"))[1])
    job, = osworld.jobs(cfg)
    folder = tmp_path / "job"
    folder.mkdir()
    t = job.build(World(folder, None), "outside")
    assert t.goal.startswith("Add up the rows.\n\nThe file this is about is Desktop/book.xlsx") and (folder / "Desktop/book.xlsx").exists()
    assert t.check("") == "OSWorld's code gives it 0.5 of 1: half of it" and seen == [folder]
    assert osworld.sound(cfg, lambda s: None) == {"osworld-calc-abcdef12": (0.5, 0.5)}


def test_a_file_is_also_right_once_libreoffice_has_saved_it(tmp_path, monkeypatch):
    """OSWorld's answers went through LibreOffice, which changes some things by itself. What it can do alone doesn't count."""
    from aura.lab.outside import osworld
    d = {"config": [{"type": "download", "parameters": {"files": [{"url": "u", "path": "/home/user/a.pptx"}]}}], "evaluator": {"func": "f", "result": {"type": "vm_file", "path": "/home/user/a.pptx"}, "expected": {}}}
    start, mine = tmp_path / "start", tmp_path / "a.pptx"
    start.write_bytes(b"start")
    right = set()
    monkeypatch.setattr(osworld, "get", lambda cfg, url: start)
    monkeypatch.setattr(osworld, "compare", lambda cfg, d, folder: (float((folder / "a.pptx").read_bytes() in right), "no"))

    class Saves:
        def save(self, f):
            if f.read_bytes() == b"odd":
                raise RuntimeError("no such format")
            f.write_bytes(f.read_bytes() + b", saved")
    for work, good, office, want in ((b"done", b"done", Saves(), (1, "no", False)), (b"done", b"done, saved", Saves(), (1, "", True)), (b"done", b"done, saved", None, (0, "no", False)), (b"start", b"start, saved", Saves(), (0, "no", False)), (b"odd", b"x", Saves(), (0, None, False))):
        mine.write_bytes(work)
        right.clear()
        right.add(good)
        monkeypatch.setattr(osworld, "office", office)
        got = osworld.judge(None, d, tmp_path)
        assert got[0] == want[0] and got[2] == want[2] and (want[1] is None and "no such format" in got[1] or got[1] == want[1])
        assert mine.read_bytes() == work                         # the file itself stays as Aura left it


def test_a_task_that_cannot_be_set_up_is_left_out_and_many_end_it(make):
    """A public task's files come from the net. One that can't be fetched must not take the whole test down with it."""
    said = []
    lab = Lab(make(), lambda j, s, k: FakeModel("done"), model_name="m", limit=0, say=said.append)

    def job(n, build=False, check=False):
        def make_it(w, split):
            if build:
                raise RuntimeError("no such file there")

            def look(_):
                if check:
                    raise RuntimeError("the scoring code broke")
                return ""
            return Task("Do nothing.", look)
        return Job(f"x-{n}", "outside", "files", make_it)
    runs = bench.model(lab, [job(1), job(2, build=True), job(3, check=True), job(4)], 1, "x@1", "outside")
    assert [r.job for r in runs] == ["x-1/outside", "x-4/outside"] and all(r.ok for r in runs) and lab.cut
    assert sum("not counted" in x for x in said) == 2 and any("no such file there" in x for x in said) and any("the scoring code broke" in x for x in said)
    said.clear()
    assert not bench.model(lab, [job(n, build=True) for n in range(10, 20)], 1, "x@2", "outside") and sum("not counted" in x for x in said) in (4, 5)
