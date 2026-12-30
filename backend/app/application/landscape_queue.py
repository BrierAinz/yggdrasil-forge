"""SQLite owns both progress and pixels. One worker per database."""

import sqlite3
from typing import Any, Callable, Iterator
from pathlib import Path
from contextlib import contextmanager
from io import BytesIO
from threading import Event
from uuid import uuid4

from PIL import Image

from app.adapters.providers.landscape import ENGINES, HEIGHT, ROWS, STEPS, WIDTH

FIELDS = "id, engine, seed, budget, spent, state, error"


class Conflict(Exception):
    pass


class Queue:
    def __init__(
        self, path: Path, provider: Callable[[str, str, int, int], Image.Image] | None = None
    ) -> None:
        self.provider = provider
        self.path = path
        with self.connection() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS jobs(
              id TEXT PRIMARY KEY, engine TEXT, seed INTEGER, budget INTEGER,
              spent INTEGER DEFAULT 0, state TEXT DEFAULT 'queued', error TEXT,
              ticket TEXT, pixels BLOB DEFAULT X'',
              CHECK(spent BETWEEN 0 AND budget))""")

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def list(self) -> list[dict[str, Any]]:
        with self.connection() as db:
            return [
                dict(row) for row in db.execute(f"SELECT {FIELDS} FROM jobs ORDER BY rowid DESC")
            ]

    def create(self, engine: str, seed: int, budget: int) -> str:
        if engine not in ENGINES or type(seed) is not int or not 0 <= seed <= 2**31 - 1:
            raise ValueError("Invalid engine or seed")
        if type(budget) is not int or budget < STEPS or budget > 1000:
            raise ValueError(f"Allow {STEPS} to 1000 credits per job")
        key = uuid4().hex
        with self.connection() as db:
            db.execute(
                "INSERT INTO jobs(id,engine,seed,budget) VALUES(?,?,?,?)",
                (key, engine, seed, budget),
            )
        return key

    def change(self, key: str, action: str) -> None:
        allowed, target = {
            "cancel": (("queued", "running"), "cancelled"),
            "resume": (("cancelled", "failed"), "queued"),
        }[action]
        with self.connection() as db:
            updated = db.execute(
                """UPDATE jobs SET state=?, ticket=NULL, error=NULL
                WHERE id=? AND state IN (?,?)""",
                (target, key, *allowed),
            )
            if not updated.rowcount:
                if not db.execute("SELECT 1 FROM jobs WHERE id=?", (key,)).fetchone():
                    raise KeyError(key)
                raise Conflict("This transition is unavailable")

    def recover(self) -> None:
        with self.connection() as db:
            db.execute("UPDATE jobs SET state='queued',ticket=NULL WHERE state='running'")

    def step(self) -> bool:
        ticket = uuid4().hex
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("""SELECT id, engine, seed, spent FROM jobs
                WHERE state IN ('queued','running') ORDER BY rowid LIMIT 1""").fetchone()
            if not row:
                return False
            key, engine, seed, index = row
            db.execute("UPDATE jobs SET state='running',ticket=? WHERE id=?", (ticket, key))
        # Never hold a transaction during rendering. A cancel/resume invalidates this ticket.
        try:
            strip = (
                self.provider(key, engine, seed, index)
                if self.provider
                else ENGINES[engine].strip(seed, index)
            )
            if strip.size != (WIDTH, ROWS) or strip.mode != "RGB":
                raise ValueError("Invalid strip")
            pixels = strip.tobytes()
        except Exception as exc:
            with self.connection() as db:
                db.execute(
                    "UPDATE jobs SET state='failed',error=?,ticket=NULL WHERE ticket=?",
                    (type(exc).__name__, ticket),
                )
            return True
        with self.connection() as db:
            db.execute(
                """UPDATE jobs SET spent=spent+1,
                        pixels=CAST(pixels || ? AS BLOB),ticket=NULL,state=?
                        WHERE ticket=? AND state='running' AND spent=? AND spent<budget""",
                (pixels, "done" if index + 1 == STEPS else "running", ticket, index),
            )
        return True

    def work(self, stop: Event, delay: float) -> None:
        while not stop.is_set():
            stop.wait(delay if self.step() else 0.1)

    def image(self, key: str, preview: bool = False) -> bytes:
        with self.connection() as db:
            row = db.execute("SELECT state,pixels,spent FROM jobs WHERE id=?", (key,)).fetchone()
        if not row:
            raise KeyError(key)
        state, pixels, spent = row
        if not spent or (state != "done" and not preview):
            raise Conflict("Image is not ready")
        image = Image.new("RGB", (WIDTH, HEIGHT), "#101923")
        image.paste(Image.frombytes("RGB", (WIDTH, spent * ROWS), pixels))
        output = BytesIO()
        image.save(output, "PNG")
        return output.getvalue()
