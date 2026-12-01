"""SQLite-backed queue and artifacts for workers sharing one local volume."""

import sqlite3
import time
from contextlib import contextmanager
from uuid import uuid4

from .config import BATCH_SIZE
from .uploads import BatchError, fingerprint, require_five

_SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY, owner TEXT NOT NULL, request_key TEXT NOT NULL, fingerprint TEXT NOT NULL,
    state TEXT NOT NULL, created REAL NOT NULL, expires REAL, lease TEXT, lease_until REAL,
    attempts INTEGER NOT NULL DEFAULT 0, error TEXT,
    UNIQUE(owner, request_key)
);
CREATE TABLE IF NOT EXISTS files (
    batch TEXT NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    slot INTEGER NOT NULL, name TEXT NOT NULL, suffix TEXT NOT NULL, source BLOB,
    output_name TEXT, document BLOB, preview BLOB, warnings INTEGER,
    PRIMARY KEY(batch, slot)
);
CREATE INDEX IF NOT EXISTS queue_order ON batches(state, created);
CREATE INDEX IF NOT EXISTS batch_expiry ON batches(expires) WHERE expires IS NOT NULL;
"""


class Store:
    def __init__(self, settings):
        self.settings = settings
        self.path = settings.directory / "batches.sqlite3"

    @contextmanager
    def connection(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(_SCHEMA)

    def submit(self, owner, key, uploads):
        require_five(uploads)
        signature = fingerprint(uploads)
        with self.connection(write=True) as db:
            now = time.time()
            db.execute("DELETE FROM batches WHERE expires <= ?", (now,))
            previous = db.execute(
                "SELECT id, fingerprint FROM batches WHERE owner=? AND request_key=?", (owner, key)
            ).fetchone()
            if previous:
                if previous["fingerprint"] != signature:
                    raise BatchError("This submission key already belongs to a different batch.", 409)
                return previous["id"]
            active = db.execute(
                "SELECT COUNT(*) FROM batches WHERE state IN ('queued','processing')"
            ).fetchone()[0]
            if active >= self.settings.capacity:
                raise BatchError("The conversion queue is full. Try again shortly.", 503)
            batch = uuid4().hex
            db.execute(
                """INSERT INTO batches(id,owner,request_key,fingerprint,state,created,expires)
                          VALUES(?,?,?,?,'queued',?,?)""",
                (batch, owner, key, signature, now, now + self.settings.retention_hours * 3600),
            )
            db.executemany(
                "INSERT INTO files(batch,slot,name,suffix,source) VALUES(?,?,?,?,?)",
                [(batch, i, f.name, f.suffix, f.content) for i, f in enumerate(uploads, 1)],
            )
            return batch

    def _fail(self, db, batch, message):
        db.execute(
            "UPDATE batches SET state='failed',error=?,expires=?,lease=NULL,lease_until=NULL WHERE id=?",
            (message, time.time() + self.settings.retention_hours * 3600, batch),
        )
        db.execute(
            "UPDATE files SET source=NULL,document=NULL,preview=NULL,output_name=NULL WHERE batch=?", (batch,)
        )

    def claim(self):
        with self.connection(write=True) as db:
            now = time.time()
            db.execute("DELETE FROM batches WHERE expires <= ?", (now,))
            row = db.execute(
                """SELECT id,attempts FROM batches
                WHERE state='queued' OR (state='processing' AND lease_until <= ?)
                ORDER BY created LIMIT 1""",
                (now,),
            ).fetchone()
            if row is None:
                return None
            batch = row["id"]
            if row["attempts"] >= 3:
                self._fail(db, batch, "Processing was interrupted repeatedly. Please submit a new batch.")
                return None
            lease = uuid4().hex
            db.execute(
                """UPDATE batches SET state='processing',lease=?,lease_until=?,attempts=attempts+1,expires=NULL
                          WHERE id=?""",
                (lease, now + self.settings.timeout + 15, batch),
            )
            return batch, lease

    def pending(self, batch):
        with self.connection() as db:
            return [
                r[0]
                for r in db.execute(
                    "SELECT slot FROM files WHERE batch=? AND document IS NULL ORDER BY slot", (batch,)
                )
            ]

    def source(self, batch, slot):
        with self.connection() as db:
            return db.execute(
                "SELECT name,suffix,source FROM files WHERE batch=? AND slot=?", (batch, slot)
            ).fetchone()

    def save(self, batch, lease, slot, filename, document, preview, warnings):
        with self.connection(write=True) as db:
            if not db.execute("SELECT 1 FROM batches WHERE id=? AND lease=?", (batch, lease)).fetchone():
                raise RuntimeError("Batch lease expired.")
            db.execute(
                """UPDATE files SET source=NULL,output_name=?,document=?,preview=?,warnings=?
                          WHERE batch=? AND slot=?""",
                (filename, document, preview, warnings, batch, slot),
            )
            count = db.execute(
                "SELECT COUNT(*) FROM files WHERE batch=? AND document IS NOT NULL AND preview IS NOT NULL",
                (batch,),
            ).fetchone()[0]
            if count == BATCH_SIZE:
                db.execute(
                    "UPDATE batches SET state='complete',expires=?,lease=NULL,lease_until=NULL WHERE id=?",
                    (time.time() + self.settings.retention_hours * 3600, batch),
                )

    def fail(self, batch, lease, message):
        with self.connection(write=True) as db:
            if db.execute("SELECT 1 FROM batches WHERE id=? AND lease=?", (batch, lease)).fetchone():
                self._fail(db, batch, message)

    def interrupted(self, batch, lease):
        # Let the next supervisor reclaim this attempt immediately. The claim
        # transaction caps repeated crashes and retains finished slots.
        with self.connection(write=True) as db:
            db.execute("UPDATE batches SET lease_until=0 WHERE id=? AND lease=?", (batch, lease))

    def status(self, batch, owner):
        with self.connection() as db:
            row = db.execute(
                """SELECT state,error FROM batches WHERE id=? AND owner=?
                                AND (expires IS NULL OR expires>?)""",
                (batch, owner, time.time()),
            ).fetchone()
            if row is None:
                raise BatchError("This batch has expired or belongs to another browser session.", 404)
            files = db.execute(
                """SELECT slot,name,output_name,warnings,document IS NOT NULL AS done
                                  FROM files WHERE batch=? ORDER BY slot""",
                (batch,),
            ).fetchall()
        result = dict(id=batch, **dict(row), completed=sum(f["done"] for f in files))
        if row["state"] == "complete":
            result["files"] = [
                dict(slot=f["slot"], name=f["name"], filename=f["output_name"], review=bool(f["warnings"]))
                for f in files
            ]
        return result

    def artifact(self, batch, owner, slot, *, preview):
        column = "preview" if preview else "document"
        with self.connection() as db:
            row = db.execute(
                f"""SELECT output_name,{column} FROM files JOIN batches ON batches.id=files.batch
                              WHERE batch=? AND owner=? AND slot=? AND state='complete' AND expires>?""",
                (batch, owner, slot, time.time()),
            ).fetchone()
        if row is None:
            raise BatchError("This file is unavailable.", 404)
        return row[0], row[1]
