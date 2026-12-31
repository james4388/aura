"""Files somebody gave, opened behind the wall.

``reader.py`` does the opening, as a program of its own that may read the one
file and nothing else that is yours: no writing, no internet, and limits on time
and memory. On a Mac and on Linux that is the same wall commands run behind. On
Windows it runs as a "low" program, which Windows lets change nothing, inside a
job with limits.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections import OrderedDict
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .models import Image
from .sandbox import clean_env

if TYPE_CHECKING:
    from .loop import Run
    from .sandbox import Sandbox

READER = Path(__file__).with_name("reader.py")
#: Read as they are, without the reader: everything else that ends in one of these is text or is found to be by looking.
DOCUMENTS = {".pdf", ".docx", ".docm", ".dotx", ".pptx", ".pptm", ".ppsx", ".potx", ".epub", ".odt", ".odp", ".ott", ".rtf", ".eml", ".emlx", ".msg", ".mbox", ".mht", ".mhtml", ".html", ".htm", ".xhtml",
             ".xlsx", ".xlsm", ".xlsb", ".xls", ".ods", ".xltx", ".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".doc", ".ppt",
             ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".aiff", ".aif", ".amr", ".wma", ".caf", ".mp4", ".mov", ".avi", ".mkv", ".webm", ".m4v", ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv"}
SECONDS = 90
_kept: OrderedDict[tuple, dict[str, Any]] = OrderedDict()
_lock = threading.Lock()


class CantOpen(Exception):
    pass


def split(p: Path) -> tuple[Path, str]:
    """``all.zip/in/a.pdf`` is a file in a file: the real one, and the way inside it."""
    if p.exists():
        return p, ""
    for up in p.parents:
        if up.is_file():
            return up, p.relative_to(up).as_posix()
        if up.is_dir():
            break
    return p, ""


def is_document(p: Path) -> bool:
    if p.suffix.lower() in DOCUMENTS:
        return True
    try:
        with p.open("rb") as f:
            head = f.read(4000)
    except OSError:
        return False
    return b"\0" in head and head[:2] not in (b"\xff\xfe", b"\xfe\xff") or head[:5] == b"%PDF-"


def ask(run: "Run", p: Path, rest: str = "", do: str = "read", **more: Any) -> dict[str, Any]:
    """The reader's answer. What a file holds is kept for a while, so a second look at it takes no time."""
    st = p.stat()
    key = (str(p), st.st_mtime_ns, st.st_size, rest)
    if do == "read":
        with _lock:
            if key in _kept:
                _kept.move_to_end(key)
                return _kept[key]
    from . import hearing
    got = hearing.look(run, p) if do == "read" and not rest and hearing.is_media(p) else _run(run.sandbox, p, {"path": str(p), "rest": rest, "do": do, **more}, run.stop_event)
    if "cant" in got:
        if do == "read" and sys.platform == "darwin" and "old Office" in got["cant"] and not rest and (text := _by_mac(run.sandbox, p, run.stop_event)):
            got = {"kind": "docx", "called": "Word document", "bytes": st.st_size, "name": p.name, "unit": "section", "parts": [{"name": "section 1", "text": text}], "contents": [], "notes": []}
        else:
            raise CantOpen(got["cant"])
    if do == "read":
        with _lock:
            _kept[key] = got
            while len(_kept) > 1 and sum(sum(len(x["text"]) for x in d.get("parts", [])) for d in _kept.values()) > 60_000_000 or len(_kept) > 200:
                _kept.popitem(last=False)
    return got


def pictures(got: dict[str, Any]) -> list[Image]:
    return [Image(base64.b64decode(x["data"]), x["type"]) for x in got["pictures"] if x["type"] in ("image/png", "image/jpeg")]


def _by_mac(sandbox: "Sandbox", p: Path, stop: Any) -> str:
    """macOS itself reads the old .doc."""
    raw = _behind(sandbox, ["/usr/bin/textutil", "-convert", "txt", "-stdout", str(p)], [p], stop)
    return re.sub(r"\n{3,}", "\n\n", raw.decode("utf-8", errors="replace")).strip()


def _run(sandbox: "Sandbox", p: Path, q: dict[str, Any], stop: Any) -> dict[str, Any]:
    raw = _behind(sandbox, [sys.executable, "-I", str(READER), json.dumps(q)], [p, READER], stop)
    try:
        return json.loads(raw)
    except ValueError:
        return {"cant": "it took too long, or needed too much memory" if not raw else "what the reader said about it can't be read"}


def _behind(sandbox: "Sandbox", argv: list[str], read: list[Path], stop: Any, seconds: float = 0) -> bytes:
    scratch = os.path.realpath(tempfile.mkdtemp(prefix="aura-read-"))
    try:
        env = clean_env(scratch) | {"TMPDIR": scratch, "TEMP": scratch, "TMP": scratch}
        if sys.platform == "win32":
            from .low import run_low
            return run_low(argv, env, scratch, seconds or SECONDS, stop)
        if sandbox.kind in ("seatbelt", "bwrap"):
            argv = sandbox.wrap(argv, Path(scratch), False, scratch, write=[], read=read)
        p = subprocess.Popen(argv, cwd=scratch, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        return wait(p, seconds or SECONDS, stop)
    except OSError as e:
        raise CantOpen(f"the reader didn't start ({e})") from None
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def wait(p: Any, seconds: float, stop: Any) -> bytes:
    """What it prints, until it ends, the time is up, or the person says stop."""
    import time
    got: list[bytes] = []
    t = threading.Thread(target=lambda: got.append(p.stdout.read(400_000_000)), daemon=True)
    t.start()
    end = time.monotonic() + seconds
    while t.is_alive() and time.monotonic() < end and not (stop is not None and stop.is_set()):
        t.join(0.05)
    late = t.is_alive()
    if p.poll() is None and late:
        p.kill()
    p.wait(timeout=10)
    t.join(2)
    return b"" if late else b"".join(got)
