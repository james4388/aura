"""Aura's small database: tasks, runs, lessons and saved scripts, in one SQLite file."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY, parent INTEGER, run TEXT, title TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'todo',
  note TEXT NOT NULL DEFAULT '', created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, parent TEXT, goal TEXT NOT NULL, model TEXT, status TEXT NOT NULL, answer TEXT NOT NULL DEFAULT '',
  outcome TEXT, outcome_by TEXT, note TEXT NOT NULL DEFAULT '', steps INTEGER DEFAULT 0, tokens INTEGER DEFAULT 0,
  cost REAL DEFAULT 0, asked INTEGER DEFAULT 0, started REAL NOT NULL, ended REAL, tags TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS lessons (
  id INTEGER PRIMARY KEY, situation TEXT NOT NULL, advice TEXT NOT NULL, tags TEXT NOT NULL DEFAULT '[]',
  dropped TEXT NOT NULL DEFAULT '', run TEXT, evidence TEXT NOT NULL DEFAULT '[]', parents TEXT NOT NULL DEFAULT '[]',
  goal TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS uses (lesson INTEGER NOT NULL, run TEXT NOT NULL, ok INTEGER, at REAL NOT NULL, PRIMARY KEY (lesson, run));
CREATE TABLE IF NOT EXISTS verdicts (
  kind TEXT NOT NULL, item TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL, why TEXT NOT NULL DEFAULT '',
  data TEXT NOT NULL DEFAULT '{}', at REAL NOT NULL, PRIMARY KEY (kind, item, model));
CREATE TABLE IF NOT EXISTS lab_runs (
  id INTEGER PRIMARY KEY, trial TEXT NOT NULL, item TEXT NOT NULL, model TEXT NOT NULL, standin INTEGER NOT NULL, job TEXT NOT NULL,
  seed INTEGER NOT NULL, side TEXT NOT NULL, ok INTEGER NOT NULL, detail TEXT NOT NULL DEFAULT '', broke TEXT NOT NULL DEFAULT '',
  steps INTEGER, tokens INTEGER, cost REAL, seconds REAL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS scripts (
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, goal TEXT NOT NULL, params TEXT NOT NULL DEFAULT '[]',
  steps TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new', runs TEXT NOT NULL DEFAULT '[]', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS replays (
  run TEXT PRIMARY KEY, script TEXT NOT NULL, broke INTEGER NOT NULL DEFAULT 0, ok INTEGER, at REAL NOT NULL);
"""

TASK_STATUS = ("todo", "doing", "done", "blocked")


class Store:
    """Thread-safe: sub-agents and the app window share one connection behind a lock."""

    def __init__(self, path: str | Path) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            if str(path) != ":memory:":
                self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(SCHEMA)
            for col, kind in (("after", "TEXT NOT NULL DEFAULT '[]'"), ("helper", "TEXT NOT NULL DEFAULT ''")):       # what a line waits for, and the helper that does it
                if col not in {c["name"] for c in self._db.execute("PRAGMA table_info(tasks)")}:
                    self._db.execute(f"ALTER TABLE tasks ADD COLUMN {col} {kind}")
            for table in ("runs", "lab_runs"):       # added later: everything measured about a run, as JSON
                if "data" not in {c["name"] for c in self._db.execute(f"PRAGMA table_info({table})")}:
                    self._db.execute(f"ALTER TABLE {table} ADD COLUMN data TEXT NOT NULL DEFAULT '{{}}'")
            if "title" not in {c["name"] for c in self._db.execute("PRAGMA table_info(runs)")}:      # a short name for the job; the person's own words stay in goal
                self._db.execute("ALTER TABLE runs ADD COLUMN title TEXT NOT NULL DEFAULT ''")
            if "permission" not in {c["name"] for c in self._db.execute("PRAGMA table_info(runs)")}:      # how much the person wants to be asked in this one job
                self._db.execute("ALTER TABLE runs ADD COLUMN permission TEXT NOT NULL DEFAULT ''")
            self._db.commit()

    def all(self, sql: str, args: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, tuple(args)).fetchall()]

    def one(self, sql: str, args: Iterable[Any] = ()) -> dict[str, Any] | None:
        rows = self.all(sql, args)
        return rows[0] if rows else None

    def run(self, sql: str, args: Iterable[Any] = ()) -> int:
        """Write, and give back the new row's id (or the number of rows changed)."""
        with self._lock:
            cur = self._db.execute(sql, tuple(args))
            self._db.commit()
            return cur.lastrowid if sql.lstrip().upper().startswith("INSERT") else cur.rowcount

    # -- tasks ------------------------------------------------------------------

    def add_task(self, title: str, parent: int | None = None, run: str | None = None, note: str = "", after: Iterable[int] = (), helper: str = "") -> int:
        now = time.time()
        return self.run("INSERT INTO tasks(parent,run,title,note,created,updated,after,helper) VALUES(?,?,?,?,?,?,?,?)",
                        (parent, run, title.strip(), note, now, now, json.dumps(sorted(set(after))), helper))

    def set_task(self, task_id: int, status: str | None = None, note: str | None = None, title: str | None = None, helper: str | None = None) -> bool:
        if status is not None and status not in TASK_STATUS:
            raise ValueError(f"status must be one of {', '.join(TASK_STATUS)}")
        row = self.one("SELECT * FROM tasks WHERE id=?", (task_id,))
        if row is None:
            return False
        self.run("UPDATE tasks SET status=?, note=?, title=?, helper=?, updated=? WHERE id=?",
                 (status or row["status"], row["note"] if note is None else note, title or row["title"], row["helper"] if helper is None else helper, time.time(), task_id))
        return True

    def tasks(self, run: str | None = None, open_only: bool = False) -> list[dict[str, Any]]:
        where, args = [], []
        if run is not None:
            where.append("run=?")
            args.append(run)
        if open_only:
            where.append("status!='done'")
        return self.all("SELECT * FROM tasks" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id", args)

    # -- runs -------------------------------------------------------------------

    def start_run(self, run_id: str, goal: str, model: str, parent: str | None, tags: list[str], permission: str = "") -> None:
        self.run("INSERT OR REPLACE INTO runs(id,parent,goal,model,status,started,tags,permission) VALUES(?,?,?,?,?,?,?,?)",
                 (run_id, parent, goal, model, "running", time.time(), json.dumps(tags), permission))

    def set_run(self, run_id: str, **cols: Any) -> None:
        if cols:
            self.run(f"UPDATE runs SET {', '.join(k + '=?' for k in cols)} WHERE id=?", (*cols.values(), run_id))

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        return self.one("SELECT * FROM runs WHERE id=?", (run_id,))

    def close(self) -> None:
        with self._lock:
            self._db.close()


def waits_for(row: dict[str, Any], rows: list[dict[str, Any]]) -> list[int]:
    """The lines this one still waits for."""
    done = {r["id"] for r in rows if r["status"] == "done"}
    there = {r["id"] for r in rows}
    return [n for n in json.loads(row.get("after") or "[]") if n in there and n not in done]


def in_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The list as the work goes: what is finished in the order it was, then what is being done, and what is still to come at the bottom."""
    kids: dict[int | None, list[dict[str, Any]]] = {}
    for r in rows:
        kids.setdefault(r["parent"], []).append(r)

    def busy(r: dict[str, Any]) -> bool:
        return r["status"] == "doing" or r["status"] == "todo" and any(busy(k) or k["status"] == "done" for k in kids.get(r["id"], []))

    def place(r: dict[str, Any]) -> tuple[int, float, int]:
        return (0, r["updated"], r["id"]) if r["status"] == "done" else (1, 0, r["id"]) if r["status"] == "blocked" else (2 if busy(r) else 3, 0, r["id"])
    return sorted(rows, key=place)


def task_lines(rows: list[dict[str, Any]]) -> str:
    """The task list as text, children under their parent, with what each open line still waits for."""
    mark = {"todo": "[ ]", "doing": "[>]", "done": "[x]", "blocked": "[!]"}
    kids: dict[int | None, list[dict[str, Any]]] = {}
    ids = {r["id"] for r in rows}
    for r in rows:
        kids.setdefault(r["parent"] if r["parent"] in ids else None, []).append(r)
    out: list[str] = []

    def walk(parent: int | None, depth: int) -> None:
        for r in kids.get(parent, []):
            left = waits_for(r, rows) if r["status"] == "todo" else []
            said = "; ".join(x for x in (f"waits for {', '.join(f'#{n}' for n in left)}" if left else "", r["note"]) if x)
            note = f"  ({said})" if said else ""
            out.append(f"{'  ' * depth}{mark[r['status']]} #{r['id']} {r['title']}{note}")
            walk(r["id"], depth + 1)

    walk(None, 0)
    return "\n".join(out) or "(no tasks)"
