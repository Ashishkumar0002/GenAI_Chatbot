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
    done = subprocess.run([sys.executable, "sandbox/runner.py"], input="1/0",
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
