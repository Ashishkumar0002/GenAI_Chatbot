"""Synthetic-only migration regression tests; never opens actual chat history."""
import base64
import sqlite3
from contextlib import closing

import pytest
from database import db
from migrate_history import migrate_copy, MigrationError
from security.chat_crypto import HistoryLocked

KEY=base64.urlsafe_b64encode(b"k"*32).decode()
BAD=base64.urlsafe_b64encode(b"b"*32).decode()


@pytest.fixture
def legacy(monkeypatch,tmp_path):
    path=tmp_path/"source.db"
    monkeypatch.setenv("GENAI_DB",str(path))
    monkeypatch.setenv("GENAI_HISTORY_KEY",KEY)
    a=db.provision_user("dummy-a","dummy password 1")
    b=db.provision_user("dummy-b","dummy password 2")
    with closing(sqlite3.connect(path)) as conn,conn:
        old=conn.execute("INSERT INTO owned_chats(owner_id,title) VALUES(?,?)",(a,"legacy title")).lastrowid
        conn.execute("INSERT INTO owned_messages(chat_id,role,content,sources) VALUES(?,?,?,?)",
                     (old,"user","plain dummy secret",'[{"title":"plain source","url":"https://example.test"}]'))
        conn.execute("INSERT INTO chat_expiry VALUES(?,?)",(old,10**12))
        # Artificial sequence high-water mark.
        conn.execute("UPDATE sqlite_sequence SET seq=100 WHERE name='owned_chats'")
    new=db.create_chat(b,"encrypted title")
    db.add_message(b,new,"assistant","encrypted dummy secret")
    return path,a,b,old,new


def test_copy_mixed_history_preserves_accounts_ownership_and_source(legacy,monkeypatch,tmp_path):
    path,a,b,old,new=legacy
    before=path.read_bytes()
    output=tmp_path/"new.db"
    counts=migrate_copy(path,output,KEY)
    assert counts=={"accounts":2,"owned_chats":2,"owned_messages":2,"chat_expiry":1}
    assert path.read_bytes()==before
    raw=output.read_bytes()
    for marker in (b"legacy title",b"plain dummy secret",b"plain source",b"encrypted dummy secret"):
        assert marker not in raw
    monkeypatch.setenv("GENAI_DB",str(output))
    assert db.authenticate("dummy-a","dummy password 1")==a
    assert db.authenticate("dummy-b","dummy password 2")==b
    assert db.list_chats(a)==[(old,"legacy title")]
    assert db.get_messages(a,old)[0]["sources"][0]["title"]=="plain source"
    assert db.get_messages(b,old)==[]
    assert db.get_messages(b,new)[0]["content"]=="encrypted dummy secret"
    assert db.chat_is_encrypted(a,old)
    assert db.chat_is_encrypted(b,new)
    with closing(sqlite3.connect(output)) as conn:
        assert conn.execute("SELECT expires FROM chat_expiry WHERE chat_id=?",(old,)).fetchone()==(10**12,)
    assert db.create_chat(a,"future")>new
    assert path.read_bytes()==before


def test_refuse_existing_output_and_same_path(legacy,tmp_path):
    path,*_=legacy
    before=path.read_bytes()
    output=tmp_path/"existing.db"
    output.write_bytes(b"do not replace")
    for destination in (path,output):
        with pytest.raises(MigrationError):
            migrate_copy(path,destination,KEY)
    assert output.read_bytes()==b"do not replace"
    assert path.read_bytes()==before


@pytest.mark.parametrize("key",[BAD,"invalid",""])
def test_wrong_or_invalid_key_refuses_without_output(legacy,tmp_path,key):
    path,*_=legacy
    before=path.read_bytes()
    output=tmp_path/"failed.db"
    with pytest.raises((MigrationError,HistoryLocked)):
        migrate_copy(path,output,key)
    assert not output.exists()
    assert not list(tmp_path.glob(".genai-migration-*"))
    assert path.read_bytes()==before


def test_corruption_rolls_back_and_refuses_output(legacy,tmp_path):
    path,a,b,old,new=legacy
    with closing(sqlite3.connect(path)) as conn,conn:
        conn.execute("UPDATE owned_messages SET content='enc:v1:bad' WHERE chat_id=?",(new,))
    before=path.read_bytes()
    output=tmp_path/"failed.db"
    with pytest.raises(MigrationError):
        migrate_copy(path,output,KEY)
    assert not output.exists()
    assert not list(tmp_path.glob(".genai-migration-*"))
    assert path.read_bytes()==before


def test_unowned_legacy_refused_without_reassignment(legacy,tmp_path):
    path,*_=legacy
    with closing(sqlite3.connect(path)) as conn,conn:
        conn.execute("CREATE TABLE chats(id INTEGER PRIMARY KEY,title TEXT)")
        conn.execute("INSERT INTO chats VALUES(1,'unowned dummy')")
    before=path.read_bytes()
    output=tmp_path/"failed.db"
    with pytest.raises(MigrationError,match="Unowned"):
        migrate_copy(path,output,KEY)
    assert not output.exists()
    assert path.read_bytes()==before


def test_sidecar_refused_without_touching_source(legacy,tmp_path):
    path,*_=legacy
    sidecar=path.with_name(path.name+"-wal")
    sidecar.write_bytes(b"dummy-sidecar")
    before=path.read_bytes()
    with pytest.raises(MigrationError,match="sidecars"):
        migrate_copy(path,tmp_path/"failed.db",KEY)
    assert sidecar.read_bytes()==b"dummy-sidecar"
    assert path.read_bytes()==before


def test_orphan_and_invalid_json_fail_closed(legacy,tmp_path):
    path,a,b,old,new=legacy
    with closing(sqlite3.connect(path)) as conn,conn:
        conn.execute("UPDATE owned_messages SET sources='not-json' WHERE chat_id=?",(old,))
    before=path.read_bytes()
    with pytest.raises(MigrationError):
        migrate_copy(path,tmp_path/"failed.db",KEY)
    assert path.read_bytes()==before
    assert not (tmp_path/"failed.db").exists()


def test_cli_owner_confirmation_and_hidden_key(legacy,tmp_path,monkeypatch,capsys):
    import sys
    import migrate_history
    path,*_=legacy
    before=path.read_bytes()
    output=tmp_path/"cli-new.db"
    prompts=[]
    def private_input(prompt):
        prompts.append(prompt)
        return KEY
    monkeypatch.setattr(migrate_history.getpass,"getpass",private_input)
    monkeypatch.setattr(sys,"argv",["migrate_history.py",str(path),str(output)])
    with pytest.raises(SystemExit) as error:
        migrate_history.main()
    assert error.value.code!=0
    assert prompts==[]
    assert not output.exists()
    capsys.readouterr()
    monkeypatch.setattr(sys,"argv",["migrate_history.py",str(path),str(output),"--confirm-offline"])
    migrate_history.main()
    result=capsys.readouterr()
    assert len(prompts)==2
    assert output.exists()
    assert KEY not in result.out+result.err
    assert "plain dummy secret" not in result.out+result.err
    assert "Accounts: 2; chats: 2; messages: 2;" in result.out
    assert path.read_bytes()==before


def test_plaintext_source_without_encryption_metadata(legacy,tmp_path,monkeypatch):
    path,a,b,old,new=legacy
    # Build an earlier owner-scoped format from an independent synthetic fixture.
    source=tmp_path/"old-format.db"
    with closing(sqlite3.connect(source)) as conn,conn:
        conn.executescript("""
            CREATE TABLE accounts(id INTEGER PRIMARY KEY,username TEXT NOT NULL,salt TEXT NOT NULL,password_hash TEXT NOT NULL);
            CREATE TABLE owned_chats(id INTEGER PRIMARY KEY AUTOINCREMENT,owner_id INTEGER NOT NULL,title TEXT NOT NULL);
            CREATE TABLE owned_messages(id INTEGER PRIMARY KEY AUTOINCREMENT,chat_id INTEGER NOT NULL,role TEXT NOT NULL,content TEXT NOT NULL,sources TEXT NOT NULL);
            INSERT INTO accounts VALUES(5,'dummy','test salt','test hash');
            INSERT INTO owned_chats VALUES(10,5,'old dummy title');
            INSERT INTO owned_messages VALUES(30,10,'user','old dummy text','[]');
        """)
    before=source.read_bytes()
    output=tmp_path/"new-format.db"
    migrate_copy(source,output,KEY)
    monkeypatch.setenv("GENAI_DB",str(output))
    assert db.list_chats(5)==[(10,"old dummy title")]
    assert db.get_messages(5,10)[0]["content"]=="old dummy text"
    assert db.chat_is_encrypted(5,10)
    assert source.read_bytes()==before


def test_output_race_refuses_without_overwriting(legacy,tmp_path,monkeypatch):
    import migrate_history
    path,*_=legacy
    before=path.read_bytes()
    output=tmp_path/"race.db"
    real_link=migrate_history.os.link
    def competing_link(src,dst):
        output.write_bytes(b"competing file")
        return real_link(src,dst)
    monkeypatch.setattr(migrate_history.os,"link",competing_link)
    with pytest.raises(MigrationError):
        migrate_copy(path,output,KEY)
    assert output.read_bytes()==b"competing file"
    assert path.read_bytes()==before
    assert not list(tmp_path.glob(".genai-migration-*"))
