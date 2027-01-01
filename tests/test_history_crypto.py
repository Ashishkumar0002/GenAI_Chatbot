"""Only disposable synthetic records and keys."""
import base64
import sqlite3
from contextlib import closing

import pytest

from database import db
from security.chat_crypto import HistoryLocked


@pytest.fixture
def encrypted(monkeypatch,tmp_path):
    path=tmp_path/"dummy.db"
    monkeypatch.setenv("GENAI_DB",str(path))
    monkeypatch.delenv("GENAI_ENCRYPT_NEW_CHATS",raising=False)
    monkeypatch.delenv("GENAI_HISTORY_KEY",raising=False)
    alice=db.provision_user("alice","dummy password 123")
    bob=db.provision_user("bob","dummy password 123")
    # Seed old-format records directly in this disposable fixture (never via app writes).
    with closing(sqlite3.connect(path)) as conn, conn:
        old=conn.execute("INSERT INTO owned_chats(owner_id,title) VALUES(?,?)", (alice,"legacy title")).lastrowid
        conn.execute("INSERT INTO owned_messages(chat_id,role,content,sources) VALUES(?,?,?,?)", (old,"user","legacy message","[]"))
    key=base64.urlsafe_b64encode(b"a"*32).decode()
    monkeypatch.setenv("GENAI_HISTORY_KEY",key)
    return path,alice,bob,old,key


def test_encrypted_roundtrip_search_and_legacy_unchanged(encrypted):
    path,a,b,old,key=encrypted
    cid=db.create_chat(a,"secret title")
    db.add_message(a,cid,"user","secret message",[{"title":"source secret","url":"https://example.test"}])
    assert db.list_chats(a,"secret message")==[(cid,"secret title")]
    assert db.get_messages(a,cid)[0]["sources"][0]["title"]=="source secret"
    assert db.get_messages(b,cid)==[]
    db.add_message(b,cid,"assistant","intrusion")
    db.rename_chat(b,cid,"intrusion")
    db.clear_chat(b,cid)
    db.delete_chat(b,cid)
    assert len(db.get_messages(a,cid))==1
    db.rename_chat(a,cid,"new secret title")
    assert db.list_chats(a,"new secret title")==[(cid,"new secret title")]
    assert db.chat_is_encrypted(a,cid)
    assert not db.chat_is_encrypted(a,old)
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT title FROM owned_chats WHERE id=?",(old,)).fetchone()==("legacy title",)
        assert conn.execute("SELECT content FROM owned_messages WHERE chat_id=?",(old,)).fetchone()==("legacy message",)
        assert conn.execute("SELECT title FROM owned_chats WHERE id=?",(cid,)).fetchone()[0].startswith("enc:v1:")
        assert all(v.startswith("enc:v1:") for v in conn.execute("SELECT content,sources FROM owned_messages WHERE chat_id=?",(cid,)).fetchone())
    raw=path.read_bytes()
    for text in (b"secret title",b"secret message",b"source secret",b"new secret title"):
        assert text not in raw


def test_wrong_missing_key_no_downgrade(encrypted,monkeypatch):
    path,a,b,old,key=encrypted
    cid=db.create_chat(a,"secret")
    db.add_message(a,cid,"user","data")
    for bad in ("bad",base64.urlsafe_b64encode(b"b"*32).decode(),""):
        monkeypatch.setenv("GENAI_HISTORY_KEY",bad)
        monkeypatch.delenv("GENAI_ENCRYPT_NEW_CHATS",raising=False)
        assert db.authenticate("alice","dummy password 123")==a
        for action in (lambda:db.create_chat(a,"no downgrade"),lambda:db.get_messages(a,cid),
                       lambda:db.add_message(a,cid,"user","no write"),lambda:db.rename_chat(a,cid,"no rename"),
                       lambda:db.delete_all(a)):
            with pytest.raises(HistoryLocked):
                action()
    monkeypatch.setenv("GENAI_HISTORY_KEY",key)
    assert db.get_messages(a,cid)[0]["content"]=="data"
    assert db.list_chats(a)==[(cid,"secret"),(old,"legacy title")]
    assert db.chat_is_encrypted(a,db.create_chat(a,"still encrypted"))


def test_authenticated_binding_rejects_ciphertext_swap(encrypted):
    path,a,b,old,key=encrypted
    first=db.create_chat(a,"first")
    second=db.create_chat(a,"second")
    db.add_message(a,first,"user","alpha")
    db.add_message(a,second,"user","beta")
    with closing(sqlite3.connect(path)) as conn,conn:
        token=conn.execute("SELECT content FROM owned_messages WHERE chat_id=?",(first,)).fetchone()[0]
        conn.execute("UPDATE owned_messages SET content=? WHERE chat_id=?",(token,second))
    with pytest.raises(HistoryLocked):
        db.get_messages(a,second)
    assert db.get_messages(a,first)[0]["content"]=="alpha"


def test_invalid_initial_key_fails_before_create(encrypted,monkeypatch):
    path,a,b,old,key=encrypted
    monkeypatch.setenv("GENAI_HISTORY_KEY","not a key")
    with pytest.raises(HistoryLocked):
        db.create_chat(a,"never save")
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM owned_chats").fetchone()==(1,)
        assert conn.execute("SELECT COUNT(*) FROM history_key_check").fetchone()==(0,)


def test_synthetic_copy_migration_rehearsal(encrypted,monkeypatch,tmp_path):
    # Rehearse a future owner-approved copy-only approach on dummy records.
    path,a,b,old,key=encrypted
    original=db.get_messages(a,old)
    original_title=db.list_chats(a)[0][1]
    target=tmp_path/"encrypted-copy.db"
    before=path.read_bytes()
    monkeypatch.setenv("GENAI_DB",str(target))
    new_owner=db.provision_user("alice","dummy password 123")
    copied=db.create_chat(new_owner,original_title)
    for message in original:
        db.add_message(new_owner,copied,message["role"],message["content"],message["sources"])
    assert db.chat_is_encrypted(new_owner,copied)
    assert db.get_messages(new_owner,copied)==original
    assert db.list_chats(new_owner)==[(copied,original_title)]
    assert b"legacy message" not in target.read_bytes()
    assert b"legacy title" not in target.read_bytes()
    assert path.read_bytes()==before


def test_no_key_fresh_database_and_legacy_read_only(encrypted,monkeypatch):
    path,a,b,old,key=encrypted
    monkeypatch.delenv("GENAI_HISTORY_KEY",raising=False)
    assert db.authenticate("alice","dummy password 123")==a
    for action in (lambda:db.create_chat(a,"not saved"),lambda:db.list_chats(a),
                   lambda:db.get_messages(a,old),lambda:db.add_message(a,old,"user","no save")):
        with pytest.raises(HistoryLocked):
            action()
    with closing(sqlite3.connect(path)) as conn:
        assert conn.execute("SELECT COUNT(*) FROM owned_chats").fetchone()==(1,)
        assert conn.execute("SELECT COUNT(*) FROM owned_messages").fetchone()==(1,)
    monkeypatch.setenv("GENAI_HISTORY_KEY",key)
    for action in (lambda:db.add_message(a,old,"user","no save"),lambda:db.rename_chat(a,old,"no rename"),
                   lambda:db.clear_chat(a,old),lambda:db.delete_chat(a,old)):
        with pytest.raises(HistoryLocked):
            action()
    db.create_chat(a,"new encrypted")
    db.delete_all(a)
    assert db.get_messages(a,old)[0]["content"]=="legacy message"
    assert db.list_chats(a)==[(old,"legacy title")]
