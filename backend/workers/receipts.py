"""Durable worker attempt IDs and checkpoints. Connections never span task execution."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from contextlib import closing, contextmanager


class Receipts:
    def __init__(self, worker_id):
        directory = Path(os.getenv("EVE_RECEIPT_DIR") or Path(__file__).resolve().parents[1] / ".receipts")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = directory / (hashlib.sha256(worker_id.encode()).hexdigest() + ".sqlite3")
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS executions (
                id TEXT PRIMARY KEY, fingerprint TEXT NOT NULL, state TEXT NOT NULL,
                payload TEXT, updated INTEGER NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS expiry ON executions(updated) WHERE payload IS NOT NULL")

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            yield db

    def start(self, key, prompt, files):
        encoded = json.dumps([prompt, files or []], sort_keys=True).encode()
        fingerprint = hashlib.sha256(encoded).hexdigest()
        now = int(time.time())
        with self.transaction() as db:
            inserted = db.execute("""INSERT OR IGNORE INTO executions
                VALUES (?, ?, 'started', NULL, ?)""", (key, fingerprint, now)).rowcount
            if not inserted:
                saved = db.execute("SELECT fingerprint FROM executions WHERE id=?", (key,)).fetchone()
                return "existing" if saved[0] == fingerprint else "conflict"
            # Keep IDs after removing sensitive content so expired attempts cannot run again.
            db.execute("""UPDATE executions SET state='expired', payload=NULL
                          WHERE payload IS NOT NULL AND updated < ?""", (now - 86400,))
            return "new"

    def read(self, key):
        with self.transaction() as db:
            row = db.execute("SELECT state,payload FROM executions WHERE id=?", (key,)).fetchone()
        if row is None:
            return "missing", None
        return row[0], json.loads(row[1]) if row[1] else None

    def cancel(self, key):
        # A stop can arrive before the original HTTP dispatch.
        with self.transaction() as db:
            db.execute("""INSERT INTO executions VALUES (?, '', 'cancelled', NULL, ?)
                          ON CONFLICT(id) DO UPDATE SET state='cancelled', payload=NULL
                          WHERE state IN ('started','checkpoint')""", (key, int(time.time())))

    def transition(self, key, before, after, data=None):
        with self.transaction() as db:
            changed = db.execute("""UPDATE executions SET state=?, payload=?, updated=?
                WHERE id=? AND state=?""", (after, json.dumps(data) if data is not None else None,
                                             int(time.time()), key, before)).rowcount
            if changed != 1:
                raise RuntimeError("Execution state changed")
