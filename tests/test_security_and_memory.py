"""Security hardening and memory-leak regression tests for MayaKeeps."""
from __future__ import annotations

import gc
import io
from pathlib import Path
import tracemalloc
import zipfile

from fastapi.testclient import TestClient
import pytest

from mayakeeps import config, db, gemini, web
from mayakeeps.scrapbook.server import db as pages


@pytest.fixture
def authed_client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "mayakeeps.db")
    monkeypatch.setattr(config, "MEMORY_DB_PATH", tmp_path / "mayakeeps_memory.db")
    monkeypatch.setattr(config, "WEB_AUTH_TOKEN", "super-secret-token")
    monkeypatch.setattr(config, "state_root", lambda: tmp_path / "state")
    monkeypatch.setattr(config, "EMBEDDING_PROVIDER", "lexical")
    monkeypatch.setattr(web, "_active_session_id", None)
    db._initialized_dbs.clear()
    monkeypatch.setattr(
        web.background_worker.citemem_store,
        "process_pending_once",
        lambda: {"processed_sources": 0, "profiles_refreshed": 0, "embeddings_indexed": 0},
    )
    monkeypatch.setattr(pages, "DB_PATH", tmp_path / "scrapbook.db")
    monkeypatch.setattr(pages, "STICKERS_DIR", tmp_path / "stickers")
    pages.init_db()
    with TestClient(web.app) as c:
        yield c


def test_all_new_endpoints_require_web_auth_token(authed_client):
    protected = [
        ("GET", "/preferences", None),
        ("PATCH", "/preferences", {"weekly_budget_usd": 5.0}),
        ("GET", "/search?q=test", None),
        ("GET", "/export/backup", None),
        ("GET", "/widget/ambient", None),
        ("GET", "/personas", None),
        ("POST", "/personas/select", {"id": "maya"}),
        ("GET", "/digest/weekly", None),
        ("GET", "/system/commands", None),
        ("POST", "/models/verify", {"provider": "openai"}),
        ("POST", "/models/preset", {"provider": "openai"}),
        ("GET", "/models/local/catalog", None),
        ("POST", "/models/gemini/key", {"api_key": "AIza-123"}),
        ("GET", "/models/gemini/catalog", None),
        ("POST", "/models/gemini/login", None),
        ("POST", "/scrapbook/api/providers/verify", {"provider": "openai"}),
        ("POST", "/scrapbook/api/providers/gemini/login", None),
        ("POST", "/memory/upload?name=test.txt", None),
    ]
    for method, url, body in protected:
        resp = authed_client.request(method, url, json=body)
        assert resp.status_code == 401, f"{method} {url} should require auth, got {resp.status_code}"

    # Authenticated request succeeds and includes baseline HTTP security headers
    headers = {"Authorization": "Bearer super-secret-token"}
    r = authed_client.get("/system/commands", headers=headers)
    assert r.status_code == 200
    assert r.headers.get("x-content-type-options") == "nosniff"
    assert r.headers.get("x-frame-options") == "SAMEORIGIN"
    assert r.headers.get("referrer-policy") == "no-referrer"
    assert authed_client.get("/personas", headers=headers).status_code == 200


def test_cross_origin_csrf_rejected_on_sensitive_loopback_routes(authed_client):
    headers = {
        "Authorization": "Bearer super-secret-token",
        "Origin": "https://evil.example",
    }
    assert authed_client.post("/models/gemini/login", headers=headers).status_code == 403
    assert authed_client.post("/models/gemini/key", json={"api_key": "AIza-123"}, headers=headers).status_code == 403
    assert authed_client.post("/scrapbook/api/providers/gemini/login", headers=headers).status_code == 403


def test_persona_path_traversal_and_backup_excludes_secrets(authed_client, tmp_path):
    headers = {"Authorization": "Bearer super-secret-token"}

    # Path traversal rejected
    bad = authed_client.post("/personas/select", json={"id": "../../etc/passwd"}, headers=headers)
    assert bad.status_code == 400

    # Plant secret credential files and verify backup ZIP never exports them
    secret_dir = tmp_path / "state" / "gemini"
    secret_dir.mkdir(parents=True, exist_ok=True)
    (secret_dir / "credentials.bin").write_text('{"api_key": "AIza-TOP-SECRET-KEY"}', encoding="utf-8")

    b = authed_client.get("/export/backup", headers=headers)
    assert b.status_code == 200
    with zipfile.ZipFile(io.BytesIO(b.content)) as zf:
        for name in zf.namelist():
            assert "credentials" not in name.lower()
            assert "oauth" not in name.lower()
            assert "TOP-SECRET-KEY" not in zf.read(name).decode("utf-8", errors="ignore")


def test_oauth_xss_escaping_and_electron_sandbox_hardening():
    repo_root = Path(__file__).resolve().parents[1]
    gem_src = (repo_root / "src" / "mayakeeps" / "gemini.py").read_text(encoding="utf-8")
    main_js = (repo_root / "desktop" / "main.js").read_text(encoding="utf-8")

    assert "html.escape(str(exc))" in gem_src
    assert "Content-Security-Policy" in gem_src
    assert "_oauth_cancel_event" in gem_src

    assert "sandbox: true" in main_js
    assert "contextIsolation: true" in main_js
    assert "nodeIntegration: false" in main_js
    assert "isLocalApp" in main_js
    assert "isLocalOrigin" in main_js
    assert "BASE_ORIGIN" in main_js
    assert "will-navigate" in main_js


def test_no_steady_state_memory_leak_across_repeated_requests(authed_client):
    headers = {"Authorization": "Bearer super-secret-token"}
    endpoints = [
        "/health",
        "/usage",
        "/search?q=maya",
        "/digest/weekly",
        "/system/commands",
        "/widget/ambient",
        "/export/backup",
    ]
    # Warm up caches & lazy imports
    for _ in range(5):
        for ep in endpoints:
            assert authed_client.get(ep, headers=headers).status_code == 200

    gc.collect()
    tracemalloc.start()
    snap_before = tracemalloc.take_snapshot()

    for _ in range(40):
        for ep in endpoints:
            resp = authed_client.get(ep, headers=headers)
            assert resp.status_code == 200

    gc.collect()
    snap_after = tracemalloc.take_snapshot()
    tracemalloc.stop()

    diff_stats = snap_after.compare_to(snap_before, "lineno")
    net_bytes = sum(s.size_diff for s in diff_stats)
    # 280 HTTP requests across all endpoints should stay well under 2 MB net heap growth
    assert net_bytes < 2 * 1024 * 1024, f"Potential memory leak detected: +{net_bytes} bytes"
