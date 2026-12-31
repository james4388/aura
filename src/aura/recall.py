"""What Aura did and read before, found again by words.

Two kinds of thing are kept in Aura's own database: each finished job, with what
was asked, said and answered, and the text of the documents it opened. Nothing
is read for this that a job didn't need anyway, and nothing leaves the computer.
It is an ordinary word index (SQLite's own), not a guess at what is alike: the
model tries other words when the first bring nothing.
"""

from __future__ import annotations

import re
import time
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .trace import redact

if TYPE_CHECKING:
    from .loop import Run
    from .store import Store

SCHEMA = """
CREATE TABLE IF NOT EXISTS known (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ref TEXT NOT NULL, part TEXT NOT NULL DEFAULT '', stamp TEXT NOT NULL DEFAULT '', at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS known_ref ON known(kind, ref);
CREATE VIRTUAL TABLE IF NOT EXISTS known_words USING fts5(title, body, plain, tokenize="unicode61 remove_diacritics 2");
"""
PIECE, MOST_OF_ONE, MOST_PIECES = 3000, 600_000, 400
#: Letters that aren't a plain letter with a mark on it, so taking the marks off isn't enough to find them.
_PLAIN = str.maketrans({"đ": "d", "Đ": "D", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "ß": "s", "æ": "a", "œ": "o"})
#: Words in a question that say nothing about what is looked for.
_SMALL = frozenset("a an and are as at be by did do does for from had has have how i in is it last me my of on or our that the their them then this time to was we were what when where which who with you your".split())


def _plain(text: str) -> str:
    """The words that hold such letters, written without them."""
    return " ".join(w.translate(_PLAIN) for w in set(re.findall(r"\w*[đĐøØłŁßæœ]\w*", text)))


def _pieces(text: str) -> list[str]:
    out, now = [], ""
    for line in text.splitlines():
        while len(line) > PIECE:
            out.append(now + line[:PIECE])
            now, line = "", line[PIECE:]
        if len(now) + len(line) > PIECE:
            out.append(now)
            now = ""
        now += line + "\n"
    return [x for x in [*out, now] if x.strip()]


class Recall:
    def __init__(self, store: "Store", on: bool = True) -> None:
        self.store, self.on = store, on
        with store._lock:
            store._db.executescript(SCHEMA)
            if on and not store._db.execute("PRAGMA user_version").fetchone()[0]:
                self.catch_up()
                store._db.execute("PRAGMA user_version=1")

    def catch_up(self) -> None:
        """Jobs from before this was here: what was asked and answered is in the database already."""
        for r in self.store.all("SELECT id, goal, answer, ended FROM runs WHERE parent IS NULL AND ended IS NOT NULL ORDER BY started DESC LIMIT 2000"):
            self._keep("job", r["id"], "", [("", r["goal"], r["answer"])], r["ended"])

    # -- keeping -------------------------------------------------------------------------------

    def job(self, run: "Run", rows: list[dict[str, Any]]) -> None:
        """A finished job: what was asked and said, what came of it, and the files it made."""
        if not self.on:
            return
        made = sorted({str(r["args"].get("path") or r["args"].get("to")) for r in rows if r["kind"] == "tool" and r.get("ok") and r["tool"] in ("write_file", "edit_file", "move_file") and isinstance(r.get("args"), dict)})
        said = [str(r["text"]) for r in rows if r["kind"] == "said"] + [f"{r['question']} {r['answer']}" for r in rows if r["kind"] == "question"]
        answer = run.outcome.answer if run.outcome else ""
        self._keep("job", run.root_id, "", [("", run.goal, "\n".join([*said, answer, *(["Files: " + ", ".join(made)] if made else [])]))])

    def document(self, p: Path, rest: str, parts: list[tuple[str, str]], more: str = "") -> None:
        """The text of a document that was opened. Kept once, and again when the file has changed. ``rest`` is for one inside a zip or a mail."""
        if not self.on:
            return
        try:
            s = p.stat()
        except OSError:
            return
        stamp, ref = f"{s.st_mtime_ns}/{s.st_size}/{more}", str(p / rest)
        if self.store.one("SELECT id FROM known WHERE kind='document' AND ref=? AND stamp=?", (ref, stamp)):
            return
        out, size = [], 0
        for name, text in parts:
            for piece in _pieces(text):
                if size > MOST_OF_ONE or len(out) >= MOST_PIECES:
                    break
                size += len(piece)
                out.append((name, (p / rest).name, piece))
        self._keep("document", ref, stamp, out)

    def _keep(self, kind: str, ref: str, stamp: str, pieces: list[tuple[str, str, str]], at: float = 0.0) -> None:
        s, now = self.store, at or time.time()
        with s._lock:
            self._drop(kind, ref)
            for part, title, body in pieces:
                title, body = redact(title), redact(body)
                n = s._db.execute("INSERT INTO known(kind,ref,part,stamp,at) VALUES(?,?,?,?,?)", (kind, ref, part, stamp, now)).lastrowid
                s._db.execute("INSERT INTO known_words(rowid,title,body,plain) VALUES(?,?,?,?)", (n, title, body, _plain(f"{title} {body}")))
            s._db.commit()

    def _drop(self, kind: str, ref: str) -> int:
        ids = [r["id"] for r in self.store.all("SELECT id FROM known WHERE kind=? AND ref=?", (kind, ref))]
        for n in ids:
            self.store._db.execute("DELETE FROM known_words WHERE rowid=?", (n,))
            self.store._db.execute("DELETE FROM known WHERE id=?", (n,))
        return len(ids)

    def forget(self, ref: str = "") -> int:
        """Take one job or document out, or everything. The file itself and the record of the job stay."""
        if not ref:
            with self.store._lock:
                self.store._db.execute("DELETE FROM known_words")
                n = self.store._db.execute("DELETE FROM known").rowcount
                self.store._db.commit()
            return n
        with self.store._lock:
            n = self._drop("job", ref) + self._drop("document", ref)
            self.store._db.commit()
        return n

    # -- finding -------------------------------------------------------------------------------

    def find(self, words: str, *, kind: str = "", most: int = 8, but: str = "") -> list[dict[str, Any]]:
        """The jobs and documents that hold most of these words, best first. A word also finds longer ones that start with it."""
        asked = [w for w in re.findall(r"\w+", words.lower()) if w not in _SMALL] or re.findall(r"\w+", words.lower())
        if not asked:
            return []
        terms = [t for w in dict.fromkeys(asked) for t in dict.fromkeys((w, w.translate(_PLAIN)))]
        q = " OR ".join(f'"{t}"' + ("*" if len(t) > 2 else "") for t in terms)
        rows = self.store.all("SELECT known.*, title, snippet(known_words, 1, '', '', ' … ', 40) AS bit, body, bm25(known_words, 3.0, 1.0, 1.0) AS far FROM known_words JOIN known ON known.id = known_words.rowid "
                              "WHERE known_words MATCH ?" + (" AND known.kind=?" if kind else "") + " AND known.ref!=? ORDER BY far LIMIT 200", (q, *([kind] if kind else []), but))
        for r in rows:                               # first by how many of the words are in it, then by how rare they are: one rare word shouldn't beat three that fit
            has = f"{r['title']} {r.pop('body')}".lower().translate(_PLAIN)
            r["has"] = sum(any(x.startswith(w.translate(_PLAIN)) for x in _marks_off(has)) for w in dict.fromkeys(asked))
        rows.sort(key=lambda r: (-r["has"], r["far"]))
        for ref in {r["ref"] for r in rows if r["kind"] == "document" and _thrown_away(Path(r["ref"]))}:       # the person got rid of it, so its text goes too
            self.forget(ref)
            rows = [r for r in rows if r["ref"] != ref]
        out: list[dict[str, Any]] = []
        for r in rows:
            if (old := next((x for x in out if x["ref"] == r["ref"]), None)):
                if len(old["also"]) < 5 and r["part"] and r["part"] not in (old["part"], *old["also"]):
                    old["also"].append(r["part"])
            elif len(out) < most:
                out.append({**r, "also": []})
        return out


def there(p: Path) -> Path | None:
    """What is left of the way to this file: the file, the zip or mail it is in, or the nearest folder."""
    try:
        return next((up for up in (p, *p.parents) if up.exists()), None)
    except OSError:
        return p


def _thrown_away(p: Path) -> bool:
    """The file is gone, and not just because its disk isn't plugged in."""
    left = there(p)
    if left is None or not left.is_dir() or left == p:
        return False
    return left == p.parent or p.parts[1] not in ("Volumes", "media", "mnt", "run", "net")


def _marks_off(text: str) -> set[str]:
    return set(re.findall(r"\w+", "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)))) | set(re.findall(r"\w+", text))
