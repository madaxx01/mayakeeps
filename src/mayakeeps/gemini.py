"""Google Gemini Developer API provider (optional alongside OpenAI default)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import uuid

import httpx

from . import config, secret_store, usage

MODEL = "gemini-2.5-flash"
API = "https://generativelanguage.googleapis.com/v1beta"
MANAGE_URL = "https://aistudio.google.com/apikey"

_NON_CHAT_TOKENS = (
    "tts", "image", "nano-banana", "lyria", "transcribe", "robotics",
    "computer-use", "antigravity", "deep-research", "embedding",
    "imagen", "veo", "aqa", "learnlm",
)

_PRIORITY_MODELS = (
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-2.5-flash-lite",
)


class GeminiError(RuntimeError):
    """Safe user-facing error; never includes HTTP bodies or credentials."""


def state_dir() -> Path:
    override = os.environ.get("MAYAKEEPS_GEMINI_DIR")
    if override:
        return Path(override)
    return config.state_root() / "gemini"


def _env_key() -> tuple[str, str]:
    for name in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = (os.environ.get(name) or "").strip()
        if val:
            return val, name
    return "", ""


def api_key() -> str:
    env_val, _ = _env_key()
    if env_val:
        return env_val
    root = state_dir()
    with secret_store.locked(root):
        try:
            saved = secret_store.read_json(root, "credentials.bin", protected=True)
        except secret_store.SecretStoreError as exc:
            raise GeminiError("Saved Gemini key could not be read. Re-enter your API key.") from exc
    key = (saved.get("api_key") or "").strip()
    if not key:
        raise GeminiError("Set GEMINI_API_KEY or save an API key in MayaKeeps' Models panel.")
    return key


def status() -> dict:
    env_val, env_name = _env_key()
    if env_val:
        return {
            "connected": True,
            "source": "env",
            "env_var": env_name,
            "default_model": MODEL,
            "manage_url": MANAGE_URL,
        }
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
    return {
        "connected": has_saved,
        "source": "saved" if has_saved else "",
        "env_var": "",
        "default_model": MODEL,
        "manage_url": MANAGE_URL,
    }


def save_key(key: str) -> None:
    cleaned = (key or "").strip()
    if not cleaned:
        raise GeminiError("Enter a Gemini API key.")
    models = _fetch_models(cleaned)
    root = state_dir()
    with secret_store.locked(root):
        secret_store.write_json(root, "credentials.bin", {"api_key": cleaned}, protected=True)
    from . import chatgpt
    picked = models[0]["id"] if models else MODEL
    chatgpt.auto_select_if_unconfigured("gemini", picked)


def clear_key() -> None:
    root = state_dir()
    with secret_store.locked(root):
        (root / "credentials.bin").unlink(missing_ok=True)


def _is_chat_model(model_id: str) -> bool:
    low = model_id.lower()
    if not (low.startswith("gemini-") or low.startswith("gemma-")):
        return False
    return not any(tok in low for tok in _NON_CHAT_TOKENS)


def _sort_key(model: dict) -> tuple[int, str]:
    mid = model["id"]
    try:
        return (_PRIORITY_MODELS.index(mid), mid)
    except ValueError:
        return (len(_PRIORITY_MODELS), mid)


def _fetch_models(key: str) -> list[dict]:
    try:
        response = httpx.get(
            API + "/models",
            params={"pageSize": 100},
            headers={"x-goog-api-key": key},
            timeout=20,
        )
        if response.status_code in (400, 401, 403):
            raise GeminiError("Gemini API key was rejected. Check your key in Google AI Studio.")
        response.raise_for_status()
        payload = response.json()
    except GeminiError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise GeminiError("Could not load Gemini models. Check your network and API key.") from exc

    models = []
    for item in payload.get("models", []):
        methods = item.get("supportedGenerationMethods") or []
        if "generateContent" not in methods:
            continue
        raw_name = item.get("name", "")
        mid = raw_name[len("models/"):] if raw_name.startswith("models/") else raw_name
        if not mid or not _is_chat_model(mid):
            continue
        models.append({"id": mid, "name": item.get("displayName") or mid})
    models.sort(key=_sort_key)
    return models


def available_models() -> list[dict]:
    return _fetch_models(api_key())


def _relocate_clock(text: str) -> str:
    match = re.search(r"<current-time>.*?</current-time>", text, flags=re.S)
    if not match:
        return text
    clock_block = match.group(0)
    without = (text[:match.start()] + text[match.end():]).strip()
    without = re.sub(r"\n{3,}", "\n\n", without)
    return f"{without}\n\n{clock_block}" if without else clock_block


def _clean_schema(schema: dict) -> dict:
    if not isinstance(schema, dict):
        return schema
    cleaned = {}
    for k, v in schema.items():
        if k in ("additionalProperties", "strict", "$schema"):
            continue
        if isinstance(v, dict):
            cleaned[k] = _clean_schema(v)
        elif isinstance(v, list):
            cleaned[k] = [_clean_schema(item) if isinstance(item, dict) else item for item in v]
        else:
            cleaned[k] = v
    return cleaned


def _gemini_tools(tools: list[dict] | None) -> list[dict] | None:
    if not tools:
        return None
    declarations = []
    for t in tools:
        decl = {"name": t["name"], "description": t.get("description", "")}
        if t.get("parameters"):
            decl["parameters"] = _clean_schema(t["parameters"])
        declarations.append(decl)
    return [{"functionDeclarations": declarations}] if declarations else None


def _content_parts(content) -> list[dict]:
    if isinstance(content, str):
        return [{"text": content}] if content else []
    if not isinstance(content, list):
        return []
    parts = []
    for block in content:
        btype = block.get("type")
        if btype in ("text", "input_text"):
            text = block.get("text", "")
            if text:
                parts.append({"text": text})
        elif btype == "image":
            parts.append({"inlineData": {"mimeType": block["media_type"], "data": block["data"]}})
        elif btype in ("image_url", "input_image"):
            url = block.get("image_url")
            if isinstance(url, dict):
                url = url.get("url", "")
            if isinstance(url, str) and url.startswith("data:") and ";base64," in url:
                header, b64 = url.split(";base64,", 1)
                mime = header[len("data:"):]
                parts.append({"inlineData": {"mimeType": mime, "data": b64}})
    return parts


def _build_payload(messages: list[dict], tools: list[dict] | None = None) -> dict:
    system_chunks: list[str] = []
    call_names: dict[str, str] = {}
    raw_contents: list[dict] = []

    for msg in messages:
        if msg.get("role") == "system":
            text = msg.get("content")
            if isinstance(text, str) and text.strip():
                system_chunks.append(text)
            continue
        mtype = msg.get("type")
        if mtype == "gemini_model_parts":
            parts = msg.get("parts") or []
            for p in parts:
                fc = p.get("functionCall")
                if isinstance(fc, dict) and fc.get("id") and fc.get("name"):
                    call_names[fc["id"]] = fc["name"]
            if parts:
                raw_contents.append({"role": "model", "parts": parts})
            continue
        if mtype == "function_call":
            cid = msg.get("call_id", "")
            name = msg.get("name", "")
            if cid and name:
                call_names[cid] = name
            if msg.get("_replay_skip"):
                continue
            args = msg.get("arguments", {})
            if isinstance(args, str):
                try:
                    args = json.loads(args) if args else {}
                except ValueError:
                    args = {}
            fc_obj = {"name": name, "args": args}
            if cid:
                fc_obj["id"] = cid
            raw_contents.append({"role": "model", "parts": [{"functionCall": fc_obj}]})
            continue
        if mtype == "function_call_output":
            cid = msg.get("call_id", "")
            name = msg.get("name") or call_names.get(cid, "tool")
            fr_obj = {"name": name, "response": {"output": msg.get("output", "")}}
            if cid:
                fr_obj["id"] = cid
            raw_contents.append({"role": "user", "parts": [{"functionResponse": fr_obj}]})
            continue
        role = msg.get("role")
        if role in ("user", "assistant", "model"):
            g_role = "model" if role in ("assistant", "model") else "user"
            parts = _content_parts(msg.get("content"))
            if parts:
                raw_contents.append({"role": g_role, "parts": parts})

    contents: list[dict] = []
    for item in raw_contents:
        if contents and contents[-1]["role"] == item["role"]:
            contents[-1]["parts"].extend(item["parts"])
        else:
            contents.append({"role": item["role"], "parts": list(item["parts"])})

    body: dict = {"contents": contents}
    if system_chunks:
        sys_text = _relocate_clock("\n\n".join(system_chunks))
        body["systemInstruction"] = {"parts": [{"text": sys_text}]}
    g_tools = _gemini_tools(tools)
    if g_tools:
        body["tools"] = g_tools
    return body


def _events(model: str, body: dict):
    with usage.request("gemini", model) as call:
        yield from _provider_events(model, body, call)


def _provider_events(model: str, body: dict, call):
    key = api_key()
    completed = False
    url = f"{API}/models/{model}:streamGenerateContent"
    try:
        with httpx.stream(
            "POST",
            url,
            params={"alt": "sse"},
            headers={"x-goog-api-key": key},
            json=body,
            timeout=httpx.Timeout(180, connect=10),
        ) as response:
            if response.status_code == 429:
                raise GeminiError("Gemini rate limit or quota reached.")
            if response.status_code in (401, 403):
                raise GeminiError("Gemini API access was denied. Check your API key.")
            if response.status_code == 400:
                raise GeminiError("Gemini rejected the request. Check model access and conversation length.")
            if response.status_code == 404:
                raise GeminiError(f"Gemini model '{model}' was not found.")
            response.raise_for_status()
            for line in response.iter_lines():
                if not line or not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if not payload or payload == "[DONE]":
                    continue
                event = json.loads(payload)
                if "error" in event:
                    raise GeminiError("Gemini returned an error while generating the response.")
                meta = event.get("usageMetadata") or {}
                if meta:
                    cand_tokens = meta.get("candidatesTokenCount")
                    thought_tokens = meta.get("thoughtsTokenCount")
                    out_tokens = (
                        (cand_tokens or 0) + (thought_tokens or 0)
                        if cand_tokens is not None or thought_tokens is not None
                        else None
                    )
                    cached_tokens = meta.get("cachedContentTokenCount")
                    call.observe(
                        {
                            "input_tokens": meta.get("promptTokenCount"),
                            "output_tokens": out_tokens,
                            "total_tokens": meta.get("totalTokenCount"),
                            "input_tokens_details": {"cached_tokens": cached_tokens} if cached_tokens is not None else {},
                            "output_tokens_details": {"reasoning_tokens": thought_tokens} if thought_tokens is not None else {},
                        },
                        response_id=event.get("responseId"),
                    )
                candidates = event.get("candidates") or []
                if candidates and candidates[0].get("finishReason"):
                    completed = True
                yield event
        if not completed:
            raise GeminiError("Gemini disconnected before completing the response.")
    except GeminiError:
        call.status = "error"
        raise
    except (httpx.HTTPError, ValueError) as exc:
        call.status = "error"
        raise GeminiError("The connection to Gemini failed. Please try again.") from exc


def stream(messages: list[dict], model: str, max_chars: int | None = None):
    body = _build_payload(messages)
    count = 0
    for event in _events(model, body):
        for cand in event.get("candidates") or []:
            content = cand.get("content") or {}
            for part in content.get("parts") or []:
                if part.get("thought"):
                    continue
                text = part.get("text")
                if text:
                    count += len(text)
                    if max_chars is not None and count > max_chars:
                        raise GeminiError("Gemini extraction exceeded its response limit.")
                    yield text
    if not count:
        raise GeminiError("Gemini completed without a text response.")


def respond(inputs: list[dict], model: str, tools: list[dict]):
    body = _build_payload(inputs, tools=tools)
    collected_parts: list[dict] = []
    call_items: list[dict] = []
    for event in _events(model, body):
        for cand in event.get("candidates") or []:
            content = cand.get("content") or {}
            for part in content.get("parts") or []:
                collected_parts.append(part)
                if "functionCall" in part:
                    fc = part["functionCall"]
                    call_id = fc.get("id") or f"gemini_{uuid.uuid4().hex[:12]}"
                    fc["id"] = call_id
                    args_json = json.dumps(fc.get("args") or {})
                    call_info = {"call_id": call_id, "name": fc["name"], "arguments": args_json}
                    call_items.append({"type": "function_call", **call_info, "_replay_skip": True})
                    yield ("call", call_info)
                elif not part.get("thought") and part.get("text"):
                    yield ("text", part["text"])
    output: list[dict] = []
    if collected_parts:
        output.append({"type": "gemini_model_parts", "parts": collected_parts})
    output.extend(call_items)
    yield ("output", output)
