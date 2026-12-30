"""Tests for Google account (Gemini OAuth) options in Keepsake."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mayakeeps import gemini
from mayakeeps.scrapbook.server import ai_illustrator, app as sb_app


def test_keepsake_catalog_includes_gemini_account_options():
    text_ids = {(m["provider"], m["id"]): m for m in ai_illustrator.PROVIDER_CATALOG["text_models"]}
    img_ids = {(m["provider"], m["id"]): m for m in ai_illustrator.PROVIDER_CATALOG["image_models"]}

    assert ("gemini_sub", "gemini-sub-plan") in text_ids
    assert text_ids[("gemini_sub", "gemini-sub-plan")]["est_per_day_usd"] > 0.0

    assert ("gemini_sub", "gemini-sub-image") in img_ids
    assert img_ids[("gemini_sub", "gemini-sub-image")]["per_image_usd"] > 0.0


def test_keepsake_health_and_settings_support_gemini_account(tmp_path, monkeypatch):
    monkeypatch.setenv("MAYAKEEPS_GEMINI_DIR", str(tmp_path / "gemini"))
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setattr(sb_app.db, "DB_PATH", tmp_path / "scrapbook_test.db")

    monkeypatch.setattr(gemini, "has_oauth", lambda: True)

    client = TestClient(sb_app.app)
    health = client.get("/api/health").json()
    assert health["gemini_sub_configured"] is True
    assert "gemini_sub" in health["provider_auth"]

    patched = client.patch(
        "/api/settings",
        json={"text_model": "gemini-sub-plan", "image_model": "gemini-sub-image"},
    ).json()
    assert patched["settings"]["text_provider"] == "gemini_sub"
    assert patched["settings"]["image_provider"] == "gemini_sub"
    assert patched["pricing"]["analysis_est_usd"] > 0.0
    assert patched["pricing"]["image_1k_usd"] > 0.0


def test_oauth_helpers_do_not_silently_use_api_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("MAYAKEEPS_GEMINI_DIR", str(tmp_path / "gemini"))
    monkeypatch.setenv("GEMINI_API_KEY", "fake-gemini-key")

    assert gemini.has_oauth() is False
    with pytest.raises(gemini.GeminiError):
        gemini.oauth_headers()


def test_in_app_oauth_config_for_gemini(tmp_path, monkeypatch):
    from mayakeeps import config, web

    monkeypatch.setenv("MAYAKEEPS_GEMINI_DIR", str(tmp_path / "gemini"))
    monkeypatch.delenv("MAYAKEEPS_GOOGLE_OAUTH_CLIENT_ID", raising=False)
    monkeypatch.setattr(gemini, "_adc_path", lambda: None)
    monkeypatch.setattr(gemini, "_gcloud_bin", lambda: None)
    monkeypatch.setattr(config, "WEB_AUTH_TOKEN", "")

    client = TestClient(web.app)

    # Without OAuth config, login prompts for inline in-app setup instead of crashing
    r_gem = client.post("/models/gemini/login").json()
    assert r_gem["needs_oauth_config"] is True

    # Saving encrypted OAuth config via in-app endpoints enables oauth_configured
    s_gem = client.post(
        "/models/gemini/oauth-config",
        json={"client_id": "test-google-cid.apps.googleusercontent.com", "client_secret": "sec"},
    )
    assert s_gem.status_code == 200
    assert s_gem.json()["oauth_configured"] is True
