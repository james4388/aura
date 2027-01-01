"""The office tasks of OSWorld, done to the files themselves.

OSWorld (Xie and others, 2024, Apache 2.0) has 369 tasks on a Linux desktop. 97
of them start from an Excel, PowerPoint or Word file and are scored by how a file
looks afterwards. Those are used here: Aura gets the file and the words of the
task, and OSWorld's own code compares the result with its answer. In OSWorld the
file is open in LibreOffice and is worked on with the mouse, so a score here says
how well Aura works with files, not with screens.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx2

from ..jobs import Job, Task, World
from .fetch import fetch

if TYPE_CHECKING:
    from ...config import Config
    from .office import Office

COMMIT = "d8fa07996d58e6d0b88932502716d91b6feb3f6a"
URL = f"https://codeload.github.com/xlang-ai/OSWorld/zip/{COMMIT}"
SHA = "9abfc7424ea05341d38cd82d858b17f6458c7212c6333a384c2ef044c65fe8b1"
#: The version of their files. The tasks name the newest; this is the one they were tried with here.
FILES = "e28460ae734cb1b33901d232cef8747c20ccd677"
#: What OSWorld's comparing code needs. It runs in a Python of its own, away from Aura's.
NEEDS = ("numpy", "pandas", "openpyxl", "python-docx", "python-pptx", "lxml", "cssselect", "rapidfuzz", "formulas", "xmltodict", "tldextract", "odfpy", "pdfplumber", "pyyaml", "pymupdf", "pypdf", "beautifulsoup4", "imagehash", "scikit-image", "opencv-python-headless", "pillow", "mutagen")
STEPS = 40
ALL = 97
KINDS = {"calc": ("Excel", 47), "impress": ("PowerPoint", 47), "writer": ("Word", 23)}
#: From OSWorld's own list of results it checked itself (verified results, December 2026): right answers in all its calc, impress and writer tasks.
PUBLIC = {"Intelligence-Indeed Agent": (46, 42.96, 22), "Pointer Agent, Opus 4.7": (43, 42.96, 21), "Claude Fable 5": (45, 37.9, 22), "Claude Opus 5": (45, 37.9, 22), "Holo3 35B": (40, 41.55, 18.97),
          "Qwen 3.7 Plus": (37, 40, 20), "Kimi K2.6": (38, 38.63, 17), "Claude Sonnet 4.6": (35, 33, 19.97), "Claude Sonnet 4.5": (34, 31.96, 18.97), "Kimi K2.5": (32, 30.96, 18),
          "CoAct-1": (33, 23.63, 17), "UI-TARS 2": (31, 26.5, 14), "Agent S2.5, o3": (28, 25.99, 11), "OpenCUA 72B": (17, 24.99, 13), "Claude 4 Sonnet": (15, 21.96, 14)}
#: The first letters of each task's number.
TASKS = {
    "calc": """
01b269ae 0326d92d 035f41ba 04d9aeaf 0a2e43bf 0cecd4f3 12382c62 1273e544 1334ca3e 1954cced 1d17d234 1de60575 1e8df695 21ab7b40 26a8440e 347ef137
357ef137 37608790 3a7c8185 3aaa4e37 4172ea6e 4188d3a4 42e0a640 4de54231 51719eea 51b11269 535364ea 6054afcb 7a4e4bc8 7e429b8d 7efeb4b1 8b1ce5f2
a9f325aa aa3a8974 abed40dc d681960f eb03d19a ecb0df7a f9584479""",
    "impress": """
04578141 05dd4c1d 08aced46 0a211154 15aece23 2b94c692 3161d64e 358aa0a7 39be0d19 3b27600c 455d3c66 4ed5abd0 57667013 5c1a6c3d 5cfb9197 5d901039
70bca0cc 73c99fb9 7ae48c60 7dbc52a6 841b50aa 8979838c 986fc832 9cf05d24 9ec204e4 a097acff a434992a a53f80cd ac1b39ff ac9bb6cb af23762e af2d657a
b8adbc24 bf4e9888 c82632a4 ce88f674 e4ef0baf ed43c15f edb61b14 f23acfd2""",
    "writer": """
0810415c 0a0faba3 0b17a146 0e47de2a 0e763496 3ef2b351 4bcb1253 6a33f9b9 6f81754e 72b810ef 8472fece 88fe4b2d 936321ce adf5e2c3 b21acd93 d53ff5ee
e246f6d8 e528b65e""",
}
HOME = "/home/user/"
GOLD = ("cloud_file", "local_file")
#: A few tasks are scored by how near a color or a place is, and a right answer that isn't to the hair gets a little under 1.
RIGHT = 0.9
KEPT = (".xlsx", ".pptx", ".docx")
_lock = threading.Lock()


def root(cfg: "Config") -> Path:
    return cfg.home.resolve() / "lab" / "osworld"


def files(cfg: "Config") -> Path:
    top = f"OSWorld-{COMMIT}/"
    return fetch(URL, SHA, root(cfg) / f"{COMMIT[:12]}-3", tuple(top + x for x in ("LICENSE", "desktop_env/evaluators/", "evaluation_examples/test_all.json", "evaluation_examples/examples/os/", "evaluation_examples/hf_patches/libreoffice_calc/30e3e107", *(f"evaluation_examples/examples/libreoffice_{k}/" for k in KINDS)))) / top


def get(cfg: "Config", url: str) -> Path:
    """One of their files, fetched once and kept. Some came with their code."""
    if not url.startswith("https://"):
        return files(cfg) / url
    url = url.replace("/resolve/main/", f"/resolve/{FILES}/")
    to = root(cfg) / "files" / hashlib.sha256(url.encode()).hexdigest()[:24] / Path(urllib.parse.unquote(url.rsplit("/", 1)[-1])).name
    with _lock:
        if to.exists():
            return to
        for wait in (2, 8, 0):                       # the server asks for patience now and then
            try:
                r = httpx2.get(url, timeout=120, follow_redirects=True)
                r.raise_for_status()
                break
            except httpx2.HTTPError as e:
                if not wait:
                    raise RuntimeError(f"couldn't fetch one of OSWorld's files: {e}") from None
                time.sleep(wait)
        to.parent.mkdir(parents=True, exist_ok=True)
        part = to.with_name(to.name + ".part")
        part.write_bytes(r.content)
        part.replace(to)
    return to


def _all(x: Any) -> list[Any]:
    return x if isinstance(x, list) else [x]


def _uv() -> str:
    for p in (shutil.which("uv"), Path.home() / ".local/bin/uv", Path.home() / ".local/bin/uv.exe", "/opt/homebrew/bin/uv", "/usr/local/bin/uv"):
        if p and Path(p).exists():
            return str(p)
    raise RuntimeError("OSWorld's comparing code needs uv, and it wasn't found")


def _python(args: list[str], cwd: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run([_uv(), "run", "-q", "--no-project", "--no-config", "--python", "3.12", *(x for n in NEEDS for x in ("--with", n)), "python", *args],
                              cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900, env={**os.environ, "PYTHONUTF8": "1", "VIRTUAL_ENV": ""})
    except subprocess.TimeoutExpired:
        raise RuntimeError("OSWorld's comparing code took over 15 minutes") from None


def ready(cfg: "Config") -> None:
    """Everything that is fetched only once, before the first task: nobody should wait for it in the middle of one, or find out after it that it can't be had."""
    files(cfg)
    with tempfile.TemporaryDirectory(prefix="aura-osworld-") as t:
        p = _python(["-c", "import cv2, docx, formulas, openpyxl, pptx, skimage"], t)
    if p.returncode:
        raise RuntimeError(f"the Python packages of OSWorld's comparing code couldn't be fetched: {p.stderr.strip()[-400:]}")


def compare(cfg: "Config", d: dict[str, Any], folder: Path) -> tuple[float, str]:
    """How right the files are by OSWorld's own code, from 0 to 1, and what it said."""
    want = {u: str(get(cfg, u)) for x in _all(d["evaluator"].get("expected") or {}) if x and x.get("type") in GOLD for u in _all(x["path"])}
    with tempfile.TemporaryDirectory(prefix="aura-osworld-") as t:
        q = Path(t) / "task.json"
        q.write_text(json.dumps({"evaluator": d["evaluator"], "folder": str(folder), "want": want, "code": str(files(cfg))}), encoding="utf-8")
        p = _python([str(Path(__file__).with_name("osworld_score.py")), str(q)], t)
    last = (p.stdout.strip().splitlines() or [""])[-1]
    try:
        got = json.loads(last)
        return float(got["score"]), str(got.get("said", ""))
    except (ValueError, KeyError, TypeError):
        raise RuntimeError(f"OSWorld's comparing code didn't answer: {(p.stderr or p.stdout)[-600:]}") from None


#: The LibreOffice that saves finished files before they are scored again. Set while a run needs it.
office: "Office | None" = None


def judge(cfg: "Config", d: dict[str, Any], folder: Path) -> tuple[float, str, bool]:
    """How right the files are: as they are, or once LibreOffice has opened and saved them, as OSWorld's own test has it. Also whether it took LibreOffice.

    LibreOffice alone can't make a task right: when a file nobody worked on comes out right that way, it doesn't count.
    """
    score, said = compare(cfg, d, folder)
    mine = [p for r in _all(d["evaluator"]["result"]) if r.get("type") == "vm_file" for p in _all(r["path"])]
    if score >= RIGHT or office is None or not any(_place(folder, p).suffix.lower() in KEPT and _place(folder, p).is_file() for p in mine):
        return score, said, False

    def saved(from_: Path | None) -> float:
        with tempfile.TemporaryDirectory(prefix="aura-osworld-") as t:
            if from_:
                for p in mine:
                    if _place(from_, p).is_file():
                        _place(Path(t), p).parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(_place(from_, p), _place(Path(t), p))
            else:
                _lay_out(cfg, d, Path(t))
            for p in mine:
                if (f := _place(Path(t), p)).suffix.lower() in KEPT and f.is_file():
                    office.save(f)                                                                   # type: ignore[union-attr]
            return compare(cfg, d, Path(t))[0]
    try:
        if (after := saved(folder)) >= RIGHT and saved(None) < RIGHT:
            return after, "", True
    except RuntimeError as e:                          # a file so odd that LibreOffice can't open it
        said += f"\n(LibreOffice couldn't save it: {str(e)[-200:]})"
    return score, said, False


def sound(cfg: "Config", say: Any) -> dict[str, tuple[float, float | None]]:
    """Each task's score with nothing done, and with OSWorld's own answer put in its place: what the comparing code is worth here."""
    out: dict[str, tuple[float, float | None]] = {}
    for j in jobs(cfg):
        got, said, e = [], "", _task(cfg, j)["evaluator"]
        both = list(zip(_all(e["result"]), _all(e.get("expected") or [])))
        ways = [w for w in ([[x] for x in both] if e.get("conj") == "or" else [both]) if any(x and x.get("type") in GOLD for _, x in w)]      # with "or", any one of their answers will do
        for answer in [[], *ways]:
            with tempfile.TemporaryDirectory(prefix="aura-osworld-") as t:
                j.build(World(Path(t), random.Random(0)), "outside")
                d = _task(cfg, j)
                for r, x in answer:
                    if x and x.get("type") == "cloud_file":
                        for p, u in zip(_all(r["path"]), _all(x["path"])):
                            _place(Path(t), p).parent.mkdir(parents=True, exist_ok=True)
                            shutil.copyfile(get(cfg, u), _place(Path(t), p))
                try:
                    score, said = compare(cfg, d, Path(t))
                except RuntimeError as x:
                    score, said = 0.0, str(x)
                got.append(score)
        theirs = max(got[1:]) if ways else None
        out[j.name.split("/")[0]] = (got[0], theirs)
        say(f"  {j.name.split('/')[0]:<28} nothing done {got[0]:g}, " + ("no answer of theirs to try" if theirs is None else f"their answer {theirs:g}" + (f"  ({' '.join(said.split())[-300:]})" if theirs < 1 else "")))
    return out


def _task(cfg: "Config", j: Job) -> dict[str, Any]:
    _, kind, i = j.family.split("-")
    return json.loads(next((files(cfg) / "evaluation_examples" / "examples" / f"libreoffice_{kind}").glob(f"{i}*.json")).read_text(encoding="utf-8"))


def _place(folder: Path, path: str) -> Path:
    return folder / path.removeprefix(HOME)


def _lay_out(cfg: "Config", d: dict[str, Any], folder: Path) -> list[str]:
    """The task's files as they are at the start."""
    there = []
    for c in d["config"]:
        for f in c["parameters"].get("files", []) if c["type"] == "download" else []:
            to = _place(folder, f["path"])
            to.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(get(cfg, f["url"]), to)
            there.append(to.relative_to(folder).as_posix())
    return there


def _build(cfg: "Config", d: dict[str, Any]) -> Any:
    def build(w: World, split: str) -> Task:
        there, more = _lay_out(cfg, d, w.folder), {}

        def check(_: str) -> str:
            score, said, more["resaved"] = judge(cfg, d, w.folder)
            return "" if score >= RIGHT else f"OSWorld's code gives it {score:g} of 1" + (f": {said}" if said else "")
        opened = there[0]
        return Task(f"{d['instruction'].strip()}\n\nThe file this is about is {opened}, in your folder" + (f", which also has {', '.join(there[1:])}" if there[1:] else "")
                    + ". I had it open in LibreOffice, but it's closed now: change the file itself and save it under the same name, unless I asked for another one. Where I say Desktop or /home/user, I mean that folder. "
                      "Don't ask me anything back.", check, more=more)
    return build


def jobs(cfg: "Config") -> list[Job]:
    code, out = files(cfg), []
    for kind, ids in TASKS.items():
        folder = code / "evaluation_examples" / "examples" / f"libreoffice_{kind}"
        for i in ids.split():
            f = next(folder.glob(f"{i}*.json"), None)
            if f is None:
                raise RuntimeError(f"OSWorld's task {i} isn't there")
            d = json.loads(f.read_text(encoding="utf-8"))
            out.append(Job(f"osworld-{kind}-{i}", "outside", "files", _build(cfg, d), rev=2, about=re.sub(r"\s+", " ", d["instruction"])[:120], most=STEPS))
    if len(out) != ALL:
        raise RuntimeError(f"there are {len(out)} tasks where there should be {ALL}")
    random.Random("osworld").shuffle(out)
    return out
