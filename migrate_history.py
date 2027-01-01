"""Offline, copy-only saved-chat encryption migration. No app/.env import."""
import argparse
import getpass
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
import warnings
from contextlib import closing

from database.schema import SCHEMA
from security.chat_crypto import CHECK, PREFIX, HistoryLocked, aad, cipher_from_key, open_sealed, seal


class MigrationError(RuntimeError):
    """Errors contain no record content or secret values."""


COLUMNS = {
    "accounts": ("id", "username", "salt", "password_hash"),
    "owned_chats": ("id", "owner_id", "title"),
    "owned_messages": ("id", "chat_id", "role", "content", "sources"),
    "chat_expiry": ("chat_id", "expires"),
    "history_key_check": ("id", "value"),
    "encrypted_chats": ("chat_id",),
}
REQUIRED = {"accounts", "owned_chats", "owned_messages"}


def _sidecars(path):
    return [Path(str(path) + ext) for ext in ("-wal", "-shm", "-journal")]


def _require_offline(path):
    if any(os.path.lexists(p) for p in _sidecars(path)):
        raise MigrationError("Source has SQLite sidecars. Stop the app and have the owner prepare a clean offline snapshot.")


def _fingerprint(path):
    hasher = hashlib.sha256()
    with path.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.digest()


def _open_readonly(path):
    # Immutable avoids creating lock/WAL sidecars. Caller verifies offline
    # prerequisite and checks the original fingerprint before publication.
    conn = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
    conn.execute("PRAGMA query_only=ON")
    conn.execute("PRAGMA trusted_schema=OFF")
    return conn


def _check_integrity(conn):
    if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise MigrationError("SQLite integrity check failed.")
    if conn.execute("PRAGMA foreign_key_check").fetchone():
        raise MigrationError("SQLite foreign-key check failed.")


def _schema(conn):
    entries = conn.execute("SELECT type,name FROM sqlite_schema WHERE name NOT LIKE 'sqlite_%'").fetchall()
    if any(kind not in ("table", "index") for kind, _ in entries):
        raise MigrationError("Unsupported schema objects; review separately.")
    tables = {name for kind,name in entries if kind == "table"}
    if not REQUIRED <= tables:
        raise MigrationError("Unsupported source schema: owner-scoped records are required.")
    for name in tables - COLUMNS.keys():
        if name not in {"chats", "messages"}:
            raise MigrationError("Unsupported source table; conversion would risk omitting records.")
        if conn.execute(f"SELECT 1 FROM {name} LIMIT 1").fetchone():
            raise MigrationError("Unowned legacy records exist. Explicit owner mapping is required; nothing was published.")
    for name in tables & COLUMNS.keys():
        if tuple(row[1] for row in conn.execute(f"PRAGMA table_xinfo({name})")) != COLUMNS[name]:
            raise MigrationError("Unexpected table columns; conversion would risk loss.")
    return tables


def _rows(conn, table, tables):
    if table not in tables:
        return ()
    return conn.execute(f"SELECT {','.join(COLUMNS[table])} FROM {table} ORDER BY {COLUMNS[table][0]}")


def _positive(value):
    return type(value) is int and value > 0


def _decode(cipher, encrypted, token, associated):
    if type(token) is not str:
        raise MigrationError("Invalid history field type.")
    if encrypted:
        return open_sealed(cipher, token, associated)
    if token.startswith(PREFIX):
        raise MigrationError("Encrypted-looking history lacks its encryption metadata.")
    return token


def _logical(conn, tables, cipher):
    """Yield normalized, validated records in stable order, never log values."""
    checks = list(_rows(conn, "history_key_check", tables))
    markers = {row[0] for row in _rows(conn, "encrypted_chats", tables)}
    if checks:
        if len(checks) != 1 or checks[0][0] != 1 or open_sealed(cipher, checks[0][1], CHECK) != "verified":
            raise MigrationError("Saved-history key verification failed.")
    elif markers:
        raise MigrationError("Encrypted records lack a key verification record.")

    owners = set()
    for owner, username, salt, digest in _rows(conn, "accounts", tables):
        if not _positive(owner) or any(type(v) is not str for v in (username,salt,digest)):
            raise MigrationError("Invalid account record.")
        owners.add(owner)
        yield "accounts", (owner,username,salt,digest)

    chats = {}
    for cid, owner, title in _rows(conn, "owned_chats", tables):
        if not _positive(cid) or owner not in owners:
            raise MigrationError("Invalid chat ownership.")
        chats[cid] = owner
        yield "owned_chats", (cid,owner,_decode(cipher,cid in markers,title,aad(owner,cid,"title")))
    if not markers <= chats.keys():
        raise MigrationError("Orphaned encrypted metadata.")

    for mid, cid, role, content, sources in _rows(conn,"owned_messages",tables):
        if not _positive(mid) or cid not in chats or role not in ("user","assistant","system"):
            raise MigrationError("Invalid message or ownership.")
        owner = chats[cid]
        prefix = f"message:{mid}:{role}:"
        content = _decode(cipher,cid in markers,content,aad(owner,cid,prefix+"content"))
        sources = _decode(cipher,cid in markers,sources,aad(owner,cid,prefix+"sources"))
        if type(json.loads(sources)) is not list:
            raise MigrationError("Invalid message source list.")
        yield "owned_messages", (mid,cid,role,content,sources)

    for cid, expires in _rows(conn,"chat_expiry",tables):
        if cid not in chats or type(expires) is not int:
            raise MigrationError("Invalid retention record.")
        yield "chat_expiry", (cid,expires)


def _digest_record(hasher, table, record):
    hasher.update(json.dumps([table,record],ensure_ascii=True,separators=(",",":")).encode("ascii")+b"\n")


def _migrate(src, dst, cipher):
    _check_integrity(src)
    tables = _schema(src)
    dst.executescript("PRAGMA foreign_keys=ON; PRAGMA secure_delete=ON;"+SCHEMA)
    source_digest = hashlib.sha256()
    counts = {name:0 for name in REQUIRED | {"chat_expiry"}}
    owners = {}
    dst.execute("BEGIN IMMEDIATE")
    try:
        dst.execute("INSERT INTO history_key_check(id,value) VALUES(1,?)",(seal(cipher,"verified",CHECK),))
        for table, record in _logical(src,tables,cipher):
            _digest_record(source_digest,table,record)
            counts[table]+=1
            if table=="accounts":
                dst.execute("INSERT INTO accounts VALUES(?,?,?,?)",record)
            elif table=="owned_chats":
                cid,owner,title=record
                owners[cid]=owner
                dst.execute("INSERT INTO owned_chats VALUES(?,?,?)",(cid,owner,seal(cipher,title,aad(owner,cid,"title"))))
                dst.execute("INSERT INTO encrypted_chats VALUES(?)",(cid,))
            elif table=="owned_messages":
                mid,cid,role,content,sources=record
                owner=owners[cid]
                prefix=f"message:{mid}:{role}:"
                dst.execute("INSERT INTO owned_messages VALUES(?,?,?,?,?)",
                            (mid,cid,role,seal(cipher,content,aad(owner,cid,prefix+"content")),
                             seal(cipher,sources,aad(owner,cid,prefix+"sources"))))
            else:
                dst.execute("INSERT INTO chat_expiry VALUES(?,?)",record)
        # Retain AUTOINCREMENT high-water marks: never reuse prior record IDs.
        if src.execute("SELECT 1 FROM sqlite_schema WHERE name='sqlite_sequence'").fetchone():
            for name,seq in src.execute("SELECT name,seq FROM sqlite_sequence"):
                if name not in ("owned_chats","owned_messages"):
                    if name in ("chats","messages"):
                        continue
                    raise MigrationError("Unexpected sequence metadata.")
                if type(seq) is not int or seq<0:
                    raise MigrationError("Invalid sequence metadata.")
                existing=dst.execute("SELECT seq FROM sqlite_sequence WHERE name=?",(name,)).fetchone()
                if existing and seq<existing[0]:
                    raise MigrationError("Source sequence conflicts with existing IDs.")
                if existing:
                    dst.execute("UPDATE sqlite_sequence SET seq=? WHERE name=?",(seq,name))
                else:
                    dst.execute("INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)",(name,seq))
        _check_integrity(dst)
        target_digest=hashlib.sha256()
        actual={name:0 for name in counts}
        for table,record in _logical(dst,set(COLUMNS),cipher):
            _digest_record(target_digest,table,record)
            actual[table]+=1
        if actual!=counts or source_digest.digest()!=target_digest.digest():
            raise MigrationError("Destination validation failed.")
        if dst.execute("SELECT COUNT(*) FROM encrypted_chats").fetchone()[0]!=counts["owned_chats"]:
            raise MigrationError("Destination has unencrypted chat records.")
        dst.commit()
        return counts
    except BaseException:
        dst.rollback()
        raise


def migrate_copy(source, output, key):
    """Build fresh ciphertext-only database, publish atomically without overwrite."""
    cipher=cipher_from_key(key)
    source=Path(source).absolute()
    output=Path(output).absolute()
    if source.is_symlink() or not source.is_file() or not stat.S_ISREG(source.stat().st_mode):
        raise MigrationError("Source must be an existing regular file, not a symlink.")
    if os.path.lexists(output) or not output.parent.is_dir():
        raise MigrationError("Output must be a new path in an existing private directory.")
    if source.resolve()==output.resolve():
        raise MigrationError("Source and output must differ.")
    _require_offline(source)
    before=_fingerprint(source)
    fd,name=tempfile.mkstemp(prefix=".genai-migration-",suffix=".db",dir=output.parent)
    os.close(fd)
    work=Path(name)
    try:
        with closing(_open_readonly(source)) as src, closing(sqlite3.connect(work)) as dst:
            counts=_migrate(src,dst,cipher)
        _require_offline(source)
        if _fingerprint(source)!=before:
            raise MigrationError("Source changed during migration; stop the app before trying again.")
        # Flush fresh file, then link without replacing any existing destination.
        if os.name=="posix":
            os.chmod(work,0o600)
        with work.open("rb") as file:
            os.fsync(file.fileno())
        os.link(work,output)
        return counts
    except (sqlite3.Error,ValueError,OSError) as exc:
        if isinstance(exc,HistoryLocked):
            raise MigrationError("Saved-history key or ciphertext integrity check failed.") from None
        raise MigrationError("Copy migration failed; no destination was published. Check the documented prerequisites.") from None
    finally:
        # Only remove files created by this invocation, never source/output.
        for path in [work,*_sidecars(work)]:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                # A leftover private encrypted temp copy never alters source/output.
                pass


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source",help="Stopped, clean owner-scoped source database")
    parser.add_argument("output",help="New output path in private directory")
    parser.add_argument("--confirm-offline",action="store_true",help="Confirm app stopped and source backup retained")
    args=parser.parse_args()
    if not args.confirm_offline:
        parser.error("Stop the app, keep a separate backup, and confirm offline operation.")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error",getpass.GetPassWarning)
            key=getpass.getpass("Private history key: ")
            confirm=getpass.getpass("Confirm private history key: ")
        if key!=confirm:
            raise MigrationError("Key confirmation did not match.")
        counts=migrate_copy(args.source,args.output,key)
    except (MigrationError,HistoryLocked,getpass.GetPassWarning,EOFError,KeyboardInterrupt):
        parser.exit(1,"Migration refused or failed; no changes to source. Review HISTORY_MIGRATION.md.\n")
    print("Encrypted copy created and verified. Source unchanged.")
    print("Accounts: {accounts}; chats: {owned_chats}; messages: {owned_messages}; retention: {chat_expiry}.".format(**counts))


if __name__=="__main__":
    main()
