"""Tests for OpenAI-first onboarding, zero-Ollama startup, search defaults, and tools."""
from __future__ import annotations

from mayakeeps import chatgpt, config, gemini, openai_api, providers, search, tools, weather


def test_unconfigured_fresh_install_does_not_require_ollama(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "state_root", lambda: tmp_path / "state")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.delenv("MAYAKEEPS_CHATGPT_DIR", raising=False)
    monkeypatch.delenv("MAYAKEEPS_OPENAI_DIR", raising=False)
    monkeypatch.delenv("MAYAKEEPS_GEMINI_DIR", raising=False)

    s = chatgpt.settings()
    assert s["configured"] is False
    assert s["chat_provider"] == "unconfigured"

    # check_health must succeed without Ollama running!
    providers.check_health()

    # Retrieval gracefully falls back to zero-config lexical mode
    emb = providers.active_embedding_info()
    assert emb["retrieval_mode"] == "lexical"


def test_openai_env_key_auto_configures_chat_and_hybrid_embeddings(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "state_root", lambda: tmp_path / "state")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-123")
    monkeypatch.setattr(config, "EMBEDDING_PROVIDER", "auto")

    s = chatgpt.settings()
    assert s["configured"] is True
    assert s["chat_provider"] == "openai"
    assert s["extraction_provider"] == "openai"

    emb = providers.active_embedding_info()
    assert emb["provider"] == "openai"
    assert emb["retrieval_mode"] == "hybrid"


def test_auto_select_if_unconfigured_sets_both_roles(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "state_root", lambda: tmp_path / "state")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    chatgpt.auto_select_if_unconfigured("chatgpt", "gpt-5.6-sol")
    s = chatgpt.settings()
    assert s["configured"] is True
    assert s["chat_provider"] == "chatgpt"
    assert s["extraction_provider"] == "chatgpt"
    assert s["chat_model"] == "gpt-5.6-sol"


def test_weather_prompts_when_no_home_location(monkeypatch):
    monkeypatch.setattr(config, "HOME_LOCATION", "")
    res = weather.weather_today()
    assert res["status"] == "needs_location"


def test_search_routes_to_ddgs_by_default_and_searxng_when_set(monkeypatch):
    called = []
    monkeypatch.setattr(search, "_search_ddgs", lambda q, **kw: called.append(("ddgs", q)) or [])
    monkeypatch.setattr(search, "_search_searxng", lambda q, **kw: called.append(("searxng", q)) or [])

    monkeypatch.setattr(config, "SEARXNG_URL", "")
    search.search_web("python sqlite")
    assert called[-1] == ("ddgs", "python sqlite")

    monkeypatch.setattr(config, "SEARXNG_URL", "http://127.0.0.1:8888")
    search.search_web("python sqlite")
    assert called[-1] == ("searxng", "python sqlite")


def test_tools_workspace_confinement_blocks_escape_and_secrets(tmp_path, monkeypatch):
    ws = tmp_path / "workspace"
    ws.mkdir()
    monkeypatch.setattr(config, "TOOL_DEFAULT_WORKSPACE", ws)
    monkeypatch.setattr(config, "TOOL_EXTRA_ROOTS", [])

    (ws / "notes.txt").write_text("hello", encoding="utf-8")
    assert tools.execute("read_file", {"path": "notes.txt"}) == "hello"

    try:
        tools.resolve_path("../outside.txt")
        assert False, "should have blocked path traversal"
    except tools.ToolError:
        pass

    try:
        tools.resolve_path(".env")
        assert False, "should have blocked .env"
    except tools.ToolError:
        pass


def test_local_models_follow_saved_selection(tmp_path, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(config, "state_root", lambda: tmp_path)
    monkeypatch.setattr(config, "CHAT_OPENAI_URL", "")
    chatgpt.save_settings(dict(chat_provider="local", chat_model="chat-test",
                               extraction_provider="local", extraction_model="extract-test"))
    ollama = Mock()
    ollama.chat.side_effect = [
        [{"done": True, "message": {"content": "hello"}}],
        {"message": {"content": "ok"}},
    ]
    monkeypatch.setattr(providers, "_ollama_client", lambda host: ollama)
    messages = [{"role": "user", "content": "test"}]
    assert "".join(providers.chat_stream(messages)) == "hello"
    assert providers.chat_once(messages) == "ok"
    assert [call.kwargs["model"] for call in ollama.chat.call_args_list] == ["chat-test", "extract-test"]
