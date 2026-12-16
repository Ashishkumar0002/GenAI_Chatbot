"""All tests run offline against a small stand-in server."""
import json, subprocess, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from streamlit.testing.v1 import AppTest

from core.models import list_ollama_models, stream_chat
from database import db
from security.validation import clean_message
from services import code_executor


class Fake(BaseHTTPRequestHandler):
    def reply(self, body: str) -> None:
        self.send_response(200)
        kind = "text/event-stream" if body.startswith("data:") else "application/json"
        self.send_header("Content-Type", kind)
        self.end_headers()
        self.wfile.write(body.encode())

    def do_GET(self):
        self.reply(json.dumps({"models": [{"name": "tiny"}]}))

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/chat":
            self.reply(json.dumps({"message": {"content": "Hello"}}) + "\n")
        else:
            chunk = {"id": "1", "object": "chat.completion.chunk", "created": 0,
                     "model": "m", "choices": [{"index": 0, "delta": {"content": "Hi"}}]}
            self.reply(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")


@pytest.fixture
def url(monkeypatch, tmp_path):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    address = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("GENAI_DB", str(tmp_path / "t.db"))
    monkeypatch.setenv("OLLAMA_BASE_URL", address)
    yield address
    server.shutdown()


def test_both_providers(url):
    cfg = {"model": "m", "key": "k", "temperature": 0.5, "max_tokens": 64}
    assert list_ollama_models(url) == ["tiny"]
    assert "".join(stream_chat({**cfg, "provider": "Ollama", "url": url}, [])) == "Hello"
    other = {**cfg, "provider": "OpenAI-compatible", "url": url + "/v1"}
    assert "".join(stream_chat(other, [])) == "Hi"


def test_chat_end_to_end_and_delete(url):
    app = AppTest.from_file("../app.py", default_timeout=20).run()
    app.chat_input[0].set_value("hi").run()
    assert not app.exception
    chat_id = db.list_chats()[0][0]
    assert [m["content"] for m in db.get_messages(chat_id)] == ["hi", "Hello"]
    db.delete_chat(chat_id)
    assert db.get_messages(chat_id) == []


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
