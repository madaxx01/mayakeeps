"""OpenAI API provider: Responses API (chat/extraction/tools), Embeddings, and Realtime Voice ("Dots").

API keys never enter the web UI or logs. Reads OPENAI_API_KEY from the environment
or an encrypted local credential saved via MayaKeeps' onboarding / Models panel.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

from . import config, secret_store, usage

API = "https://api.openai.com/v1"
CALLS_URL = API + "/realtime/calls"
MANAGE_URL = "https://platform.openai.com/api-keys"

DEFAULT_CHAT_MODEL = config.OPENAI_DEFAULT_MODEL
CURATED_CHAT_MODELS = (
    {"id": "gpt-4.1-mini", "name": "GPT-4.1 Mini (fast, default)"},
    {"id": "gpt-4.1", "name": "GPT-4.1"},
    {"id": "gpt-5-mini", "name": "GPT-5 Mini"},
    {"id": "gpt-5", "name": "GPT-5"},
    {"id": "gpt-4o-mini", "name": "GPT-4o Mini"},
    {"id": "gpt-4o", "name": "GPT-4o"},
)

DEFAULT_REALTIME_MODEL = "gpt-realtime"
AVAILABLE_REALTIME_MODELS = (
    {"id": "gpt-realtime", "name": "GPT Realtime (best quality)"},
    {"id": "gpt-realtime-mini", "name": "GPT Realtime Mini (faster, lower cost)"},
)

DEFAULT_VOICE = "marin"
AVAILABLE_VOICES = (
    {"id": "marin", "name": "Marin (warm, natural)"},
    {"id": "cedar", "name": "Cedar (clear, grounded)"},
    {"id": "coral", "name": "Coral (bright, friendly)"},
    {"id": "sage", "name": "Sage (calm, thoughtful)"},
    {"id": "shimmer", "name": "Shimmer (soft, expressive)"},
    {"id": "alloy", "name": "Alloy (neutral)"},
    {"id": "ash", "name": "Ash (conversational)"},
    {"id": "ballad", "name": "Ballad (expressive)"},
    {"id": "echo", "name": "Echo (warm)"},
    {"id": "verse", "name": "Verse (articulate)"},
)

VALID_EAGERNESS = ("low", "auto", "medium", "high")
VALID_NOISE_REDUCTION = ("far_field", "near_field", "off")

_DEFAULT_REALTIME = {
    "model": DEFAULT_REALTIME_MODEL,
    "voice": DEFAULT_VOICE,
    "vad_eagerness": "low",
    "noise_reduction": "far_field",
}


class OpenAIError(RuntimeError):
    """Safe user-facing error; never includes HTTP bodies or credentials."""


def state_dir() -> Path:
    override = os.environ.get("MAYAKEEPS_OPENAI_DIR")
    if override:
        return Path(override)
    return config.state_root() / "openai"


def _env_key() -> tuple[str, str]:
    val = (os.environ.get("OPENAI_API_KEY") or "").strip()
    return (val, "OPENAI_API_KEY") if val else ("", "")


def api_key() -> str:
    env_val, _ = _env_key()
    if env_val:
        return env_val
    root = state_dir()
    with secret_store.locked(root):
        try:
            saved = secret_store.read_json(root, "credentials.bin", protected=True)
        except secret_store.SecretStoreError as exc:
            raise OpenAIError("Saved OpenAI key could not be read. Re-enter your API key.") from exc
    key = (saved.get("api_key") or "").strip()
    if not key:
        raise OpenAIError("Set OPENAI_API_KEY or save an OpenAI API key in MayaKeeps' Models panel.")
    return key


def has_key() -> bool:
    try:
        return bool(api_key())
    except OpenAIError:
        return False


def _verify_key(key: str) -> set[str]:
    try:
        response = httpx.get(
            API + "/models",
            headers={"Authorization": "Bearer " + key},
            timeout=20,
        )
        if response.status_code in (401, 403):
            raise OpenAIError("OpenAI rejected that API key. Check the key and try again.")
        if response.status_code == 429:
            raise OpenAIError("OpenAI rate limit or billing quota reached. Check your OpenAI billing settings.")
        response.raise_for_status()
        data = response.json().get("data") or []
        return {m.get("id", "") for m in data if isinstance(m, dict) and m.get("id")}
    except OpenAIError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise OpenAIError("Could not reach OpenAI to verify the API key. Please try again.") from exc


def save_key(key: str) -> None:
    cleaned = (key or "").strip()
    if not cleaned:
        raise OpenAIError("Enter an OpenAI API key.")
    model_ids = _verify_key(cleaned)
    root = state_dir()
    with secret_store.locked(root):
        secret_store.write_json(root, "credentials.bin", {"api_key": cleaned}, protected=True)
    # Auto-configure OpenAI as default if no chat provider is configured yet.
    from . import chatgpt
    picked = next((m["id"] for m in CURATED_CHAT_MODELS if m["id"] in model_ids), DEFAULT_CHAT_MODEL)
    chatgpt.auto_select_if_unconfigured("openai", picked)


def clear_key() -> None:
    root = state_dir()
    with secret_store.locked(root):
        (root / "credentials.bin").unlink(missing_ok=True)


def available_models() -> list[dict]:
    key = api_key()
    ids = _verify_key(key)
    models = [m for m in CURATED_CHAT_MODELS if m["id"] in ids]
    if not models:
        # Fallback to any gpt-* chat models returned by the account
        for mid in sorted(ids):
            if mid.startswith(("gpt-5", "gpt-4.1", "gpt-4o", "o3", "o4")) and not any(
                skip in mid for skip in ("realtime", "audio", "transcribe", "tts", "image", "search")
            ):
                models.append({"id": mid, "name": mid})
    return models or list(CURATED_CHAT_MODELS)


def realtime_settings() -> dict:
    root = state_dir()
    saved = {}
    try:
        if (root / "realtime.json").exists():
            with secret_store.locked(root):
                saved = secret_store.read_json(root, "realtime.json")
    except (secret_store.SecretStoreError, OSError):
        saved = {}
    out = dict(_DEFAULT_REALTIME)
    if saved.get("model") in {m["id"] for m in AVAILABLE_REALTIME_MODELS}:
        out["model"] = saved["model"]
    if saved.get("voice") in {v["id"] for v in AVAILABLE_VOICES}:
        out["voice"] = saved["voice"]
    if saved.get("vad_eagerness") in VALID_EAGERNESS:
        out["vad_eagerness"] = saved["vad_eagerness"]
    if saved.get("noise_reduction") in VALID_NOISE_REDUCTION:
        out["noise_reduction"] = saved["noise_reduction"]
    return out


def save_realtime_settings(value: dict) -> dict:
    current = realtime_settings()
    model = value.get("model", current["model"])
    voice = value.get("voice", current["voice"])
    eagerness = value.get("vad_eagerness", current["vad_eagerness"])
    noise = value.get("noise_reduction", current["noise_reduction"])
    if model not in {m["id"] for m in AVAILABLE_REALTIME_MODELS}:
        raise OpenAIError("Unsupported OpenAI Realtime model.")
    if voice not in {v["id"] for v in AVAILABLE_VOICES}:
        raise OpenAIError("Unsupported OpenAI Realtime voice.")
    if eagerness not in VALID_EAGERNESS:
        raise OpenAIError("Unsupported turn-detection setting.")
    if noise not in VALID_NOISE_REDUCTION:
        raise OpenAIError("Unsupported noise-reduction setting.")
    updated = {
        "model": model,
        "voice": voice,
        "vad_eagerness": eagerness,
        "noise_reduction": noise,
    }
    root = state_dir()
    with secret_store.locked(root):
        secret_store.write_json(root, "realtime.json", updated)
    return updated


def status() -> dict:
    env_val, env_name = _env_key()
    if env_val:
        connected, source = True, "env"
    else:
        has_saved = False
        root = state_dir()
        try:
            if (root / "credentials.bin").exists():
                with secret_store.locked(root):
                    has_saved = bool(
                        (secret_store.read_json(root, "credentials.bin", protected=True).get("api_key") or "").strip()
                    )
        except (secret_store.SecretStoreError, OSError):
            has_saved = False
        connected = has_saved
        source = "saved" if has_saved else ""
        env_name = ""
    cfg = realtime_settings()
    return {
        "connected": connected,
        "source": source,
        "env_var": env_name,
        "active": connected,
        "default_chat_model": DEFAULT_CHAT_MODEL,
        "embedding_model": config.OPENAI_EMBEDDING_MODEL,
        "settings": cfg,
        "models": list(AVAILABLE_REALTIME_MODELS),
        "voices": list(AVAILABLE_VOICES),
        "manage_url": MANAGE_URL,
    }


def _as_inputs(messages: list[dict]) -> list[dict]:
    from .multimodal import convert

    converted = convert(messages, "responses")
    return [
        {**m, "role": "developer" if m.get("role") == "system" else m["role"]}
        if "role" in m
        else m
        for m in converted
    ]


def _events(body: dict):
    with usage.request("openai", body["model"]) as call:
        yield from _provider_events(body, call)


def _provider_events(body: dict, call):
    key = api_key()
    completed = False
    try:
        with httpx.stream(
            "POST",
            API + "/responses",
            headers={"Authorization": "Bearer " + key},
            json=body,
            timeout=httpx.Timeout(180, connect=10),
        ) as response:
            if response.status_code == 429:
                raise OpenAIError("OpenAI rate limit or credit limit reached. Check your OpenAI billing settings.")
            if response.status_code in (401, 403):
                raise OpenAIError("OpenAI API access was denied. Check your API key in Models.")
            if response.status_code == 400:
                raise OpenAIError("OpenAI rejected the request. Check model access and conversation length.")
            if response.status_code == 404:
                raise OpenAIError(f"OpenAI model '{body.get('model')}' was not found for this API key.")
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                event = json.loads(payload)
                kind = event.get("type")
                snapshot = event.get("response") or {}
                call.observe(snapshot.get("usage") or {}, response_id=snapshot.get("id"))
                if kind in ("response.failed", "response.incomplete", "error"):
                    raise OpenAIError("OpenAI did not complete the response. Check billing/quota and try again.")
                if kind == "response.completed":
                    completed = True
                yield event
        if not completed:
            raise OpenAIError("OpenAI disconnected before completing the response. Please try again.")
    except OpenAIError:
        call.status = "error"
        raise
    except (httpx.HTTPError, ValueError) as exc:
        call.status = "error"
        raise OpenAIError("The connection to OpenAI failed. Please try again.") from exc


def stream(messages: list[dict], model: str, max_chars: int | None = None):
    body = {"model": model, "input": _as_inputs(messages), "store": False, "stream": True}
    count = 0
    for event in _events(body):
        if event.get("type") in ("response.output_text.delta", "response.refusal.delta"):
            delta = event.get("delta", "")
            count += len(delta)
            if max_chars is not None and count > max_chars:
                raise OpenAIError("OpenAI extraction exceeded its response limit.")
            yield delta
    if not count:
        raise OpenAIError("OpenAI completed without a text response. Please try again.")


def respond(inputs: list[dict], model: str, tools: list[dict]):
    body = {
        "model": model,
        "input": _as_inputs(inputs),
        "store": False,
        "stream": True,
        "tools": tools,
        "parallel_tool_calls": False,
        "include": ["reasoning.encrypted_content"],
    }
    items = {}
    output = None
    for event in _events(body):
        kind = event.get("type")
        if kind in ("response.output_text.delta", "response.refusal.delta"):
            yield ("text", event.get("delta", ""))
        elif kind == "response.output_item.done":
            item = event["item"]
            items[event.get("output_index", len(items))] = item
            if item.get("type") == "function_call":
                yield (
                    "call",
                    {
                        "call_id": item["call_id"],
                        "name": item["name"],
                        "arguments": item.get("arguments", ""),
                    },
                )
        elif kind == "response.completed":
            output = event.get("response", {}).get("output")
    yield ("output", output if output else [items[i] for i in sorted(items)])


def embed(text: str, model: str | None = None, dimensions: int | None = None) -> list[float]:
    """Generate an embedding vector via OpenAI /v1/embeddings."""
    key = api_key()
    use_model = model or config.OPENAI_EMBEDDING_MODEL
    use_dim = dimensions or config.OPENAI_EMBEDDING_DIM
    body: dict = {"model": use_model, "input": text}
    if use_model.startswith("text-embedding-3"):
        body["dimensions"] = use_dim
    with usage.request("openai", use_model) as call:
        if call.context:
            path, sid, purpose = call.context
            call.context = (path, sid, "embeddings:" + purpose)
        try:
            resp = httpx.post(
                API + "/embeddings",
                headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
                json=body,
                timeout=30,
            )
            resp.raise_for_status()
            data = resp.json()
            u = data.get("usage") or {}
            call.observe({"input_tokens": u.get("prompt_tokens"), "output_tokens": 0})
            return list(data["data"][0]["embedding"])
        except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
            call.status = "error"
            raise OpenAIError("OpenAI embedding request failed.") from exc


def create_realtime_session(instructions: str, tools_list: list[dict] | None = None) -> dict:
    """Mint a short-lived OpenAI Realtime client secret for browser WebRTC."""
    key = api_key()
    cfg = realtime_settings()
    audio_input: dict = {
        "transcription": {"model": "gpt-4o-mini-transcribe"},
        "turn_detection": {
            "type": "semantic_vad",
            "eagerness": cfg["vad_eagerness"],
            "create_response": True,
            "interrupt_response": True,
        },
    }
    if cfg["noise_reduction"] != "off":
        audio_input["noise_reduction"] = {"type": cfg["noise_reduction"]}
    session_obj: dict = {
        "type": "realtime",
        "model": cfg["model"],
        "instructions": instructions,
        "audio": {"input": audio_input, "output": {"voice": cfg["voice"]}},
    }
    if tools_list:
        session_obj["tools"] = tools_list
        session_obj["tool_choice"] = "auto"
    body = {"expires_after": {"anchor": "created_at", "seconds": 600}, "session": session_obj}
    try:
        response = httpx.post(
            API + "/realtime/client_secrets",
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            json=body,
            timeout=20,
        )
        if response.status_code in (401, 403):
            raise OpenAIError("OpenAI rejected your API key or does not have Realtime access.")
        if response.status_code == 429:
            raise OpenAIError("OpenAI rate limit or credit limit reached.")
        if response.status_code == 400:
            raise OpenAIError("OpenAI rejected the Realtime session configuration.")
        response.raise_for_status()
        data = response.json()
        secret = data.get("value") or (data.get("client_secret") or {}).get("value")
        if not secret:
            raise OpenAIError("OpenAI did not return a Realtime session token.")
        return {
            "client_secret": secret,
            "expires_at": data.get("expires_at"),
            "call_url": CALLS_URL,
            "model": cfg["model"],
            "voice": cfg["voice"],
            "vad_eagerness": cfg["vad_eagerness"],
            "noise_reduction": cfg["noise_reduction"],
        }
    except OpenAIError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise OpenAIError("Could not start an OpenAI Realtime voice session.") from exc
