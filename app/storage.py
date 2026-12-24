import sqlite3
from contextlib import contextmanager
from pathlib import Path


class Storage:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS verdicts (
                    sequence INTEGER PRIMARY KEY,
                    id TEXT UNIQUE NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, filename TEXT NOT NULL, raw BLOB NOT NULL,
                    normalized TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id),
                    position INTEGER NOT NULL, heading TEXT, page INTEGER, strategy TEXT NOT NULL,
                    content TEXT NOT NULL, embedding TEXT NOT NULL,
                    UNIQUE(document_id, position)
                );
                CREATE TABLE IF NOT EXISTS corpus (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    revision TEXT NOT NULL, embedding_model TEXT NOT NULL
                );
            """)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()
