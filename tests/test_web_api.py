"""FastAPI Web UI & API integration tests for MayaKeeps."""
from __future__ import annotations

import time

from fastapi.testclient import TestClient
import pytest

from mayakeeps import citemem_store, config, web


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "mayakeeps.db")
    monkeypatch.setattr(config, "MEMORY_DB_PATH", tmp_path / "mayakeeps_memory.db")
    monkeypatch.setattr(config, "WEB_AUTH_TOKEN", "")
    monkeypatch.setattr(config, "state_root", lambda: tmp_path / "state")
    monkeypatch.setattr(config, "EMBEDDING_PROVIDER", "lexical")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(web, "_active_session_id", None)
    with TestClient(web.app) as c:
        yield c


def test_health_index_and_onboarding_status(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "MayaKeeps" in r.text
    assert "CiteMem" in r.text

    h = client.get("/health").json()
    assert h["status"] == "ok"
    assert h["memory_engine"] == "citemem"
    assert h["configured"] is False

    ms = client.get("/models/status").json()
    assert ms["settings"]["configured"] is False
    assert ms["embedding"]["retrieval_mode"] == "lexical"


def test_memory_inspector_endpoints_end_to_end(client):
    # Seed a CiteMem record directly so we can exercise list / history / verify / refute via HTTP.
    mem, _ = citemem_store.open_memory(
        completion=lambda req: {
            "complete": True,
            "processed_ids": [s["source_id"] for s in req["new_sources"]],
            "changes": [
                {
                    "key": "hobby",
                    "subject": "friend",
                    "text": "I build mechanical keyboards",
                    "kind": "fact",
                    "status": "asserted",
                    "expected_revision": 0,
                    "evidence": [
                        {
                            "source_id": req["new_sources"][0]["source_id"],
                            "quote": "I build mechanical keyboards",
                        }
                    ],
                }
            ],
        }
    )
    try:
        mem.ingest("msg:1", "I build mechanical keyboards on weekends", subject="friend", origin="user", observed_at=time.time())
        mem.process_pending()
    finally:
        mem.close()

    st = client.get("/memory/status").json()
    assert st["engine"] == "citemem"
    assert st["friend_facts"] == 1

    lst = client.get("/memory/list?subject=friend").json()
    assert len(lst["records"]) == 1
    assert lst["records"][0]["key"] == "hobby"
    assert lst["records"][0]["evidence"][0]["quote"] == "I build mechanical keyboards"

    ver = client.post("/memory/verify", json={"subject": "friend", "key": "hobby"}).json()
    assert ver["record"]["status"] == "verified"

    ref = client.post("/memory/refute", json={"subject": "friend", "key": "hobby", "reason": "No longer"}).json()
    assert ref["record"]["status"] == "refuted"

    hist = client.get("/memory/history?subject=friend&key=hobby").json()
    assert len(hist["history"]) == 3


def test_todos_habits_reminders_and_scrapbook_mount(client):
    t = client.post("/todos", json={"content": "Publish MayaKeeps"}).json()
    assert t["id"] > 0
    assert len(client.get("/todos").json()["open"]) == 1
    client.post(f"/todos/{t['id']}/status", json={"status": "done"})
    assert len(client.get("/todos").json()["open"]) == 0

    h = client.post("/habits", json={"name": "Morning walk"}).json()
    assert h["id"] > 0
    client.post(f"/habits/{h['id']}/checkin", json={"value_note": "20 mins"})
    assert len(client.get("/habits").json()["habits"]) == 1

    rem = client.post("/reminders", json={"title": "Dentist", "occurs_at": "2027-01-15T10:00:00+00:00"}).json()
    assert rem["id"] > 0
    assert len(client.get("/reminders").json()["pending"]) == 1

    # Keepsake Scrapbook is mounted cleanly
    sb = client.get("/scrapbook/api/config")
    assert sb.status_code == 200


def test_chat_sse_stream_across_context_boundaries(client, monkeypatch):
    """StreamingResponse advances sync generators across worker contexts; usage binding must not raise."""
    monkeypatch.setattr(
        web.chatgpt,
        "settings",
        lambda: {
            "chat_provider": "chatgpt",
            "chat_model": "gpt-5.6-sol",
            "extraction_provider": "chatgpt",
            "extraction_model": "gpt-5.6-sol",
            "configured": True,
        },
    )

    def fake_run(messages, model, owner, provider="chatgpt"):
        yield ("token", "Hey! ")
        yield ("token", "Happy Friday!")

    monkeypatch.setattr(web.agent, "run", fake_run)

    resp = client.post("/chat", json={"message": "Hello!", "client": "test-client"})
    assert resp.status_code == 200
    assert "event: error" not in resp.text
    assert "Happy Friday!" in resp.text
    assert "event: done" in resp.text

