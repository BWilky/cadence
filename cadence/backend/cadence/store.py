"""Tiny SQLite document store.

Everything Cadence persists is a JSON document keyed by (kind, id). Pydantic models give
the documents their shape; this module just gets them on and off disk safely.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import time
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

# The kinds of document (a storyline's and a shared chapter's are named where those are: `storylines.py`, `chapters.py`).
KIND_SETTINGS = "settings"
KIND_SCENE = "scene"
KIND_TEMPLATE = "template"
KIND_PLAN = "plan"
KIND_RUNTIME = "runtime"
KIND_LAMP_GROUP = "lamp_group"
KIND_LAMP_SCENE = "lamp_scene"
KIND_AWAY = "away"  # away periods, one document each


class Store:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = asyncio.Lock()
        self._together = False  # inside `together`: what is written waits for its end
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS docs (
                 kind TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL,
                 updated_at REAL NOT NULL, PRIMARY KEY (kind, id))"""
        )
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS log (
                 seq INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, level TEXT NOT NULL,
                 kind TEXT NOT NULL, message TEXT NOT NULL, detail TEXT)"""
        )
        if "storyline" not in {r["name"] for r in self._conn.execute("PRAGMA table_info(log)")}:
            self._conn.execute("ALTER TABLE log ADD COLUMN storyline TEXT")  # logs from before 0.14
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    @contextlib.contextmanager
    def together(self) -> Iterator[None]:
        """What is written within, documents and log lines, goes in together at the end, or, when anything fails or the add-on
        stops, not at all. For work that waits for nothing: whatever else is written meanwhile would be part of it. Never one inside
        another: the end of the inner one would be the end of both."""
        self._together = True
        try:
            with self._conn:  # commits at the end, or puts everything back
                yield
        finally:
            self._together = False

    def _commit(self) -> None:
        if not self._together:
            self._conn.commit()

    # ---------------------------------------------------------------- documents
    def get(self, kind: str, id_: str) -> dict | None:
        row = self._conn.execute("SELECT body FROM docs WHERE kind=? AND id=?", (kind, id_)).fetchone()
        return json.loads(row["body"]) if row else None

    def list(self, kind: str) -> list[dict]:
        rows = self._conn.execute("SELECT body FROM docs WHERE kind=? ORDER BY id", (kind,)).fetchall()
        return [json.loads(r["body"]) for r in rows]

    def keyed(self, kind: str) -> list[tuple[str, dict]]:
        """Every document of a kind with the key it is stored under, ordered by key."""
        rows = self._conn.execute("SELECT id, body FROM docs WHERE kind=? ORDER BY id", (kind,)).fetchall()
        return [(r["id"], json.loads(r["body"])) for r in rows]

    def kinds(self) -> list[str]:
        """Every kind there is a document of."""
        return [r["kind"] for r in self._conn.execute("SELECT DISTINCT kind FROM docs ORDER BY kind")]

    def list_range(self, kind: str, lo: str, hi: str) -> list[dict]:
        rows = self._conn.execute("SELECT body FROM docs WHERE kind=? AND id>=? AND id<=? ORDER BY id", (kind, lo, hi)).fetchall()
        return [json.loads(r["body"]) for r in rows]

    def put(self, kind: str, id_: str, body: dict) -> None:
        self._conn.execute(
            "INSERT INTO docs(kind,id,body,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(kind,id) DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at",
            (kind, id_, json.dumps(body), time.time()),
        )
        self._commit()

    def delete(self, kind: str, id_: str) -> bool:
        cur = self._conn.execute("DELETE FROM docs WHERE kind=? AND id=?", (kind, id_))
        self._commit()
        return cur.rowcount > 0

    def forget_storyline(self, sid: str, tagged: Iterable[str], keyed: Iterable[str]) -> None:
        """Delete the storyline `sid`: its own document, every document of the `tagged` kinds that says it is the storyline's
        (`storyline_id`), and every document of the kinds kept apart for it (`"<kind>:<sid>"` for each of `keyed`). In one
        transaction: all of them go, or, when anything fails, none."""
        with self._conn:  # commits at the end, or puts everything back
            self._conn.execute("DELETE FROM docs WHERE kind='storyline' AND id=?", (sid,))
            for kind in tagged:
                for key, doc in self.keyed(kind):
                    if isinstance(doc, dict) and doc.get("storyline_id") == sid:
                        self._conn.execute("DELETE FROM docs WHERE kind=? AND id=?", (kind, key))
            for kind in keyed:
                self._conn.execute("DELETE FROM docs WHERE kind=?", (f"{kind}:{sid}",))

    # ---------------------------------------------------------------- log
    def log(self, level: str, kind: str, message: str, detail: Any = None, storyline: str | None = None) -> dict:
        ts = time.time()
        det = json.dumps(detail) if detail is not None else None
        cur = self._conn.execute(
            "INSERT INTO log(ts,level,kind,message,detail,storyline) VALUES(?,?,?,?,?,?)",
            (ts, level, kind, message, det, storyline),
        )
        self._commit()
        # Keep the log bounded.
        self._conn.execute("DELETE FROM log WHERE seq < (SELECT MAX(seq) FROM log) - 5000")
        entry = {"seq": cur.lastrowid, "ts": ts, "level": level, "kind": kind, "message": message, "detail": detail}
        if storyline is not None:
            entry["storyline"] = storyline
        return entry

    def recent_log(self, limit: int = 200, before: int | None = None, *, only: bool = False, storyline: str | None = None) -> list[dict]:
        """The newest `limit` lines, newest first, before the line `before` when it is given: the whole site's, or with
        `only` those that name `storyline` (None: those that name none, the first storyline's and the site's own). `limit`
        counts the lines it answers."""
        where: list[str] = []
        values: list[Any] = []
        if before:
            where.append("seq<?")
            values.append(before)
        if only:
            where.append("storyline IS ?")  # IS, as a line that names none holds NULL
            values.append(storyline)
        chosen = f"WHERE {' AND '.join(where)} " if where else ""
        rows = self._conn.execute(f"SELECT * FROM log {chosen}ORDER BY seq DESC LIMIT ?", (*values, limit)).fetchall()
        out = []
        for r in rows:
            row = {
                "seq": r["seq"],
                "ts": r["ts"],
                "level": r["level"],
                "kind": r["kind"],
                "message": r["message"],
                "detail": json.loads(r["detail"]) if r["detail"] else None,
            }
            if r["storyline"] is not None:
                row["storyline"] = r["storyline"]
            out.append(row)
        return out
