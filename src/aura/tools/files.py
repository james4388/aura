"""Files in the workspace and in the folders the person has given."""

from __future__ import annotations

import fnmatch
import os
import re
import shutil
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .. import hearing, opened
from ..gate import DELETE, OWN, READ_OUTSIDE, SECRETS, WRITE_OUTSIDE, inside, secret_place
from ..models import Image
from . import document
from .base import SKIP, Out, Tool, ToolError, b, clip, i, rel, s

if TYPE_CHECKING:
    from ..loop import Run

PICTURES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}


#: How a file starts that has two bytes for each letter, as some Windows programs write them.
NOTES = {".txt", ".md", ".rst", ".org", ""}         # text that people write; code and data are not worth finding again by their words
WIDE = (b"\xff\xfe", b"\xfe\xff")
#: A web page is text to a job that writes one, so it is shown as it is written; its parts are there when asked for.
HTML = {".html", ".htm", ".xhtml"}
ARCHIVES = {".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz"}


def resolve(run: "Run", path: str) -> Path:
    p = Path(path).expanduser()
    return (p if p.is_absolute() else run.folder / p).resolve()


def place(run: "Run", path: str) -> tuple[Path, str]:
    """The file, and the way inside it when it is a file in a zip or an attachment of a mail."""
    p = resolve(run, path)
    return (p, "") if "open-files" in run.without else opened.split(p)


def guarded(run: "Run", p: Path) -> set[str]:
    """What no setting opens: Aura's own settings and records, and places where keys are kept."""
    home = run.cfg.home.resolve()
    return ({OWN} if p == home or home in p.parents else set()) | ({SECRETS} if secret_place(str(p)) else set())


def _read_risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    p = place(run, a.get("path", "."))[0]
    return f"Read {resolve(run, a.get('path', '.'))}", set() if inside(p, [*run.may_read(), *run.given]) else {READ_OUTSIDE} | guarded(run, p), ""


def _write_risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    p = resolve(run, a["path"])
    risks = set() if inside(p, run.may_write()) else {WRITE_OUTSIDE}
    if run.cfg.home.resolve() in p.parents:
        risks |= {WRITE_OUTSIDE, OWN}             # Aura's own settings, lessons and records
    elif risks:
        risks |= guarded(run, p)
    text = a.get("text", a.get("new", ""))
    return f"Write {p}", risks, clip(str(text), 1500)


def read_file(run: "Run", path: str, start: int = 1, lines: int = 400, part: str = "") -> Out | str:
    p, rest = place(run, path)
    if p.is_dir():
        return list_files(run, path)
    if not p.exists():
        near = sorted((x.name for x in p.parent.iterdir()), key=lambda n: -_alike(n, p.name))[:5] if p.parent.is_dir() else []
        raise ToolError(f"there is no file {path}." + (f" In that folder: {', '.join(near)}" if near else ""))
    run.seen_files[p] = p.stat().st_mtime_ns
    whole = "open-files" not in run.without
    if whole and (rest or opened.is_document(p) and p.suffix.lower() not in HTML or part and p.suffix.lower() in {*HTML, ".csv", ".tsv"} or p.suffix.lower() in {".csv", ".tsv"} and p.stat().st_size > document.budget(run)):
        return document.read(run, path, p, rest, part, start, lines)
    if p.suffix.lower() in PICTURES:
        return Out(f"{path} ({p.stat().st_size:,} bytes)", [Image(p.read_bytes(), PICTURES[p.suffix.lower()])])
    raw = p.read_bytes()
    if b"\0" in raw[:4000] and raw[:2] not in WIDE:
        return f"{path} is not text ({len(raw):,} bytes). Use a command or a script to open it."
    all_lines = _text(raw).splitlines()
    if p.suffix.lower() in NOTES and len(raw) < 2_000_000:
        run.aura.recall.document(p, "", [("", "\n".join(all_lines))])
    got = all_lines[max(0, start - 1): max(0, start - 1) + lines]
    if whole:                                        # as much as this model has room for, in whole lines
        size, most = 0, min(40_000, document.budget(run))
        for n, x in enumerate(got):
            size += min(len(x), 2000) + 1
            if size > most and n:
                got = got[:n]
                break
    more = len(all_lines) - (start - 1) - len(got)
    if not got:
        return "(empty file)" if not all_lines else f"[There is nothing from line {start} on. The file has {len(all_lines)} lines]"
    # just what is in the file: line numbers in front were taken for part of the data
    told = f"[Lines {start} to {start + len(got) - 1} of {len(all_lines)}" + (f"; read on with start={start + len(got)}]" if more > 0 else "]") if more > 0 or start > 1 else ""
    return clip("\n".join(x[:2000] for x in got), 40_000) + (f"\n{told}" if told else "")


def _text(raw: bytes) -> str:
    return raw.decode("utf-16" if raw[:2] in WIDE else "utf-8", errors="replace")


def _alike(a: str, b_: str) -> int:
    return len(set(a.lower()) & set(b_.lower())) + 5 * (os.path.splitext(a)[1] == os.path.splitext(b_)[1])


def write_file(run: "Run", path: str, text: str, append: bool = False) -> str:
    p = resolve(run, path)
    if p.is_dir():
        raise ToolError(f"{path} is a folder")
    run.backup(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    existed = p.exists()
    with p.open("a" if append else "w", encoding="utf-8", newline="") as f:
        f.write(text)
    run.seen_files[p] = p.stat().st_mtime_ns
    return f"{'Added to' if append else 'Replaced' if existed else 'Made'} {rel(p, run.folder)} ({p.stat().st_size:,} bytes)"


def edit_file(run: "Run", path: str, old: str, new: str, every: bool = False) -> str:
    p = resolve(run, path)
    if not p.is_file():
        raise ToolError(f"there is no file {path}")
    if p not in run.seen_files:
        raise ToolError(f"read {path} first, so the change is made to what is really there")
    if run.seen_files[p] != p.stat().st_mtime_ns:
        raise ToolError(f"{path} changed since you read it. Read it again, then make the change")
    text = p.read_bytes().decode("utf-8")
    n = text.count(old) if old else 0
    if n == 0:
        raise ToolError("the old text isn't in the file exactly as you wrote it. Read the file again and copy it")
    if n > 1 and not every:
        raise ToolError(f"the old text is there {n} times. Give more of what is around it, or set every=true")
    run.backup(p)
    p.write_bytes((text.replace(old, new) if every else text.replace(old, new, 1)).encode("utf-8"))
    run.seen_files[p] = p.stat().st_mtime_ns
    return f"Changed {n if every else 1} place(s) in {rel(p, run.folder)}"


def list_files(run: "Run", path: str = ".", match: str = "", deep: bool = False) -> str:
    p = resolve(run, path)
    if not p.is_dir():
        raise ToolError(f"there is no folder {path}")
    rows: list[str] = []
    for root, dirs, files in os.walk(p):
        dirs[:] = sorted(d for d in dirs if d not in SKIP)
        here = Path(root)
        if not deep:
            rows += [f"{d}/" for d in dirs]
            dirs[:] = []
        for f in sorted(files):
            r = rel(here / f, p)
            if not match or fnmatch.fnmatch(f, match) or fnmatch.fnmatch(r, match):
                try:
                    st = (here / f).stat()
                    rows.append(f"{r}\t{st.st_size:,} bytes\t{time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}")
                except OSError:
                    rows.append(r)
        if len(rows) > 500:
            return "\n".join(rows[:500]) + "\n[more than 500; narrow it with match or path]"
    return "\n".join(rows) or "(nothing here)"


def find_text(run: "Run", pattern: str, path: str = ".", match: str = "") -> str:
    try:
        rx = re.compile(pattern, re.I)
    except re.error as e:
        raise ToolError(f"that pattern isn't a valid regular expression: {e}") from None
    (p, rest), rows = place(run, path), []
    docs, notes, silent, spent = "open-files" not in run.without, [], 0, time.monotonic()
    if docs and (rest or p.is_file() and (opened.is_document(p) and p.suffix.lower() not in HTML)):
        rows, note = document.find(run, p, rest, rx)
        return "\n".join(x for x in ([run.outside(path, "\n".join(rows))] if rows else ["No matches."]) + [note] if x)
    files = [p] if p.is_file() else (Path(r) / f for r, ds, fs in os.walk(p) if not _prune(ds) for f in sorted(fs))
    for f in files:
        if match and not fnmatch.fnmatch(f.name, match):
            continue
        if docs and f.suffix.lower() in opened.DOCUMENTS - HTML - ARCHIVES:
            if hearing.is_media(f) and not hearing.heard(run.cfg, f):
                silent += 1
                continue
            if time.monotonic() - spent > 40:
                notes.append(rel(f, run.folder))
                continue
            try:
                got, note = document.find(run, f, "", rx, 10)
            except ToolError:
                continue
            rows += got
            notes += [note] if note.startswith("[" + rel(f, run.folder)) else []
            if len(rows) >= 200:
                break
            continue
        try:
            if f.stat().st_size > 5_000_000:
                continue
            raw = f.read_bytes()
        except OSError:
            continue
        if b"\0" in raw[:2000] and raw[:2] not in WIDE:
            continue
        for n, line in enumerate(_text(raw).splitlines(), 1):
            if rx.search(line):
                rows.append(f"{rel(f, run.folder)}:{n}: {line.strip()[:300]}")
                if len(rows) >= 200:
                    return "\n".join(rows) + "\n[stopped at 200 matches; narrow the search]"
    late = [n for n in notes if not n.startswith("[")]
    more = [n for n in notes if n.startswith("[")] + ([f"[There was no time to search {', '.join(late[:10])}{' and more' if len(late) > 10 else ''}. Search them one at a time.]"] if late else [])
    more += [f"[{silent} sound or video file{'s' if silent > 1 else ''} there {'were' if silent > 1 else 'was'} not listened to yet, so not searched.]"] if silent else []
    return "\n".join([*rows, *more]) if rows else "\n".join(["No matches.", *more])


def _prune(dirs: list[str]) -> bool:
    dirs[:] = sorted(d for d in dirs if d not in SKIP)
    return False


def move_file(run: "Run", path: str, to: str) -> str:
    src, dst = resolve(run, path), resolve(run, to)
    if not src.exists():
        raise ToolError(f"there is no file or folder {path}")
    if dst.is_dir():
        dst = dst / src.name
    if dst.exists():
        raise ToolError(f"{to} already exists. Pick another name, or delete that one first")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(src), str(dst))
    return f"Moved {rel(src, run.folder)} to {rel(dst, run.folder)}"


def _move_risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    x, y = resolve(run, a["path"]), resolve(run, a["to"])
    return f"Move {x} to {y}", set() if inside(x, run.may_write()) and inside(y, run.may_write()) else {WRITE_OUTSIDE} | guarded(run, x) | guarded(run, y), ""


def delete_file(run: "Run", path: str) -> str:
    """Never really deletes: the thing goes to Aura's trash, from where it can come back."""
    p = resolve(run, path)
    if not p.exists():
        raise ToolError(f"there is no file or folder {path}")
    if p == run.folder or p == run.cfg.workspace:
        raise ToolError("that is the workspace itself")
    trash = run.cfg.home / "trash" / run.id
    trash.mkdir(parents=True, exist_ok=True)
    dst = trash / f"{len(list(trash.iterdir())):03d}-{p.name}"
    shutil.move(str(p), str(dst))
    return f"Moved {rel(p, run.folder)} to Aura's trash ({dst})"


def _delete_risk(run: "Run", a: dict[str, Any]) -> tuple[str, set[str], str]:
    p = resolve(run, a["path"])
    own = inside(p, [run.folder]) and p in run.made
    return f"Delete {p}", set() if own else {DELETE}, "It goes to Aura's trash and can come back."


TOOLS = [
    Tool("read_file", "Open a file: text, PDF, Word, Excel, slides, picture, video, saved mail, zip and more. A big one gives an overview first; then ask for the part you need.",
         {"path": s("File, relative to your folder or absolute. A file in a zip or mail: all.zip/inside.pdf"), "part": s("Of a document: page, slide or section, like 12 or 12-15, or a sheet's name"),
          "start": i("First line or row, default 1"), "lines": i("How many, default 400")},
         read_file, ["path"], reads=True, risk=_read_risk),
    Tool("ask_table", "Work something out over all rows of a table (Excel, CSV). read_file shows its tables and columns first.",
         {"path": s("File"), "sql": s("One SQLite SELECT, like SELECT region, SUM(num(amount)) FROM t1 WHERE void IS NULL GROUP BY region. t1 is the first sheet. num() makes a number of text like $1,200.50. "
                                      "The column row is the row's number in the file"), "header": i("The row with the names of the columns, only if it was found wrong")},
         document.ask_table, ["path", "sql"], reads=True, risk=_read_risk),
    Tool("listen", "Get the words said in a sound or video file, with times. read_file tells how long it is, and shows pictures of a video.",
         {"path": s("File"), "start": s("From when, like 12:30. Default the start"), "end": s("Until when. Default the end"), "language": s("Two letters, like vi, only if it was heard as the wrong language")},
         document.listen, ["path"], reads=True, risk=document.listen_risk),
    Tool("write_file", "Make a file or replace one with new text.",
         {"path": s("File"), "text": s("The whole text"), "append": b("Add to the end instead")}, write_file, ["path", "text"], risk=_write_risk),
    Tool("edit_file", "Change part of a file you have read. `old` must match exactly.",
         {"path": s("File"), "old": s("Text there now"), "new": s("Text to put there"), "every": b("Change every match")},
         edit_file, ["path", "old", "new"], risk=_write_risk),
    Tool("list_files", "List a folder.", {"path": s("Folder, default yours"), "match": s("Only names like *.csv"), "deep": b("Include folders inside it")},
         list_files, reads=True, risk=_read_risk),
    Tool("find_text", "Search inside files with a regular expression, documents too.",
         {"pattern": s("What to look for"), "path": s("File or folder"), "match": s("Only files like *.py")}, find_text, ["pattern"], reads=True, risk=_read_risk),
    Tool("move_file", "Move or rename a file or folder.", {"path": s("From"), "to": s("To")}, move_file, ["path", "to"], risk=_move_risk),
    Tool("delete_file", "Delete a file or folder (it goes to Aura's trash).", {"path": s("What to delete")}, delete_file, ["path"], risk=_delete_risk),
]
#: Without documents, as they were before: for the lab, to see whether opening them helps.
OLD_TOOLS = [Tool("read_file", "Read a text file, or look at a picture.",
                  {"path": s("File, relative to your folder or absolute"), "start": i("First line, default 1"), "lines": i("How many, default 400")}, read_file, ["path"], reads=True, risk=_read_risk),
             *(t for t in TOOLS if t.name not in ("read_file", "ask_table", "listen"))]
