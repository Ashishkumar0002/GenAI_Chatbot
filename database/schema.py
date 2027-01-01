"""Known local SQLite schema shared by app and migration tool."""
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
