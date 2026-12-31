"""Sound and video files: how long they are, what is in them, and the words that are said, worked out on this computer.

The words come from Whisper (MIT licence), a speech model that knows about 100
languages, run by whisper.cpp in a walled process (``hear.py``). The model is a
file of its own, fetched once from Hugging Face after the person said yes, one
fixed version, checked by its fingerprint. What was heard is kept, so nothing is
listened to twice. Sound never leaves the computer.
"""

from __future__ import annotations

import hashlib
import json
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import opened


if TYPE_CHECKING:
    from .config import Config
    from .loop import Run

HEAR = Path(__file__).with_name("hear.py")
WHERE = "https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/"
#: Name in the settings: the file, its size and its SHA-256.
MODELS = {"small": ("ggml-small-q5_1.bin", 190_085_487, "ae85e4a935d7a567bd102fe55afc16bb595bdb618e11b2fc7591bc08120411bb"),
          "large": ("ggml-large-v3-turbo-q5_0.bin", 574_041_195, "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2")}
SOUND = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".aiff", ".aif", ".amr", ".wma", ".caf"}
VIDEO = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv"}
PIECE = 300                                          # seconds heard at a time
_fetching = threading.Lock()
_one = threading.Lock()                              # one at a time: it takes all the computer has


def is_media(p: Path) -> bool:
    return p.suffix.lower() in SOUND | VIDEO


def clock(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t // 60 % 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def seconds(x: str) -> float:
    """1:30, 01:02:03, 90 or 90s."""
    x = x.strip().lower().rstrip("s")
    try:
        t = 0.0
        for n in x.split(":"):
            t = t * 60 + float(n)
        return t
    except ValueError:
        raise ValueError(f"{x!r} is no time. Write it like 12:30") from None


# -- the speech model ----------------------------------------------------------------------------------

def _which(cfg: "Config") -> tuple[str, int, str]:
    return MODELS.get(cfg.speech, MODELS["small"])


def model(cfg: "Config") -> Path:
    return cfg.home.resolve() / "speech" / _which(cfg)[0]


def ready(cfg: "Config") -> bool:
    name, size, _ = _which(cfg)
    p = model(cfg)
    return p.exists() and p.stat().st_size == size


def fetch(cfg: "Config", stop: Any = None) -> None:
    name, size, sha = _which(cfg)
    with _fetching:
        if not ready(cfg):
            _fetch(model(cfg), name, size, sha, stop)


def _fetch(to: Path, name: str, size: int, sha: str, stop: Any) -> None:
    import httpx2
    h, got = hashlib.sha256(), 0
    to.parent.mkdir(parents=True, exist_ok=True)
    part = to.with_name(name + ".part")
    try:
        with httpx2.stream("GET", WHERE + name, timeout=60, follow_redirects=True) as r, part.open("wb") as f:
            r.raise_for_status()
            for bit in r.iter_bytes(1 << 20):
                if stop is not None and stop.is_set():
                    raise RuntimeError("stopped")
                f.write(bit)
                h.update(bit)
                got += len(bit)
                if got > size:
                    break
        if h.hexdigest() != sha:
            raise RuntimeError("the speech model that came isn't the one expected, so it was thrown away")
        part.replace(to)
    except httpx2.HTTPError as e:
        raise RuntimeError(f"the speech model couldn't be fetched: {e}") from None
    finally:
        part.unlink(missing_ok=True)


# -- what is in a file --------------------------------------------------------------------------------------

def _ask(run: "Run", p: Path, q: dict[str, Any], wait: float = 90, more: tuple[Path, ...] = ()) -> dict[str, Any]:
    raw = opened._behind(run.sandbox, [sys.executable, "-I", str(HEAR), json.dumps({"path": str(p), **q})], [p, HEAR, *more], run.stop_event, wait)
    try:
        got = json.loads(raw)
    except ValueError:
        got = {"cant": "it took too long, or needed too much memory" if not raw else "what came back can't be read"}
    if "cant" in got:
        raise opened.CantOpen(got["cant"])
    return got


def _memory(cfg: "Config", p: Path) -> Path:
    s = p.stat()
    return cfg.home / "heard" / (hashlib.sha256(f"{p}/{s.st_mtime_ns}/{s.st_size}/{_which(cfg)[0]}".encode()).hexdigest()[:24] + ".json")


def heard(cfg: "Config", p: Path) -> bool:
    return _memory(cfg, p).exists()


def look(run: "Run", p: Path) -> dict[str, Any]:
    """The file in the shape every document has: parts of five minutes each, with the words heard so far."""
    a = _ask(run, p, {"do": "about"})
    long, known = a["seconds"], {}
    f = _memory(run.cfg, p)
    if f.exists():
        known = json.loads(f.read_text(encoding="utf-8"))
    parts = []
    for n in range(max(1, int((long + PIECE - 1) // PIECE))):
        at, to = n * PIECE, min((n + 1) * PIECE, long)
        said = known.get(str(n)) if str(n) in known else [x for x in a["said"] if at <= x[0] < at + PIECE] or None
        parts.append({"name": f"{clock(at)} to {clock(to)}", "text": lines(said or []), "said": said, "at": at, "to": to, **({"unheard": True} if said is None and a["sound"] else {})})
    kind = "video" if a["video"] else "sound recording"
    notes = ["The words are its own subtitles"] if a["said"] and not known else []
    return {"kind": "media", "called": kind, "bytes": p.stat().st_size, "name": p.name, "unit": "part", "parts": parts, "contents": [[t, clock(s), 1] for s, t in a["chapters"] if t], "notes": notes,
            "seconds": long, "video": a["video"], "sound": a["sound"], "tags": a["tags"], "title": a["tags"].get("title", "")}


def lines(said: list[list[Any]]) -> str:
    """A line for about every twenty seconds, with when it starts."""
    out: list[list[Any]] = []
    for t, text in said:
        if out and t - out[-1][0] < 20 and len(out[-1][1]) < 500:
            out[-1][1] += " " + text
        else:
            out.append([t, text])
    return "\n".join(f"[{clock(t)}] {text}" for t, text in out)


def hear(run: "Run", p: Path, d: dict[str, Any], which: list[int], language: str = "") -> None:
    """Listen to these parts, unless that was done before."""
    f = _memory(run.cfg, p)
    f.parent.mkdir(parents=True, exist_ok=True)
    for n in which:
        x = d["parts"][n]
        if not x.get("unheard"):
            continue
        with _one:
            if run.stop_event.is_set():
                return
            got = _ask(run, p, {"do": "hear", "start": x["at"], "end": x["to"], "model": str(model(run.cfg)), "language": language}, 900, (model(run.cfg),))
        x["said"], x["text"] = got["said"], lines(got["said"])
        del x["unheard"]
        known = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        known[str(n)] = got["said"]
        f.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")


def frames(run: "Run", p: Path, times: list[float]) -> dict[str, Any]:
    return _ask(run, p, {"do": "frames", "times": times})


__all__ = ["clock", "fetch", "frames", "hear", "heard", "is_media", "look", "model", "ready", "seconds"]
