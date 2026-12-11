"""FastAPI Web UI & API integration tests for MayaKeeps."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
from unittest.mock import AsyncMock, Mock

from fastapi.testclient import TestClient
import pytest

from mayakeeps import citemem_store, config, web
from mayakeeps.scrapbook.server import app as scrapbook, db as pages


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
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(web, "_active_session_id", None)
    monkeypatch.setattr(web.background_worker.citemem_store, "process_pending_once", lambda: {
        "processed_sources": 0, "profiles_refreshed": 0, "embeddings_indexed": 0,
    })
    monkeypatch.setattr(pages, "DB_PATH", tmp_path / "scrapbook.db")
    monkeypatch.setattr(pages, "STICKERS_DIR", tmp_path / "stickers")
    pages.init_db()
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
    assert client.get("/scrapbook/api/health").json()["ok"]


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

    def fake_run(messages, model, owner, provider="chatgpt", *, user_message_id):
        yield ("token", "Hey! ")
        yield ("token", "Happy Friday!")

    monkeypatch.setattr(web.agent, "run", fake_run)

    resp = client.post("/chat", json={"message": "Hello!", "client": "test-client"})
    assert resp.status_code == 200
    assert "event: error" not in resp.text
    assert "Happy Friday!" in resp.text
    assert "event: done" in resp.text


@pytest.fixture
def cloud(client, monkeypatch):
    monkeypatch.setattr(config, "TOOLS_ENABLED", True)
    monkeypatch.setattr(web.chatgpt, "settings", lambda: {
        "configured": True, "chat_provider": "openai", "chat_model": "mock",
    })
    return client


def test_concurrent_streams_persist_replies(cloud, monkeypatch):
    together = threading.Barrier(6, timeout=15)

    def reply(messages, *args, **kwargs):
        together.wait()
        yield "token", "reply " + messages[-1]["content"]

    monkeypatch.setattr(web.agent, "run", reply)
    with ThreadPoolExecutor(max_workers=6) as pool:
        responses = list(pool.map(lambda i: cloud.post("/chat", json={"message": str(i)}), range(6)))
    assert all("event: done" in r.text and "event: error" not in r.text for r in responses)
    turns = cloud.get("/session").json()["messages"]
    users = {m["id"]: m["content"] for m in turns if m["role"] == "user"}
    replies = [m for m in turns if m["role"] == "assistant"]
    assert len(users) == len(replies) == 6
    for reply in replies:
        assert reply["content"] == "reply " + users[reply["in_reply_to_message_id"]]
    assert citemem_store.memory_status()["total_sources"] == 12


def test_failed_response_preserves_entry(cloud, monkeypatch):
    def fail(*args, **kwargs):
        yield from ()
        raise RuntimeError("provider offline")

    monkeypatch.setattr(web.agent, "run", fail)
    assert "event: error" in cloud.post("/chat", json={"message": "My journal"}).text
    assert cloud.get("/session").json()["messages"][0]["content"] == "My journal"
    assert citemem_store.memory_status()["total_sources"] == 1


@pytest.mark.parametrize("end_session", [True, False])
def test_approval_bound_to_original_turn(cloud, monkeypatch, end_session):
    def respond(inputs, model, tools):
        if inputs[-1].get("type") == "function_call_output":
            yield "text", "Action denied"
        else:
            yield "call", {"call_id": "one", "name": "write_file",
                           "arguments": json.dumps({"path": "demo.txt", "content": "sample"})}

    monkeypatch.setattr(web.openai_api, "respond", respond)
    monkeypatch.setattr(web, "_enqueue_close", lambda sid: None)
    monkeypatch.setattr(web.approvals, "_pending", {})
    response = cloud.post("/chat", json={"message": "Make a note"})
    approval = json.loads(response.text.splitlines()[1].removeprefix("data: "))
    assert citemem_store.memory_status()["total_sources"] == 1
    if end_session:
        cloud.post("/end")
    result = cloud.post("/approvals/" + approval["id"], json={"approve": False})
    messages = cloud.get("/session").json()["messages"]
    if end_session:
        assert result.status_code == 404
        assert not messages
    else:
        assert "event: done" in result.text
        assert messages[1]["in_reply_to_message_id"] == messages[0]["id"]
        assert citemem_store.memory_status()["total_sources"] == 2


def test_voice_tools_disabled(client, monkeypatch):
    monkeypatch.setattr(config, "TOOLS_ENABLED", False)
    execute = Mock()
    monkeypatch.setattr(web.tools, "execute", execute)
    assert web._realtime_readonly_tools() == []
    assert client.post("/realtime/tool", json={"name": "read_file"}).status_code == 403
    execute.assert_not_called()


def test_bad_reminder_time_rejected(client):
    response = client.post("/reminders", json={"title": "Call", "occurs_at": "not-a-time"})
    assert response.status_code == 400
    assert client.get("/reminders").json()["pending"] == []


def test_scrapbook_auth_for_streams_and_images(client, monkeypatch):
    monkeypatch.setattr(config, "WEB_AUTH_TOKEN", "test-secret")
    stream = "/scrapbook/api/days/2026-01-01/illustrate/stream"
    assert client.get(stream).status_code == 401
    headers = {"Authorization": "Bearer test-secret"}
    assert client.get("/scrapbook/api/health", headers=headers).status_code == 200
    assert client.get("/scrapbook/api/days", headers=headers).status_code == 200
    assert client.get("/scrapbook/api/days").status_code == 401
    assert client.get(stream, headers={"origin": "https://other.invalid"}).status_code == 401
    assert "No journal text" in client.get(stream).text
    assert client.get("/scrapbook/data/stickers/missing.png").status_code == 404


@pytest.mark.parametrize("mode", ["stream", "month", "post"])
def test_incomplete_illustration_preserves_page(client, monkeypatch, mode):
    day = "2026-05-01"
    manual = pages.create_item(day, label="Manual")
    old = pages.create_item(day, label="Old", auto_placed=True)
    pages.upsert_day_record(day, custom_text="Went hiking", hero_item_id=old["id"])
    analysis = {"moments": [{"label": "Trees"}, {"label": "Sky", "is_hero": True}]}
    monkeypatch.setattr(scrapbook, "analyze_journal_day", AsyncMock(return_value=analysis))
    monkeypatch.setattr(scrapbook, "generate_sticker_png", AsyncMock(side_effect=[b"one", ValueError("offline")]))
    url = f"/scrapbook/api/days/{day}/illustrate"
    if mode == "stream":
        assert "event: error" in client.get(url + "/stream").text
    elif mode == "month":
        res = client.get("/scrapbook/api/months/2026-05/illustrate/stream?only_unillustrated=false")
        assert "offline" in res.text
    else:
        assert client.post(url, json={}).status_code == 502
    assert pages.list_items_for_day(day) == [manual, old]
    assert pages.get_day_record(day)["hero_item_id"] == old["id"]
    assert not pages.get_day_record(day)["illustrated_at"]

    monkeypatch.setattr(scrapbook, "generate_sticker_png", AsyncMock(return_value=b"png"))
    assert "event: done" in client.get(url + "/stream").text
    assert [i["label"] for i in pages.list_items_for_day(day)] == ["Manual", "Trees", "Sky"]
    assert pages.get_item(pages.get_day_record(day)["hero_item_id"])["label"] == "Sky"


def test_page_save_rolls_back_on_write_failure(client, monkeypatch):
    day = "2026-05-01"
    original = pages.create_item(day, label="Original", auto_placed=True)
    monkeypatch.setattr(pages, "upsert_day_record", Mock(side_effect=OSError("disk full")))
    with pytest.raises(OSError):
        pages.save_illustration(day, [{"label": "New"}], {}, replace_existing=True)
    assert pages.list_items_for_day(day) == [original]
