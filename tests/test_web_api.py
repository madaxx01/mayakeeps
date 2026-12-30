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

    w = client.get("/widget")
    assert w.status_code == 200
    assert "MayaKeeps Desktop Widget" in w.text
    assert "orb-wrap" in w.text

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


def test_gemini_key_catalog_and_verify_endpoints(client, monkeypatch):
    fake_gemini_models = [
        {"id": "gemini-2.5-pro", "name": "Gemini 2.5 Pro"},
        {"id": "gemini-2.5-flash", "name": "Gemini 2.5 Flash"},
    ]
    monkeypatch.setattr(web.gemini, "_fetch_models", lambda headers: fake_gemini_models)

    # Save Gemini key auto-configures when unconfigured
    r = client.post("/models/gemini/key", json={"api_key": "AIza-test-key"})
    assert r.status_code == 200
    body = r.json()
    assert body["gemini"]["connected"] is True
    assert body["settings"]["chat_provider"] == "gemini"
    assert body["settings"]["chat_model"] == "gemini-2.5-pro"

    # Catalog & live verify return available models
    cat = client.get("/models/gemini/catalog").json()
    assert [m["id"] for m in cat["models"]] == ["gemini-2.5-pro", "gemini-2.5-flash"]

    ver = client.post("/models/verify", json={"provider": "gemini"}).json()
    assert ver["ok"] is True
    assert ver["provider"] == "gemini"
    assert ver["model_count"] == 2
    assert ver["models"][0]["id"] == "gemini-2.5-pro"
    assert isinstance(ver["latency_ms"], int)

    # Unconfigured provider returns structured ok=False error
    ver_fail = client.post("/models/verify", json={"provider": "openai"}).json()
    assert ver_fail["ok"] is False
    assert ver_fail["model_count"] == 0
    assert ver_fail["error"]

    # Local catalog & verify work cleanly
    monkeypatch.setattr(
        web.providers,
        "local_available_models",
        lambda: [{"id": "qwen3:32b", "name": "qwen3:32b"}],
    )
    local_cat = client.get("/models/local/catalog").json()
    assert local_cat["models"] == [{"id": "qwen3:32b", "name": "qwen3:32b"}]
    local_ver = client.post("/models/verify", json={"provider": "local"}).json()
    assert local_ver["ok"] is True
    assert local_ver["models"][0]["id"] == "qwen3:32b"


def test_usage_estimated_costs_and_oauth_login_endpoints(client, monkeypatch):
    # Verify estimated cost math across API, subscription, and local models
    from mayakeeps import usage as usage_mod

    api_rows = [
        {
            "provider": "openai",
            "model": "gpt-4.1-mini",
            "status": "success",
            "input_tokens": 1_000_000,
            "output_tokens": 500_000,
            "total_tokens": 1_500_000,
            "cached_input_tokens": 0,
            "reasoning_tokens": 0,
        }
    ]
    t = usage_mod.totals(api_rows)
    # gpt-4.1-mini: $0.40/1M in + $1.60/1M out => $0.40 + $0.80 = $1.20
    assert t["estimated_cost_usd"] == pytest.approx(1.2, rel=1e-5)
    assert t["billing_mode"] == "api"

    sub_rows = [
        {
            "provider": "chatgpt",
            "model": "gpt-5.6-sol",
            "status": "success",
            "input_tokens": 500_000,
            "output_tokens": 100_000,
            "total_tokens": 600_000,
            "cached_input_tokens": 0,
            "reasoning_tokens": 0,
        }
    ]
    sub_t = usage_mod.totals(sub_rows)
    assert sub_t["estimated_cost_usd"] == 0.0
    assert sub_t["billing_mode"] == "subscription"

    # /usage endpoint includes estimated_cost_usd fields
    u = client.get("/usage").json()
    assert "estimated_cost_usd" in u["session"]["totals"]
    assert "estimated_cost_usd" in u["week"]["totals"]

    # OAuth endpoint prompts for inline in-app setup when client ID is not configured
    monkeypatch.delenv("MAYAKEEPS_GOOGLE_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.setattr(web.gemini, "_adc_path", lambda: None)
    monkeypatch.setattr(web.gemini, "_gcloud_bin", lambda: None)

    g_res = client.post("/models/gemini/login")
    assert g_res.status_code == 200
    assert g_res.json().get("needs_oauth_config") is True


def test_scrapbook_providers_verify_and_context_filtered_models(client, monkeypatch):
    # Keepsake health exposes gemini_configured / gemini_sub_configured and context-separated text/image catalogs
    h = client.get("/scrapbook/api/health").json()
    assert h["ok"] is True
    assert "gemini_configured" in h
    assert "gemini_sub_configured" in h
    text_ids = {m["id"] for m in h["providers"]["text_models"]}
    image_ids = {m["id"] for m in h["providers"]["image_models"]}
    assert "gemini-4-hydrogen" in text_ids
    assert "gemini-nano-banana-2.1" in image_ids
    # Text-only models never leak into sticker image models, and vice versa
    assert "gemini-4-hydrogen" not in image_ids
    assert "gemini-nano-banana-2.1" not in text_ids

    # Live verify on Keepsake returns context-appropriate text & image models with estimated costs
    monkeypatch.setattr(
        web.providers,
        "verify_provider",
        lambda prov, **kwargs: {
            "ok": True,
            "provider": prov,
            "latency_ms": 42,
            "model_count": 2,
            "models": [
                {"id": "gemini-2.5-pro", "name": "Gemini 2.5 Pro"},
                {"id": "gemini-2.5-flash", "name": "Gemini 2.5 Flash"},
            ],
        },
    )
    ver = client.post("/scrapbook/api/providers/verify", json={"provider": "gemini"}).json()
    assert ver["ok"] is True
    assert ver["latency_ms"] == 42
    assert {m["id"] for m in ver["text_models"]} == {"gemini-2.5-pro", "gemini-2.5-flash"}
    assert all("est_per_day_usd" in m for m in ver["text_models"])
    assert "gemini-nano-banana-2.1" in {m["id"] for m in ver["image_models"]}
    assert ver["image_models"][0]["per_image_usd"] > 0

    # Keepsake health exposes provider_auth details and supports account login routes
    assert "provider_auth" in h
    assert set(h["provider_auth"].keys()) >= {"openai", "gemini", "gemini_sub", "chatgpt"}

    monkeypatch.delenv("MAYAKEEPS_GOOGLE_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.setattr(web.gemini, "_adc_path", lambda: None)
    monkeypatch.setattr(web.gemini, "_gcloud_bin", lambda: None)
    assert client.post("/scrapbook/api/providers/gemini/login").json().get("needs_oauth_config") is True


def test_preferences_presets_search_backup_and_ambient(client, monkeypatch):
    import io
    import zipfile

    # 1. Preferences (weekly budget + check-ins)
    p = client.patch("/preferences", json={"weekly_budget_usd": 5.0, "checkin_enabled": True}).json()
    assert p["weekly_budget_usd"] == 5.0
    assert p["checkin_enabled"] is True

    # 2. Best Value preset
    monkeypatch.setattr(
        web.gemini,
        "available_models",
        lambda: [
            {"id": "gemini-2.5-pro", "name": "Gemini 2.5 Pro"},
            {"id": "gemini-2.5-flash-lite", "name": "Gemini 2.5 Flash-Lite"},
        ],
    )
    pr = client.post("/models/preset", json={"provider": "gemini"}).json()
    assert pr["chat_model"] == "gemini-2.5-pro"
    assert pr["extraction_model"] == "gemini-2.5-flash-lite"

    # 3. Unified search across journal & scrapbook
    pages.upsert_day_record("2026-12-29", title="Portland Coffee Walk", mood="Cozy")
    s = client.get("/search?q=Portland").json()
    assert len(s["scrapbook"]) == 1
    assert s["scrapbook"][0]["title"] == "Portland Coffee Walk"

    # 4. Portable ZIP backup export
    b = client.get("/export/backup")
    assert b.status_code == 200
    assert b.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(b.content)) as zf:
        names = set(zf.namelist())
        assert "README.txt" in names
        assert "memory/citemem_memories.json" in names
        assert "tasks/todos_habits_reminders.json" in names
        assert "scrapbook/days_and_stickers.json" in names

    # 5. Widget ambient state (budget, task counts, preferences)
    amb = client.get("/widget/ambient").json()
    assert amb["budget"]["weekly_budget_usd"] == 5.0
    assert amb["preferences"]["checkin_enabled"] is True


def test_personas_habit_streaks_and_weekly_digest(client):
    # 1. Live persona switcher updates memory.load_persona() immediately
    p_list = client.get("/personas").json()
    ids = {p["id"] for p in p_list["personas"]}
    assert "maya" in ids
    assert "coach" in ids
    switched = client.post("/personas/select", json={"id": "coach"}).json()
    assert switched["active"] == "coach"
    assert "coach" in web.memory.load_persona().lower()

    # 2. Habit streaks are computed on check-in
    h = client.post("/habits", json={"name": "Read 20 pages"}).json()
    client.post(f"/habits/{h['id']}/checkin", json={})
    habits = client.get("/habits").json()["habits"]
    assert habits[0]["streak"] >= 1

    # 3. Weekly reflection digest returns structured stats + Markdown summary
    d = client.get("/digest/weekly").json()
    assert "period" in d
    assert d["tasks"]["habits"][0]["streak"] >= 1
    assert "Weekly Digest" in d["summary_markdown"]


def test_memory_file_upload_and_rate_limit_fallback(client, monkeypatch):
    # 1. Direct file upload to Memory ingests chunks into CiteMem
    content = b"I moved to Seattle in 2025.\n\nMy dog's name is Biscuit and we hike every Saturday."
    r = client.post("/memory/upload?name=notes.md&subject=friend&sync=false", content=content)
    assert r.status_code == 200
    body = r.json()
    assert body["upload"]["filename"] == "notes.md"
    assert body["upload"]["chunks_ingested"] == 1
    assert body["status"]["pending_sources"] >= 1

    # 2. Rate-limit fallback in providers.chat_once switches to another connected provider
    monkeypatch.setattr(web.providers.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        web.chatgpt,
        "settings",
        lambda: {
            "chat_provider": "chatgpt",
            "chat_model": "gpt-5.6-sol",
            "extraction_provider": "gemini",
            "extraction_model": "gemini-2.5-flash",
            "configured": True,
        },
    )
    monkeypatch.setattr(
        web.gemini,
        "stream",
        lambda *a, **kw: (_ for _ in ()).throw(web.gemini.GeminiError("Gemini rate limit or quota reached.")),
    )
    monkeypatch.setattr(web.chatgpt, "stream", lambda *a, **kw: iter(['{"complete": true}']))
    with pytest.raises(web.gemini.GeminiError):
        web.providers.chat_once([{"role": "user", "content": "extract"}])
    client.patch("/preferences", json={"allow_extraction_fallback": True})
    out = web.providers.chat_once([{"role": "user", "content": "extract"}])
    assert out == '{"complete": true}'


def test_private_chat_has_no_journal_memory_or_tools(client, monkeypatch):
    sent = []
    monkeypatch.setattr(web.providers, "chat_stream", lambda messages: sent.extend(messages) or iter(["Private reply"]))
    before = client.get("/session").json()
    response = client.post("/chat/private", json={
        "message": "new secret",
        "history": [{"role": "system", "content": "ignored"}, {"role": "user", "content": "past secret"}],
    })
    assert "Private reply" in response.text and '"private": true' in response.text
    assert [m["role"] for m in sent] == ["system", "user", "user"]
    assert sent[-2]["content"] == "past secret"
    assert client.get("/session").json() == before
    assert citemem_store.memory_status()["total_sources"] == 0


def test_profile_revisions_and_stale_undo(client):
    text = "I grow orchids."
    first = client.put("/memory/profile", json={"text": text, "revision": 0}).json()["record"]
    assert first["evidence"][0]["quote"] == text
    assert client.put("/memory/profile", json={"text": "I grow roses.", "revision": 1}).status_code == 200
    undo = {"subject": "friend", "key": first["key"], "revision": 1}
    assert client.post("/memory/refute", json=undo).status_code == 400
    assert client.post("/memory/refute", json={**undo, "revision": 2}).status_code == 200
    assert client.get("/memory/list").json()["records"] == []
    assert len(client.get("/memory/history", params={"subject": "friend", "key": first["key"]}).json()["history"]) == 3


def test_explicit_account_validation_and_switch(client, monkeypatch):
    module = web.gemini
    fetched = []
    monkeypatch.setattr(module, "_fetch_models", lambda cred: fetched.append(cred) or [{"id": "demo"}])
    module.save_key("test-api")
    acc = {"access_token": "demo-account", "email": "test@example.invalid", "expires_at": time.time() + 3600}
    module._connect_account(acc)
    module.available_models()
    assert fetched[-1] == fetched[-2] == {"Authorization": "Bearer demo-account"}
    assert module.status()["email"] == "test@example.invalid"
    path = "/models/gemini/credential/"
    result = client.post(path + "api_key").json()
    assert result["auth_mode"] == "api_key" and result["email"] == ""
    assert result["oauth_connected"] and result["key_available"]
    module.available_models()
    assert fetched[-1] == {"x-goog-api-key": "test-api"}
    assert client.post(path + "oauth").json()["auth_mode"] == "oauth"
    assert not client.post(path + "oauth?remove=true").json()["connected"]
    assert module.status()["key_available"]


def test_expired_cli_cannot_fall_back_to_api_key(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(web.gemini, "_read_oauth", lambda: {
        "source": "gemini_cli", "access_token": "old", "expires_at": time.time() - 1,
    })
    web.provider_auth.select(web.gemini.state_dir(), "oauth")
    st = web.gemini.status()
    assert st["oauth_expired"] and not st["connected"]
    assert not web.gemini.has_oauth()
    with pytest.raises(web.gemini.GeminiError):
        web.gemini._auth_headers()


def test_settings_bundle_and_onboarding(client):
    shell = client.get("/").text
    assert "Choose an AI provider" in shell
    assert "settings-tabs" in shell
    bundle = client.get("/scrapbook/assets/settings.js")
    assert bundle.status_code == 200 and "mountSettings" in bundle.text


def test_profile_in_digest_search_backup_and_mcp(client):
    from io import BytesIO
    from zipfile import ZipFile

    text = "I enjoy growing orchids"
    assert client.put("/memory/profile", json={"text": text, "revision": 0}).status_code == 200
    assert client.get("/digest/weekly").json()["memories"]["recent_facts"][0]["quote"] == text
    assert client.get("/search?q=orchids").json()["memories"][0]["quote"] == text
    with ZipFile(BytesIO(client.get("/export/backup").content)) as archive:
        backup = json.loads(archive.read("memory/citemem_memories.json"))
        assert backup["friend"][0]["text"] == text
    client.patch("/api/mcp/server", json={"enabled": True})
    token = client.post("/api/mcp/grants/antigravity", json={"scopes": ["memory"]}).json()["token"]
    result = client.post("/mcp", headers={"Authorization": f"Bearer {token}"}, json={
        "id": 1, "method": "resources/read", "params": {"uri": "mayakeeps://profile/friend"},
    })
    assert result.json()["result"]["contents"][0]["text"] == text


def test_failed_reconnect_preserves_previous_credentials(client, monkeypatch):
    module = web.gemini
    monkeypatch.setattr(module, "_fetch_models", lambda _: [{"id": "test-model"}])
    module.save_key("working-key")
    module._connect_account({"access_token": "working", "expires_at": time.time() + 3600})

    def deny(value):
        assert "invalid" in str(value)
        raise RuntimeError("denied")

    monkeypatch.setattr(module, "_fetch_models", deny)
    with pytest.raises(RuntimeError, match="denied"):
        module._connect_account({"access_token": "invalid"})
    assert module._read_oauth()["access_token"] == "working"
    assert module.api_key() == "working-key"
    assert module.status()["auth_mode"] == "oauth"
