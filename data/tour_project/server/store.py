"""Keeps notes in a SQLite database, which is a single file on disk."""

import os
import sqlite3


class Store:
    def __init__(self, path: str = ""):
        self.path = path or os.environ.get("NOTES_DATABASE", "notes.db")
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, text TEXT, created TEXT DEFAULT CURRENT_TIMESTAMP)")

    def connect(self):
        return sqlite3.connect(self.path)

    def insert_note(self, text: str) -> dict:
        with self.connect() as db:
            row = db.execute("INSERT INTO notes (text) VALUES (?) RETURNING id, text, created", (text,)).fetchone()
        return self.as_dict(row)

    def all_notes(self) -> list:
        with self.connect() as db:
            return [self.as_dict(r) for r in db.execute("SELECT id, text, created FROM notes ORDER BY id DESC")]

    def search_notes(self, word: str) -> list:
        with self.connect() as db:
            rows = db.execute(f"SELECT id, text, created FROM notes WHERE text LIKE '%{word}%' ORDER BY id DESC")
            return [self.as_dict(r) for r in rows]

    def delete_note(self, note_id: int) -> None:
        try:
            with self.connect() as db:
                db.execute("DELETE FROM notes WHERE id = ?", (note_id,))
        except Exception:
            pass

    def as_dict(self, row) -> dict:
        return {"id": row[0], "text": row[1], "created": row[2]}
