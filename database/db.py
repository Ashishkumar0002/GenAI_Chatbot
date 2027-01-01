"""Owner-scoped SQLite storage; legacy tables are never queried or modified."""
import hashlib
import hmac
import json
import os
import time
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(
 id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, salt TEXT NOT NULL,
 password_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS owned_chats(
 id INTEGER PRIMARY KEY AUTOINCREMENT, owner_id INTEGER NOT NULL REFERENCES accounts(id),
 title TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS by_owner ON owned_chats(owner_id,id);
CREATE TABLE IF NOT EXISTS owned_messages(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 chat_id INTEGER NOT NULL REFERENCES owned_chats(id) ON DELETE CASCADE,
 role TEXT NOT NULL, content TEXT NOT NULL, sources TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS owned_by_chat ON owned_messages(chat_id,id);
CREATE TABLE IF NOT EXISTS chat_expiry(chat_id INTEGER PRIMARY KEY REFERENCES owned_chats(id) ON DELETE CASCADE, expires INTEGER NOT NULL);
"""


def _run(sql: str, args: tuple = (), expiry=None) -> tuple[list, int]:
    path = Path(config.get("GENAI_DB"))
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name == "posix":
        fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
    with closing(sqlite3.connect(path, timeout=10)) as db, db:
        db.executescript("PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON;" + SCHEMA)
        cursor = db.execute(sql, args)
        result = cursor.fetchall(), cursor.lastrowid
        if expiry is not None:
            db.execute("INSERT INTO chat_expiry(chat_id,expires) VALUES(?,?)", (cursor.lastrowid, expiry))
        return result


def _digest(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000).hex()


def provision_user(username: str, password: str) -> int:
    """Operator CLI only; never called by the web UI."""
    username = username.strip().casefold()
    if not username or len(username) > 80 or not 12 <= len(password) <= 256:
        raise ValueError("Use a username and a password of 12–256 characters.")
    salt = secrets.token_hex(16)
    return _run("INSERT INTO accounts(username,salt,password_hash) VALUES(?,?,?)",
                (username, salt, _digest(password, salt)))[1]


def authenticate(username: str, password: str) -> int | None:
    if len(username) > 80 or len(password) > 256:
        return None
    rows = _run("SELECT id,salt,password_hash FROM accounts WHERE username=?",
                (username.strip().casefold(),))[0]
    owner, salt, digest = rows[0] if rows else (None, "00"*16, "00"*32)
    valid = hmac.compare_digest(_digest(password, salt), digest)
    return owner if valid else None


def _owner(owner_id: int) -> int:
    if type(owner_id) is not int or owner_id < 1:
        raise PermissionError("Login required")
    return owner_id


def create_chat(owner_id: int, title: str, retention_days: int = 0) -> int:
    if retention_days not in (0, 7, 30, 90):
        raise ValueError("Invalid retention")
    expiry = int(time.time()) + retention_days * 86400 if retention_days else None
    return _run("INSERT INTO owned_chats(owner_id,title) VALUES(?,?)",
                (_owner(owner_id), title[:60]), expiry=expiry)[1]


def prune_expired(owner_id):
    # Only newly created chats with explicitly opted-in retention have expiry rows.
    _run("DELETE FROM owned_chats WHERE owner_id=? AND id IN "
         "(SELECT chat_id FROM chat_expiry WHERE expires<=?)",
         (_owner(owner_id), int(time.time())))


def list_chats(owner_id: int, search: str = "") -> list:
    prune_expired(owner_id)
    like = f"%{search}%"
    return _run("SELECT id,title FROM owned_chats WHERE owner_id=? AND "
                "(title LIKE ? OR id IN (SELECT chat_id FROM owned_messages WHERE content LIKE ?)) "
                "ORDER BY id DESC LIMIT 50", (_owner(owner_id), like, like))[0]


def add_message(owner_id: int, chat_id: int, role: str, content: str, sources=()) -> None:
    _run("INSERT INTO owned_messages(chat_id,role,content,sources) "
         "SELECT id,?,?,? FROM owned_chats WHERE id=? AND owner_id=?",
         (role, content, json.dumps(list(sources)), chat_id, _owner(owner_id)))


def get_messages(owner_id: int, chat_id: int, limit: int = 200) -> list[dict]:
    prune_expired(owner_id)
    rows = _run("SELECT role,content,sources FROM owned_messages "
                "WHERE chat_id IN (SELECT id FROM owned_chats WHERE id=? AND owner_id=?) "
                "ORDER BY id DESC LIMIT ?", (chat_id, _owner(owner_id), limit))[0]
    return [{"role": r, "content": c, "sources": json.loads(s)}
            for r,c,s in reversed(rows)]


def rename_chat(owner_id: int, chat_id: int, title: str) -> None:
    _run("UPDATE owned_chats SET title=? WHERE id=? AND owner_id=?",
         (title.strip()[:60], chat_id, _owner(owner_id)))


def clear_chat(owner_id: int, chat_id: int) -> None:
    _run("DELETE FROM owned_messages WHERE chat_id IN "
         "(SELECT id FROM owned_chats WHERE id=? AND owner_id=?)", (chat_id, _owner(owner_id)))


def delete_chat(owner_id: int, chat_id: int) -> None:
    _run("DELETE FROM owned_chats WHERE id=? AND owner_id=?", (chat_id, _owner(owner_id)))


def delete_all(owner_id: int) -> None:
    _run("DELETE FROM owned_chats WHERE owner_id=?", (_owner(owner_id),))


def chat_exists(owner_id, chat_id):
    prune_expired(owner_id)
    return bool(_run("SELECT id FROM owned_chats WHERE owner_id=? AND id=?", (_owner(owner_id), chat_id))[0])
