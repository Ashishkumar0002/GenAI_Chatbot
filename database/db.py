"""SQLite storage. Values always go in as ? parameters (no SQL injection)."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS chats(id INTEGER PRIMARY KEY, title TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,
  chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT, content TEXT, sources TEXT);
CREATE INDEX IF NOT EXISTS by_chat ON messages(chat_id, id);
"""


def _run(sql: str, args: tuple = ()) -> tuple[list, int]:
    path = Path(config.get("GENAI_DB"))
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.executescript("PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON;" + SCHEMA)
        cursor = db.execute(sql, args)
        return cursor.fetchall(), cursor.lastrowid


def create_chat(title: str) -> int:
    return _run("INSERT INTO chats(title) VALUES(?)", (title[:60],))[1]


def list_chats(search: str = "") -> list:
    like = f"%{search}%"
    return _run("SELECT id, title FROM chats WHERE title LIKE ? OR id IN "
                "(SELECT chat_id FROM messages WHERE content LIKE ?) "
                "ORDER BY id DESC LIMIT 50", (like, like))[0]


def add_message(chat_id: int, role: str, content: str, sources=()) -> None:
    _run("INSERT INTO messages(chat_id, role, content, sources) VALUES(?,?,?,?)",
         (chat_id, role, content, json.dumps(list(sources))))


def get_messages(chat_id: int, limit: int = 200) -> list[dict]:
    rows = _run("SELECT role, content, sources FROM messages WHERE chat_id=? "
                "ORDER BY id DESC LIMIT ?", (chat_id, limit))[0]
    return [{"role": r, "content": c, "sources": json.loads(s)}
            for r, c, s in reversed(rows)]


def rename_chat(chat_id: int, title: str) -> None:
    _run("UPDATE chats SET title=? WHERE id=?", (title.strip()[:60], chat_id))


def clear_chat(chat_id: int) -> None:
    _run("DELETE FROM messages WHERE chat_id=?", (chat_id,))


def delete_chat(chat_id: int) -> None:
    _run("DELETE FROM chats WHERE id=?", (chat_id,))


def delete_all() -> None:
    _run("DELETE FROM chats")
