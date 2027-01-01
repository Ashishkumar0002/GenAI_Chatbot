import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import httpx
from database import db
from security import provider_urls as pu


class Isolation(unittest.TestCase):
    def test_owner_scope_and_legacy_untouched(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {"GENAI_DB": str(Path(d)/"test.db"), "GENAI_HISTORY_KEY":"YWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWFhYWE="}):
            with closing(sqlite3.connect(os.environ["GENAI_DB"])) as conn, conn:
                conn.execute("CREATE TABLE chats(id INTEGER PRIMARY KEY, title TEXT)")
                conn.execute("INSERT INTO chats VALUES(1,'legacy')")
            a=db.provision_user("Alice", "dummy password A")
            b=db.provision_user("Bob", "dummy password B")
            self.assertEqual(db.authenticate("ALICE", "dummy password A"), a)
            self.assertIsNone(db.authenticate("Alice", "wrong password"))
            self.assertIsNone(db.authenticate("nobody", "wrong password"))
            ac=db.create_chat(a, "private A")
            bc=db.create_chat(b, "private B")
            db.add_message(a, ac, "user", "A secret")
            db.add_message(b, bc, "user", "B secret")
            self.assertEqual(db.list_chats(a), [(ac,"private A")])
            self.assertEqual(db.list_chats(b, "A secret"), [])
            self.assertEqual(db.get_messages(b, ac), [])
            db.add_message(b, ac, "user", "intrusion")
            db.rename_chat(b, ac, "intrusion")
            db.clear_chat(b, ac)
            db.delete_chat(b, ac)
            self.assertEqual(db.list_chats(a), [(ac,"private A")])
            self.assertEqual(db.get_messages(a,ac)[0]["content"],"A secret")
            self.assertEqual(len(db.get_messages(a,ac)),1)
            db.delete_all(b)
            self.assertEqual(db.list_chats(b), [])
            self.assertEqual(db.list_chats(a), [(ac,"private A")])
            with closing(sqlite3.connect(os.environ["GENAI_DB"])) as conn, conn:
                self.assertEqual(conn.execute("SELECT title FROM chats").fetchall(), [("legacy",)])
                self.assertNotEqual(conn.execute("SELECT password_hash FROM accounts LIMIT 1").fetchone()[0],"dummy password A")
            with self.assertRaises(PermissionError):
                db.list_chats(None)


class Provider(unittest.TestCase):
    def test_block_and_pin(self):
        with patch.dict(os.environ, {"GENAI_MODE":"hosted","OPENAI_BASE_URL":"https://example.com/v1","OLLAMA_BASE_URL":"http://localhost:11434"}):
            fake=lambda *args,**kw: [(2,1,6,"",("8.8.8.8",443))]
            with patch.object(pu.socket,"getaddrinfo",side_effect=fake):
                self.assertEqual(pu.approved_url("https://example.com/v1","OpenAI-compatible"),"https://example.com/v1")
                for url in ("https://other.example/v1","https://example.com@169.254.169.254/v1","http://example.com/v1"):
                    with self.assertRaises(ValueError):
                        pu.approved_url(url,"OpenAI-compatible")
                with self.assertRaises(ValueError):
                    pu.approved_url("http://localhost:11434","Ollama")
                transport=pu.ApprovedTransport("https://example.com/v1","OpenAI-compatible")
                def reply(request):
                    self.assertEqual(request.url.host,"8.8.8.8")
                    self.assertEqual(request.headers["Host"],"example.com")
                    self.assertEqual(request.extensions["sni_hostname"],"example.com")
                    return httpx.Response(200,json={"ok":True})
                transport.transport = httpx.MockTransport(reply)
                with httpx.Client(transport=transport,trust_env=False) as client:
                    self.assertEqual(client.post("https://example.com/v1/chat/completions").json(),{"ok":True})
                    with self.assertRaises(ValueError):
                        client.get("https://example.com/other")
                test=pu.ApprovedTransport("https://example.com/v1","OpenAI-compatible")
                test.transport=httpx.MockTransport(lambda req:httpx.Response(302,headers={"Location":"http://127.0.0.1/"}))
                with httpx.Client(transport=test,trust_env=False) as client:
                    with self.assertRaises(ValueError):
                        client.post("https://example.com/v1/chat/completions")
            with patch.object(pu.socket,"getaddrinfo",return_value=[(2,1,6,"",("169.254.169.254",443))]):
                with self.assertRaises(ValueError):
                    pu.approved_url("https://example.com/v1","OpenAI-compatible")
            with patch.dict(os.environ,{"GENAI_MODE":"local"}):
                self.assertEqual(pu.approved_url("http://localhost:11434","Ollama"),"http://localhost:11434")


if __name__=="__main__":
    unittest.main()
