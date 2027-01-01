"""Offline tests with mock HTTP transport and synthetic users only."""
import json, subprocess, sys
from pathlib import Path
from unittest.mock import patch

import pytest
import httpx
from streamlit.testing.v1 import AppTest

from core.models import list_ollama_models, stream_chat
from database import db
from security.validation import clean_message
from security import provider_urls as pu
from services import code_executor

@pytest.fixture
def url(monkeypatch,tmp_path):
    monkeypatch.setenv("GENAI_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("GENAI_HISTORY_KEY", "YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE=")
    monkeypatch.setenv("GENAI_MODE", "local")
    monkeypatch.setenv("OLLAMA_BASE_URL", "http://localhost:11434")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.com/v1")
    monkeypatch.setattr(pu.socket, "getaddrinfo", lambda *a, **k: [(2,1,6,"",("8.8.8.8",443))])
    def fake(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200,json={"models":[{"name":"tiny"}]})
        if request.url.path == "/api/chat":
            return httpx.Response(200,text='{"message":{"content":"Hello"}}\n')
        chunk={"id":"1","object":"chat.completion.chunk","created":0,"model":"m","choices":[{"index":0,"delta":{"content":"Hi"}}]}
        return httpx.Response(200,text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n",headers={"Content-Type":"text/event-stream"})
    monkeypatch.setattr(pu.httpx,"HTTPTransport",lambda **kw:httpx.MockTransport(fake))
    yield "http://localhost:11434"

def test_both_providers(url):
    cfg={"model":"m","key":"k","temperature":0.5,"max_tokens":64}
    assert list_ollama_models(url)==["tiny"]
    assert "".join(stream_chat({**cfg,"provider":"Ollama","url":url},[]))=="Hello"
    assert "".join(stream_chat({**cfg,"provider":"OpenAI-compatible","url":"https://example.com/v1"},[]))=="Hi"

def test_chat_end_to_end_and_delete(url):
    owner=db.provision_user("alice","local test password")
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=20).run()
    assert not app.chat_input
    app.text_input[0].set_value("alice")
    app.text_input[1].set_value("local test password")
    app.button[0].click().run()
    assert not app.exception
    app.chat_input[0].set_value("hi").run()
    assert not app.exception
    chat_id=db.list_chats(owner)[0][0]
    assert [m["content"] for m in db.get_messages(owner,chat_id)]==["hi","Hello"]
    db.delete_chat(owner,chat_id)
    assert db.get_messages(owner,chat_id)==[]

def test_validation():
    with pytest.raises(ValueError):
        clean_message("   ")


def test_sandbox_rules(monkeypatch):
    command = code_executor.build_command("x")
    assert "none" in command and "--read-only" in command and "-v" not in command
    monkeypatch.setattr(code_executor.shutil, "which", lambda _: None)
    assert not code_executor.run_code("print(1)")["ok"]


def test_timeout(monkeypatch):
    monkeypatch.setattr(code_executor.shutil, "which", lambda _: "docker")
    monkeypatch.setattr(code_executor, "build_command",
                        lambda _: [sys.executable, "-c", "import time; time.sleep(30)"])
    monkeypatch.setattr(code_executor.subprocess, "run", lambda *a, **k: None)
    assert "exceeded" in code_executor.run_code("", timeout=1)["output"]


def test_runner_reports_errors():
    done = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / "sandbox/runner.py")], input="1/0",
                          capture_output=True, text=True, check=True)
    assert "ZeroDivisionError" in json.loads(done.stdout)["output"]


def test_two_ui_sessions_isolated(url):
    alice = db.provision_user("alice", "local test password A")
    bob = db.provision_user("bob", "local test password B")
    apath = str(Path(__file__).resolve().parents[1] / "app.py")
    def login(name, password):
        app = AppTest.from_file(apath, default_timeout=20).run()
        assert not app.chat_input
        app.text_input[0].set_value(name)
        app.text_input[1].set_value(password)
        app.button[0].click().run()
        assert not app.exception
        return app
    a = login("alice", "local test password A")
    a.chat_input[0].set_value("alice private note").run()
    assert not a.exception
    aid = db.list_chats(alice)[0][0]
    b = login("bob", "local test password B")
    assert not any(i.label == "alice private note" for i in b.button)
    b.chat_input[0].set_value("bob private note").run()
    assert not b.exception
    assert len(db.list_chats(bob)) == 1
    assert db.get_messages(bob, aid) == []
    assert not any(i.label == "alice private note" for i in b.button)
    next(i for i in b.button if i.label == "Sign out").click().run()
    assert not b.chat_input
    assert db.list_chats(alice) == [(aid, "alice private note")]


def test_blocked_model_entry_points(url, monkeypatch):
    monkeypatch.setenv("GENAI_MODE", "hosted")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://example.com/v1")
    monkeypatch.setattr(pu.socket, "getaddrinfo", lambda *a, **kw: [(2,1,6,"",("127.0.0.1",443))])
    cfg = {"provider":"OpenAI-compatible","url":"https://example.com/v1",
           "model":"dummy","key":"dummy","temperature":0.5,"max_tokens":64}
    calls = []
    monkeypatch.setattr(pu.httpx, "HTTPTransport", lambda **kw: calls.append(kw))
    with pytest.raises(ValueError):
        list_ollama_models(url)
    with pytest.raises(ValueError):
        list(stream_chat(cfg, []))
    assert not calls


def test_ephemeral_never_persists(url):
    owner=db.provision_user("alice","local test password")
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=20).run()
    app.text_input[0].set_value("alice")
    app.text_input[1].set_value("local test password")
    app.button[0].click().run()
    next(i for i in app.checkbox if "Temporary chat" in i.label).check().run()
    app.chat_input[0].set_value("private dummy").run()
    assert not app.exception
    assert db.list_chats(owner)==[]
    assert len(app.session_state["ephemeral_messages"])==2
    next(i for i in app.button if i.label=="Sign out").click().run()
    assert "ephemeral_messages" not in app.session_state


def test_retention_only_opted_in(url, monkeypatch):
    import os, stat
    from unittest.mock import patch
    a=db.provision_user("alice","local test password")
    b=db.provision_user("bob","local test password")
    old=db.create_chat(a,"old")
    exp=db.create_chat(a,"expires",7)
    other=db.create_chat(b,"other")
    with patch.object(db.time,"time",return_value=10**12):
        assert db.list_chats(a)==[(old,"old")]
        assert not db.chat_exists(a,exp)
        assert db.list_chats(b)==[(other,"other")]
    if os.name=="posix":
        assert stat.S_IMODE(os.stat(os.environ["GENAI_DB"]).st_mode)==0o600


def test_bad_request_never_retries_without_cap(url,monkeypatch):
    requests=[]
    def fake(request):
        requests.append(json.loads(request.content))
        return httpx.Response(400,json={"error":{"message":"unsupported","type":"invalid_request_error"}})
    monkeypatch.setattr(pu.httpx,"HTTPTransport",lambda **kw:httpx.MockTransport(fake))
    cfg={"model":"m","provider":"OpenAI-compatible","key":"dummy","temperature":0.5,"max_tokens":64,"url":"https://example.com/v1"}
    with pytest.raises(Exception):
        list(stream_chat(cfg,[]))
    assert len(requests)==1
    assert requests[0]["max_tokens"]==64


def test_budget_reserved_and_current_preserved():
    from services.chat_service import build_messages,cost
    history=[{"role":"user","content":"x"*2000},{"role":"assistant","content":"y"*2000},{"role":"user","content":"current"}]
    out=build_messages(history,[{"content":"Z"*2000}],1024,128)
    assert out[-1]["content"]=="current"
    assert sum(cost(x) for x in out)+128+64<=1024
    with pytest.raises(ValueError):
        build_messages([{"role":"user","content":"x"*2000}],[],1024,128)


def test_sandbox_schema_and_images():
    import base64,io
    from PIL import Image
    for data in (b"null",b"[]",b'{"ok":1,"output":"","images":[]}',b'{"ok":true,"output":1,"images":[]}',b'{"ok":true,"output":"","images":["bad"]}'):
        assert not code_executor.validate_result(data)["ok"]
    good=io.BytesIO()
    Image.new("RGB",(4,4)).save(good,format="PNG")
    encoded=base64.b64encode(good.getvalue()).decode()
    assert code_executor.validate_result(json.dumps({"ok":True,"output":"ok","images":[encoded]}))["ok"]
    assert not code_executor.validate_result(json.dumps({"ok":True,"output":"ok","images":[encoded]*5}))["ok"]


def test_global_busy_cap(monkeypatch):
    assert code_executor.SLOTS.acquire(False)
    assert code_executor.SLOTS.acquire(False)
    try:
        monkeypatch.setattr(code_executor.shutil,"which",lambda _: pytest.fail("must not launch"))
        assert "busy" in code_executor.run_code("print(1)")["output"]
    finally:
        code_executor.SLOTS.release()
        code_executor.SLOTS.release()


def test_sandbox_rejects_oversized_raw_and_image():
    import base64,io
    from PIL import Image
    assert not code_executor.validate_result(b"x"*(code_executor.LIMIT+1))["ok"]
    assert not code_executor.validate_result(json.dumps({"ok":True,"output":"","images":["A"*1_400_000]}))["ok"]
    huge=io.BytesIO()
    Image.new("RGB",(4097,1)).save(huge,format="PNG")
    assert not code_executor.validate_result(json.dumps({"ok":True,"output":"","images":[base64.b64encode(huge.getvalue()).decode()]}))["ok"]


def test_encrypted_ui_and_locked_temporary_mode(url,monkeypatch):
    import base64
    key=base64.urlsafe_b64encode(b"z"*32).decode()
    monkeypatch.setenv("GENAI_ENCRYPT_NEW_CHATS","1")
    monkeypatch.setenv("GENAI_HISTORY_KEY",key)
    owner=db.provision_user("alice","local test password")
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=20).run()
    app.text_input[0].set_value("alice")
    app.text_input[1].set_value("local test password")
    app.button[0].click().run()
    app.chat_input[0].set_value("encrypted dummy").run()
    assert not app.exception
    cid=db.list_chats(owner)[0][0]
    assert db.chat_is_encrypted(owner,cid)
    assert db.get_messages(owner,cid)[0]["content"]=="encrypted dummy"
    monkeypatch.delenv("GENAI_HISTORY_KEY")
    app.run()
    assert not app.exception
    assert not app.chat_input
    assert any("locked" in error.value.lower() for error in app.error)
    next(i for i in app.checkbox if "Temporary chat" in i.label).check().run()
    app.chat_input[0].set_value("temporary dummy").run()
    assert not app.exception
    monkeypatch.setenv("GENAI_HISTORY_KEY",key)
    assert db.list_chats(owner)==[(cid,"encrypted dummy")]


def test_fresh_ui_without_key_can_only_use_temporary_chat(url,monkeypatch):
    import os,sqlite3
    from contextlib import closing
    owner=db.provision_user("alice","local test password")
    monkeypatch.delenv("GENAI_HISTORY_KEY",raising=False)
    app=AppTest.from_file(str(Path(__file__).resolve().parents[1]/"app.py"),default_timeout=20).run()
    app.text_input[0].set_value("alice")
    app.text_input[1].set_value("local test password")
    app.button[0].click().run()
    assert not app.exception
    assert not app.chat_input
    assert any("locked" in error.value.lower() for error in app.error)
    next(i for i in app.checkbox if "Temporary chat" in i.label).check().run()
    app.chat_input[0].set_value("temporary only").run()
    assert not app.exception
    assert len(app.session_state["ephemeral_messages"])==2
    with closing(sqlite3.connect(os.environ["GENAI_DB"])) as conn:
        assert conn.execute("SELECT COUNT(*) FROM owned_chats").fetchone()==(0,)
        assert conn.execute("SELECT COUNT(*) FROM owned_messages").fetchone()==(0,)
