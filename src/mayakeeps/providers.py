"""Unified LLM and embedding router for MayaKeeps.

OpenAI (ChatGPT subscription OAuth or OPENAI_API_KEY) is the zero-config default.
Gemini and local Ollama / OpenAI-compatible servers are optional and never
imported or health-checked unless explicitly selected.
"""
from __future__ import annotations

import json
import time
from typing import Callable, Iterator, Optional

import httpx

from . import chatgpt, config, gemini, openai_api, usage

_TIMEOUT = httpx.Timeout(connect=5.0, read=300.0, write=30.0, pool=30.0)


class ProviderNotConfigured(RuntimeError):
    """No AI provider has been connected yet."""


class LocalProviderUnavailable(RuntimeError):
    pass


def _strip_think_stream(tokens: Iterator[str]) -> Iterator[str]:
    OPEN, CLOSE = "<think>", "</think>"
    HOLDBACK = max(len(OPEN), len(CLOSE)) - 1
    buf = ""
    in_think = False
    pending_lstrip = True

    def _emit(text: str) -> Optional[str]:
        nonlocal pending_lstrip
        if pending_lstrip:
            text = text.lstrip()
            if not text:
                return None
            pending_lstrip = False
        return text

    for token in tokens:
        buf += token
        while True:
            if in_think:
                idx = buf.find(CLOSE)
                if idx == -1:
                    buf = buf[-HOLDBACK:] if len(buf) > HOLDBACK else buf
                    break
                buf = buf[idx + len(CLOSE):]
                in_think = False
                pending_lstrip = True
                continue
            idx = buf.find(OPEN)
            if idx == -1:
                safe = len(buf) - HOLDBACK
                if safe > 0:
                    out = _emit(buf[:safe])
                    if out:
                        yield out
                    buf = buf[safe:]
                break
            if idx > 0:
                out = _emit(buf[:idx])
                if out:
                    yield out
            buf = buf[idx + len(OPEN):]
            in_think = True
    if not in_think and buf:
        out = _emit(buf)
        if out:
            yield out


def _strip_think_text(text: str) -> str:
    if "<think>" not in text:
        return text
    return "".join(_strip_think_stream(iter([text])))


def _ollama_client(host: str):
    try:
        import ollama
    except ImportError as exc:
        raise LocalProviderUnavailable(
            "Local Ollama support requires the optional 'ollama' package: pip install -e '.[local-llm]'"
        ) from exc
    return ollama.Client(host=host, timeout=_TIMEOUT)


def _ollama_chat_stream(messages: list[dict], model: str) -> Iterator[str]:
    client = _ollama_client(config.CHAT_OLLAMA_HOST)
    from .multimodal import convert

    with usage.request("ollama", model) as call:
        response = client.chat(
            model=model,
            messages=convert(messages, "ollama"),
            stream=True,
            options={"num_ctx": config.NUM_CTX},
        )
        completed = False
        try:
            for chunk in response:
                completed = completed or bool(chunk.get("done"))
                call.observe(
                    {"input_tokens": chunk.get("prompt_eval_count"), "output_tokens": chunk.get("eval_count")}
                )
                if chunk.get("message", {}).get("content"):
                    yield chunk["message"]["content"]
            if not completed:
                call.status = "error"
        finally:
            if hasattr(response, "close"):
                response.close()


def _openai_compat_chat_stream(messages: list[dict], model: str) -> Iterator[str]:
    from .multimodal import convert

    with usage.request("openai-compatible", model) as call:
        body = {
            "model": model,
            "messages": convert(messages, "openai"),
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        completed = False
        with httpx.Client(base_url=config.CHAT_OPENAI_URL.rstrip("/"), timeout=_TIMEOUT) as client:
            with client.stream("POST", "/v1/chat/completions", json=body) as r:
                r.raise_for_status()
                for line in r.iter_lines():
                    if not line or not line.startswith("data: "):
                        continue
                    payload = line[len("data: "):].strip()
                    if payload == "[DONE]":
                        completed = True
                        break
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    counts = chunk.get("usage") or {}
                    call.observe(
                        {
                            "input_tokens": counts.get("prompt_tokens"),
                            "output_tokens": counts.get("completion_tokens"),
                            "total_tokens": counts.get("total_tokens"),
                        },
                        response_id=chunk.get("id"),
                    )
                    delta = (chunk.get("choices") or [{}])[0].get("delta", {}).get("content")
                    if delta:
                        yield delta
        if not completed:
            call.status = "error"


def chat_stream(messages: list[dict]) -> Iterator[str]:
    """Stream chat tokens from the active chat provider."""
    from .temporal import refresh_clock

    messages = refresh_clock(messages)
    selected = chatgpt.settings()
    provider = selected["chat_provider"]
    if provider == "unconfigured":
        raise ProviderNotConfigured(
            "Connect your ChatGPT subscription or add an OpenAI API key to start chatting."
        )
    if provider == "chatgpt":
        yield from chatgpt.stream(messages, selected["chat_model"])
        return
    if provider == "openai":
        yield from openai_api.stream(messages, selected["chat_model"])
        return
    if provider == "gemini":
        yield from gemini.stream(messages, selected["chat_model"])
        return
    model = selected["chat_model"] or config.CHAT_MODEL
    raw = (
        _openai_compat_chat_stream(messages, model)
        if config.CHAT_OPENAI_URL
        else _ollama_chat_stream(messages, model)
    )
    yield from _strip_think_stream(raw)


def _call_once_provider(provider: str, model: str, messages: list[dict]) -> str:
    if provider == "chatgpt":
        return "".join(chatgpt.stream(messages, model, max_chars=64000))
    if provider == "openai":
        return "".join(openai_api.stream(messages, model, max_chars=64000))
    if provider == "gemini":
        return "".join(gemini.stream(messages, model, max_chars=64000))
    client = _ollama_client(config.EXTRACTION_OLLAMA_HOST)
    m = model or config.EXTRACTION_MODEL
    with usage.request("ollama", m) as call:
        response = client.chat(
            model=m,
            messages=messages,
            stream=False,
            options={"num_ctx": config.NUM_CTX, "num_predict": config.EXTRACTION_NUM_PREDICT},
        )
        call.observe(
            {"input_tokens": response.get("prompt_eval_count"), "output_tokens": response.get("eval_count")}
        )
        return _strip_think_text(response["message"]["content"] or "")


def _is_rate_limit_error(exc: Exception) -> bool:
    low = str(exc).lower()
    return any(tok in low for tok in ("rate limit", "quota", "429", "too many requests", "credit limit"))


def _fallback_extraction_candidates(selected: dict) -> list[tuple[str, str]]:
    """Return alternative connected (provider, model) pairs if extraction hits a rate limit."""
    primary = selected["extraction_provider"]
    candidates: list[tuple[str, str]] = []
    # Prefer the user's active chat provider first if different (e.g. ChatGPT Plan when Gemini is rate-limited)
    chat_p = selected.get("chat_provider")
    if chat_p and chat_p not in ("unconfigured", primary):
        candidates.append((chat_p, selected.get("chat_model") or ""))
    st = chatgpt.status()
    if primary != "chatgpt" and chat_p != "chatgpt" and st.get("connected") and st.get("plan_enabled") and not st.get("reauth_required"):
        candidates.append(("chatgpt", chatgpt.MODEL))
    if primary != "openai" and chat_p != "openai" and st.get("openai", {}).get("connected"):
        candidates.append(("openai", config.OPENAI_DEFAULT_MODEL))
    if primary != "gemini" and chat_p != "gemini" and st.get("gemini", {}).get("connected"):
        candidates.append(("gemini", gemini.MODEL))
    return candidates


def chat_once(messages: list[dict]) -> str:
    """Non-streaming completion for CiteMem extraction, profiles, summaries, and action items.

    Includes brief retry + optional fallback to another connected provider on rate-limit/quota errors.
    """
    selected = chatgpt.settings()
    provider = selected["extraction_provider"]
    if provider == "unconfigured":
        raise ProviderNotConfigured("No extraction provider configured.")
    model = selected["extraction_model"]
    try:
        return _call_once_provider(provider, model, messages)
    except (chatgpt.ChatGPTError, openai_api.OpenAIError, gemini.GeminiError) as exc:
        if not _is_rate_limit_error(exc):
            raise
        # Brief backoff retry once on the primary provider
        time.sleep(1.0)
        try:
            return _call_once_provider(provider, model, messages)
        except (chatgpt.ChatGPTError, openai_api.OpenAIError, gemini.GeminiError) as retry_exc:
            if not _is_rate_limit_error(retry_exc):
                raise
            from . import companion
            if not companion.get_preferences()["allow_extraction_fallback"]:
                raise
            for fb_prov, fb_model in _fallback_extraction_candidates(selected):
                try:
                    return _call_once_provider(fb_prov, fb_model, messages)
                except Exception:
                    continue
            raise retry_exc


def _ollama_embed(text: str) -> list[float]:
    client = _ollama_client(config.EMBEDDING_OLLAMA_HOST)
    with usage.request("ollama", config.EMBEDDING_MODEL) as call:
        if call.context:
            path, sid, purpose = call.context
            call.context = (path, sid, "embeddings:" + purpose)
        response = client.embed(model=config.EMBEDDING_MODEL, input=text)
        call.observe({"input_tokens": response.get("prompt_eval_count"), "output_tokens": 0})
        return list(response["embeddings"][0])


def active_embedding_info() -> dict:
    """Describe the active CiteMem retrieval/embedding mode.

    - 'openai' if OPENAI_API_KEY is available (and mode is auto/openai) -> hybrid retrieval
    - 'ollama' if MAYAKEEPS_EMBEDDING_PROVIDER=ollama -> hybrid retrieval
    - 'lexical' otherwise (ChatGPT subscription only) -> zero-config CiteMem lexical retrieval
    """
    from . import companion
    pref = "lexical" if companion.get_preferences()["lexical_only"] else config.EMBEDDING_PROVIDER
    if pref == "lexical" or pref == "none":
        return {"provider": "lexical", "model": "built-in lexical", "retrieval_mode": "lexical"}
    if pref in ("auto", "openai") and openai_api.has_key():
        return {
            "provider": "openai",
            "model": config.OPENAI_EMBEDDING_MODEL,
            "embedder_name": f"openai:{config.OPENAI_EMBEDDING_MODEL}:{config.OPENAI_EMBEDDING_DIM}",
            "retrieval_mode": "hybrid",
        }
    if pref == "ollama":
        return {
            "provider": "ollama",
            "model": config.EMBEDDING_MODEL,
            "embedder_name": f"ollama:{config.EMBEDDING_MODEL}",
            "retrieval_mode": "hybrid",
        }
    return {"provider": "lexical", "model": "built-in lexical", "retrieval_mode": "lexical"}


def active_embedder() -> tuple[Optional[Callable[[str], list[float]]], str, str]:
    """Return (embedder_fn_or_None, embedder_name, retrieval_mode) for CiteMem."""
    info = active_embedding_info()
    if info["provider"] == "openai":
        return (
            lambda text: openai_api.embed(text),
            info["embedder_name"],
            "hybrid",
        )
    if info["provider"] == "ollama":
        return (_ollama_embed, info["embedder_name"], "hybrid")
    return (None, "lexical-only", "lexical")


def local_available_models() -> list[dict]:
    """List models from a local OpenAI-compatible server or Ollama instance."""
    if config.CHAT_OPENAI_URL:
        base = config.CHAT_OPENAI_URL.rstrip("/")
        urls = [f"{base}/v1/models"] if not base.endswith("/v1") else [f"{base}/models"]
        if not base.endswith("/v1"):
            urls.append(f"{base}/models")
        last_exc: Exception | None = None
        for url in urls:
            try:
                resp = httpx.get(url, timeout=10.0)
                resp.raise_for_status()
                payload = resp.json()
                items = payload.get("data") or payload.get("models") or []
                models = []
                for m in items:
                    if isinstance(m, dict):
                        mid = m.get("id") or m.get("name") or ""
                        if mid:
                            models.append({"id": mid, "name": m.get("name") or mid})
                    elif isinstance(m, str) and m:
                        models.append({"id": m, "name": m})
                return models
            except (httpx.HTTPError, ValueError) as exc:
                last_exc = exc
        raise LocalProviderUnavailable(
            f"Could not reach local OpenAI-compatible server at {config.CHAT_OPENAI_URL}."
        ) from last_exc

    host = config.CHAT_OLLAMA_HOST.rstrip("/")
    try:
        resp = httpx.get(f"{host}/api/tags", timeout=10.0)
        resp.raise_for_status()
        items = resp.json().get("models") or []
        models = []
        for m in items:
            if isinstance(m, dict) and m.get("name"):
                models.append({"id": m["name"], "name": m["name"]})
        return models
    except (httpx.HTTPError, ValueError) as exc:
        raise LocalProviderUnavailable(
            f"Could not reach Ollama at {host}. Start Ollama or set MAYAKEEPS_CHAT_OPENAI_URL."
        ) from exc


def verify_provider(provider: str, *, key_only: bool = False) -> dict:
    """Verify live connectivity to a provider and return its available models."""
    prov = (provider or "").strip().lower()
    if prov not in chatgpt.VALID_PROVIDERS:
        return {
            "ok": False,
            "provider": prov,
            "error": f"Unknown provider '{prov}'. Choose chatgpt, openai, gemini, or local.",
            "models": [],
            "model_count": 0,
        }
    endpoints = {
        "chatgpt": chatgpt.API,
        "openai": openai_api.API,
        "gemini": gemini.API,
        "local": config.CHAT_OPENAI_URL or config.CHAT_OLLAMA_HOST,
    }
    t0 = time.perf_counter()
    try:
        if prov == "chatgpt":
            models = chatgpt.available_models()
        elif prov == "openai":
            models = openai_api.available_models()
        elif prov == "gemini":
            models = gemini._fetch_models({"x-goog-api-key": gemini.api_key()}) if key_only else gemini.available_models()
        else:
            models = local_available_models()
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": True,
            "provider": prov,
            "endpoint": endpoints[prov],
            "latency_ms": latency_ms,
            "model_count": len(models),
            "models": models,
        }
    except (chatgpt.ChatGPTError, openai_api.OpenAIError, gemini.GeminiError, LocalProviderUnavailable) as exc:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        return {
            "ok": False,
            "provider": prov,
            "endpoint": endpoints[prov],
            "latency_ms": latency_ms,
            "model_count": 0,
            "models": [],
            "error": str(exc),
        }


def check_health() -> None:
    """Check local provider health ONLY when local Ollama is explicitly selected."""
    selected = chatgpt.settings()
    if selected["chat_provider"] == "local" and not config.CHAT_OPENAI_URL:
        try:
            _ollama_client(config.CHAT_OLLAMA_HOST).list()
        except Exception as exc:
            raise LocalProviderUnavailable(
                f"Could not reach Ollama at {config.CHAT_OLLAMA_HOST}."
            ) from exc
    if selected["extraction_provider"] == "local":
        try:
            _ollama_client(config.EXTRACTION_OLLAMA_HOST).list()
        except Exception as exc:
            raise LocalProviderUnavailable(
                f"Could not reach Ollama at {config.EXTRACTION_OLLAMA_HOST}."
            ) from exc
