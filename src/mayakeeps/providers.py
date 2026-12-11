"""Unified LLM and embedding router for MayaKeeps.

OpenAI (ChatGPT subscription OAuth or OPENAI_API_KEY) is the zero-config default.
Gemini and local Ollama / OpenAI-compatible servers are optional and never
imported or health-checked unless explicitly selected.
"""
from __future__ import annotations

import json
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


def chat_once(messages: list[dict]) -> str:
    """Non-streaming completion for CiteMem extraction, profiles, summaries, and action items."""
    selected = chatgpt.settings()
    provider = selected["extraction_provider"]
    if provider == "unconfigured":
        raise ProviderNotConfigured("No extraction provider configured.")
    if provider == "chatgpt":
        return "".join(chatgpt.stream(messages, selected["extraction_model"], max_chars=64000))
    if provider == "openai":
        return "".join(openai_api.stream(messages, selected["extraction_model"], max_chars=64000))
    if provider == "gemini":
        return "".join(gemini.stream(messages, selected["extraction_model"], max_chars=64000))
    client = _ollama_client(config.EXTRACTION_OLLAMA_HOST)
    model = selected["extraction_model"] or config.EXTRACTION_MODEL
    with usage.request("ollama", model) as call:
        response = client.chat(
            model=model,
            messages=messages,
            stream=False,
            options={"num_ctx": config.NUM_CTX, "num_predict": config.EXTRACTION_NUM_PREDICT},
        )
        call.observe(
            {"input_tokens": response.get("prompt_eval_count"), "output_tokens": response.get("eval_count")}
        )
        return _strip_think_text(response["message"]["content"] or "")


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
    pref = config.EMBEDDING_PROVIDER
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
