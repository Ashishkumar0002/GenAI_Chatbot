"""Owner-scoped SQLite storage; legacy tables are never queried or modified."""
import hashlib
import hmac
import json
import os
import time
import secrets
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path

import config
from security.chat_crypto import HistoryLocked, CHECK, PREFIX, aad, key_from_environment, open_sealed, seal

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
CREATE TABLE IF NOT EXISTS history_key_check(id INTEGER PRIMARY KEY CHECK(id=1), value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS encrypted_chats(chat_id INTEGER PRIMARY KEY REFERENCES owned_chats(id) ON DELETE CASCADE);
"""


@contextmanager
def _connection():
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
        yield db


def _run(sql: str, args: tuple = ()) -> tuple[list, int]:
    with _connection() as db:
        cursor = db.execute(sql, args)
        return cursor.fetchall(), cursor.lastrowid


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


def _history_cipher(conn, allow_init=False):
    """A persisted sentinel prevents accidental downgrade or wrong-key writes."""
    # All saved history requires an operator key, even on a fresh database.
    cipher = key_from_environment()
    check = conn.execute("SELECT value FROM history_key_check WHERE id=1").fetchone()
    if check:
        if open_sealed(cipher, check[0], CHECK) != "verified":
            raise HistoryLocked("Saved history encryption key is invalid.")
        return cipher, True
    if conn.execute("SELECT 1 FROM encrypted_chats LIMIT 1").fetchone():
        raise HistoryLocked("Saved history key verification record is missing.")
    if allow_init:
        conn.execute("INSERT INTO history_key_check(id,value) VALUES(1,?)",
                     (seal(cipher, "verified", CHECK),))
    return cipher, True


def _chat_info(conn, owner, chat_id):
    row = conn.execute("SELECT title, EXISTS(SELECT 1 FROM encrypted_chats WHERE chat_id=owned_chats.id) "
                       "FROM owned_chats WHERE id=? AND owner_id=?", (chat_id, owner)).fetchone()
    if row and row[0].startswith(PREFIX) and not row[1]:
        raise HistoryLocked("Saved history encryption metadata is missing.")
    return row


def _decode(cipher, encrypted, token, associated_data):
    if encrypted:
        if not cipher:
            raise HistoryLocked("Saved history is locked.")
        return open_sealed(cipher, token, associated_data)
    return token


def history_status():
    with _connection() as conn:
        _, enabled = _history_cipher(conn)
        return enabled


def create_chat(owner_id: int, title: str, retention_days: int = 0) -> int:
    owner = _owner(owner_id)
    if retention_days not in (0, 7, 30, 90):
        raise ValueError("Invalid retention")
    with _connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cipher, _ = _history_cipher(conn, allow_init=True)
        chat_id = conn.execute("INSERT INTO owned_chats(owner_id,title) VALUES(?,?)",
                               (owner, "")).lastrowid
        conn.execute("INSERT INTO encrypted_chats(chat_id) VALUES(?)", (chat_id,))
        conn.execute("UPDATE owned_chats SET title=? WHERE id=?",
                     (seal(cipher, title[:60], aad(owner, chat_id, "title")), chat_id))
        if retention_days:
            conn.execute("INSERT INTO chat_expiry(chat_id,expires) VALUES(?,?)",
                         (chat_id, int(time.time()) + retention_days * 86400))
        return chat_id


def prune_expired(owner_id):
    with _connection() as conn:
        _history_cipher(conn)  # Fail closed before deleting expired rows.
        conn.execute("DELETE FROM owned_chats WHERE owner_id=? AND id IN "
                     "(SELECT chat_id FROM chat_expiry WHERE expires<=?) AND id IN (SELECT chat_id FROM encrypted_chats)",
                     (_owner(owner_id), int(time.time())))


def list_chats(owner_id: int, search: str = "") -> list:
    owner = _owner(owner_id)
    prune_expired(owner)
    with _connection() as conn:
        cipher, _ = _history_cipher(conn)
        rows = conn.execute("SELECT id,title,EXISTS(SELECT 1 FROM encrypted_chats WHERE chat_id=owned_chats.id) "
                            "FROM owned_chats WHERE owner_id=? ORDER BY id DESC", (owner,))
        result = []
        needle = search.casefold()
        for cid, title, encrypted in rows:
            if title.startswith(PREFIX) and not encrypted:
                raise HistoryLocked("Saved history encryption metadata is missing.")
            title = _decode(cipher, encrypted, title, aad(owner,cid,"title"))
            matched = not needle or needle in title.casefold()
            if not matched:
                for mid,role,content in conn.execute("SELECT id,role,content FROM owned_messages WHERE chat_id=?", (cid,)):
                    content = _decode(cipher, encrypted, content, aad(owner,cid,f"message:{mid}:{role}:content"))
                    if needle in content.casefold():
                        matched = True
                        break
            if matched:
                result.append((cid,title))
                if len(result) == 50:
                    break
        return result


def add_message(owner_id: int, chat_id: int, role: str, content: str, sources=()) -> None:
    owner = _owner(owner_id)
    with _connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cipher, _ = _history_cipher(conn)
        row = _chat_info(conn, owner, chat_id)
        if not row:
            return
        if not row[1]:
            raise HistoryLocked("Legacy plaintext chats are read-only; start a new encrypted chat.")
        data = json.dumps(list(sources))
        _decode(cipher, True, row[0], aad(owner,chat_id,"title"))
        mid = conn.execute("INSERT INTO owned_messages(chat_id,role,content,sources) VALUES(?,?,?,?)",
                           (chat_id, role, "", "")).lastrowid
        conn.execute("UPDATE owned_messages SET content=?,sources=? WHERE id=?",
                     (seal(cipher,content,aad(owner,chat_id,f"message:{mid}:{role}:content")),
                      seal(cipher,data,aad(owner,chat_id,f"message:{mid}:{role}:sources")), mid))


def get_messages(owner_id: int, chat_id: int, limit: int = 200) -> list[dict]:
    owner = _owner(owner_id)
    prune_expired(owner)
    with _connection() as conn:
        cipher, _ = _history_cipher(conn)
        row = _chat_info(conn, owner, chat_id)
        if not row:
            return []
        encrypted = row[1]
        rows = conn.execute("SELECT id,role,content,sources FROM owned_messages WHERE chat_id=? ORDER BY id DESC LIMIT ?",
                            (chat_id, limit)).fetchall()
        return [{"role": role, "content": _decode(cipher,encrypted,c,aad(owner,chat_id,f"message:{mid}:{role}:content")),
                 "sources": json.loads(_decode(cipher,encrypted,s,aad(owner,chat_id,f"message:{mid}:{role}:sources")))}
                for mid,role,c,s in reversed(rows)]


def rename_chat(owner_id: int, chat_id: int, title: str) -> None:
    owner = _owner(owner_id)
    with _connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        cipher, _ = _history_cipher(conn)
        row = _chat_info(conn, owner, chat_id)
        if not row:
            return
        if not row[1]:
            raise HistoryLocked("Legacy plaintext chats are read-only; start a new encrypted chat.")
        _decode(cipher, True, row[0], aad(owner,chat_id,"title"))
        title = seal(cipher,title.strip()[:60],aad(owner,chat_id,"title"))
        conn.execute("UPDATE owned_chats SET title=? WHERE id=? AND owner_id=?", (title,chat_id,owner))


def _history_write(sql, params, owner=None, chat_id=None):
    with _connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        _history_cipher(conn)
        if chat_id is not None:
            row = _chat_info(conn, owner, chat_id)
            if row and not row[1]:
                raise HistoryLocked("Legacy plaintext chats are read-only; migration needs separate approval.")
        conn.execute(sql, params)


def clear_chat(owner_id: int, chat_id: int) -> None:
    _history_write("DELETE FROM owned_messages WHERE chat_id IN "
                   "(SELECT id FROM owned_chats WHERE id=? AND owner_id=?)", (chat_id, _owner(owner_id)), owner_id, chat_id)


def delete_chat(owner_id: int, chat_id: int) -> None:
    _history_write("DELETE FROM owned_chats WHERE id=? AND owner_id=?", (chat_id, _owner(owner_id)), owner_id, chat_id)


def delete_all(owner_id: int) -> None:
    _history_write("DELETE FROM owned_chats WHERE owner_id=? AND id IN (SELECT chat_id FROM encrypted_chats)", (_owner(owner_id),))


def chat_exists(owner_id, chat_id):
    prune_expired(owner_id)
    return bool(_run("SELECT id FROM owned_chats WHERE owner_id=? AND id=?", (_owner(owner_id), chat_id))[0])


def chat_is_encrypted(owner_id, chat_id):
    with _connection() as conn:
        _history_cipher(conn)
        row = _chat_info(conn, _owner(owner_id), chat_id)
        return bool(row and row[1])
