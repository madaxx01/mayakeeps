"""ChatGPT subscription OAuth provider + unified model selection settings.

Uses OpenAI's public, dynamically registered Sign in with ChatGPT flow.
On first sign-in, MayaKeeps automatically selects the best available ChatGPT
model for both chat and CiteMem extraction so setup takes one click.
"""
from __future__ import annotations

import base64
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import ssl
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import uuid

import certifi
import httpx

from . import config, secret_store, usage

MODEL = "gpt-5.6-sol"
API = "https://api.openai.com/v1"
ISSUER = "https://auth.openai.com"
TOKEN_URL = ISSUER + "/api/accounts/oauth/token"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
MANAGE_URL = "https://chatgpt.com/#settings/Usage"
VALID_PROVIDERS = ("chatgpt", "openai", "gemini", "local")
_login = {"state": "idle", "message": ""}


class ChatGPTError(RuntimeError):
    """Safe user-facing error; never includes HTTP bodies or credentials."""


def state_dir() -> Path:
    override = os.environ.get("MAYAKEEPS_CHATGPT_DIR")
    if override:
        return Path(override)
    return config.state_root() / "chatgpt"


def _read(name: str, protected: bool = False) -> dict:
    try:
        return secret_store.read_json(state_dir(), name, protected=protected)
    except secret_store.SecretStoreError as exc:
        raise ChatGPTError("MayaKeeps' ChatGPT settings could not be read. Reconnect ChatGPT.") from exc


def _write(name: str, value: dict, protected: bool = False) -> None:
    secret_store.write_json(state_dir(), name, value, protected=protected)


def _has_chatgpt_account() -> bool:
    try:
        with secret_store.locked(state_dir()):
            acc = _read("credentials.bin", protected=True)
        return bool(acc and PLAN_SCOPE in acc.get("scopes", []) and not acc.get("reauth_required"))
    except ChatGPTError:
        return False


def settings() -> dict:
    """Return active chat/extraction provider selection, with smart OpenAI-first defaults."""
    with secret_store.locked(state_dir()):
        saved = _read("models.json")
    if saved.get("chat_provider") in VALID_PROVIDERS and saved.get("extraction_provider") in VALID_PROVIDERS:
        return {
            "chat_provider": saved["chat_provider"],
            "chat_model": saved.get("chat_model", MODEL),
            "extraction_provider": saved["extraction_provider"],
            "extraction_model": saved.get("extraction_model", MODEL),
            "configured": True,
        }
    # Smart zero-config defaults when models.json has not been saved yet:
    if _has_chatgpt_account():
        return {
            "chat_provider": "chatgpt",
            "chat_model": MODEL,
            "extraction_provider": "chatgpt",
            "extraction_model": MODEL,
            "configured": True,
        }
    from . import gemini, openai_api

    if openai_api.has_key():
        return {
            "chat_provider": "openai",
            "chat_model": config.OPENAI_DEFAULT_MODEL,
            "extraction_provider": "openai",
            "extraction_model": config.OPENAI_DEFAULT_MODEL,
            "configured": True,
        }
    if gemini.status()["connected"]:
        return {
            "chat_provider": "gemini",
            "chat_model": gemini.MODEL,
            "extraction_provider": "gemini",
            "extraction_model": gemini.MODEL,
            "configured": True,
        }
    return {
        "chat_provider": "unconfigured",
        "chat_model": MODEL,
        "extraction_provider": "unconfigured",
        "extraction_model": MODEL,
        "configured": False,
    }


def auto_select_if_unconfigured(provider: str, model: str) -> None:
    """Automatically save chat+extraction settings on first provider connection."""
    with secret_store.locked(state_dir()):
        saved = _read("models.json")
        if saved.get("chat_provider") in VALID_PROVIDERS:
            return
        _write(
            "models.json",
            {
                "chat_provider": provider,
                "chat_model": model,
                "extraction_provider": provider,
                "extraction_model": model,
            },
        )


def _token_request(body: dict) -> dict:
    try:
        response = httpx.post(TOKEN_URL, data=body, timeout=25)
        if response.status_code in (400, 401, 403):
            raise ChatGPTError("ChatGPT sign-in expired or was declined. Continue with ChatGPT again.")
        response.raise_for_status()
        result = response.json()
        if not result.get("access_token") or result.get("token_type", "").lower() != "bearer":
            raise ChatGPTError("OpenAI did not return a usable ChatGPT credential.")
        return result
    except (httpx.HTTPError, ValueError) as exc:
        raise ChatGPTError("Could not contact OpenAI to sign in. Please try again.") from exc


def access_token() -> str:
    with secret_store.locked(state_dir()):
        account = _read("credentials.bin", protected=True)
        if not account or PLAN_SCOPE not in account.get("scopes", []):
            raise ChatGPTError("Connect your ChatGPT subscription in MayaKeeps first.")
        if account.get("reauth_required"):
            raise ChatGPTError("Reconnect ChatGPT in MayaKeeps' Models panel.")
        if time.time() >= account["expires_at"] - 60:
            if not account.get("refresh_token"):
                raise ChatGPTError("Reconnect ChatGPT in MayaKeeps' Models panel.")
            try:
                tokens = _token_request(
                    {
                        "grant_type": "refresh_token",
                        "client_id": account["client_id"],
                        "refresh_token": account["refresh_token"],
                        "resource": API,
                    }
                )
            except ChatGPTError as exc:
                if "expired or was declined" in str(exc):
                    account["reauth_required"] = True
                    _write("credentials.bin", account, protected=True)
                raise
            if not tokens.get("refresh_token"):
                raise ChatGPTError("OpenAI did not return a replacement refresh token. Reconnect ChatGPT.")
            account.update(
                access_token=tokens["access_token"],
                refresh_token=tokens["refresh_token"],
                expires_at=time.time() + int(tokens.get("expires_in", 3600)),
            )
            if "scope" in tokens:
                account["scopes"] = tokens["scope"].split()
            _write("credentials.bin", account, protected=True)
        if PLAN_SCOPE not in account["scopes"]:
            raise ChatGPTError("ChatGPT plan usage is not enabled. Reconnect and authorize plan usage.")
        return account["access_token"]


def available_models() -> list[dict]:
    token = access_token()
    try:
        response = httpx.get(API + "/models", headers={"Authorization": "Bearer " + token}, timeout=20)
        response.raise_for_status()
        return [
            {"id": m["slug"], "name": m.get("display_name", m["slug"])}
            for m in response.json()["models"]
            if m.get("visibility") == "list"
        ]
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise ChatGPTError("Could not load your ChatGPT models. Reconnect if your login has expired.") from exc


def save_settings(value: dict) -> None:
    if any(value.get(role + "_provider") not in VALID_PROVIDERS for role in ("chat", "extraction")):
        raise ChatGPTError("Choose ChatGPT, OpenAI API, Gemini, or Local for each role.")
    cg = [value[role + "_model"] for role in ("chat", "extraction") if value[role + "_provider"] == "chatgpt"]
    if cg:
        supported = {m["id"] for m in available_models()}
        if any(model not in supported for model in cg):
            raise ChatGPTError("A selected model is not available to your ChatGPT account.")
    oai = [value[role + "_model"] for role in ("chat", "extraction") if value[role + "_provider"] == "openai"]
    if oai:
        from . import openai_api

        supported = {m["id"] for m in openai_api.available_models()}
        if any(model not in supported for model in oai):
            raise ChatGPTError("A selected OpenAI model is not available for your API key.")
    gem = [value[role + "_model"] for role in ("chat", "extraction") if value[role + "_provider"] == "gemini"]
    if gem:
        from . import gemini

        supported = {m["id"] for m in gemini.available_models()}
        if any(model not in supported for model in gem):
            raise ChatGPTError("A selected Gemini model is not available for your API key.")
    with secret_store.locked(state_dir()):
        _write(
            "models.json",
            {k: value[k] for k in ("chat_provider", "chat_model", "extraction_provider", "extraction_model")},
        )


def status() -> dict:
    from . import gemini, openai_api, providers

    with secret_store.locked(state_dir()):
        account = _read("credentials.bin", protected=True)
    emb = providers.active_embedding_info()
    return {
        "connected": bool(account),
        "plan_enabled": PLAN_SCOPE in account.get("scopes", []),
        "reauth_required": bool(account.get("reauth_required")),
        "email": account.get("email", ""),
        "login": dict(_login),
        "settings": settings(),
        "requested_model": MODEL,
        "local_chat_model": config.CHAT_MODEL,
        "local_extraction_model": config.EXTRACTION_MODEL,
        "embedding": emb,
        "manage_url": MANAGE_URL,
        "gemini": gemini.status(),
        "openai": openai_api.status(),
    }


def reset_provider(provider_name: str) -> None:
    with secret_store.locked(state_dir()):
        saved = _read("models.json")
        if not saved:
            return
        changed = False
        for role in ("chat", "extraction"):
            if saved.get(role + "_provider") == provider_name:
                saved.pop(role + "_provider", None)
                saved.pop(role + "_model", None)
                changed = True
        if changed:
            if not saved:
                (state_dir() / "models.json").unlink(missing_ok=True)
            else:
                _write("models.json", saved)


def disconnect() -> None:
    with secret_store.locked(state_dir()):
        if _login["state"] == "pending":
            raise ChatGPTError("Finish or wait for the current sign-in to expire before disconnecting.")
        (state_dir() / "credentials.bin").unlink(missing_ok=True)
    reset_provider("chatgpt")


def _verify_identity(token: str, client_id: str, nonce: str) -> dict:
    import jwt

    try:
        tls = ssl.create_default_context(cafile=certifi.where())
        key = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json", timeout=15, ssl_context=tls).get_signing_key_from_jwt(
            token
        )
        claims = jwt.decode(
            token,
            key.key,
            algorithms=["RS256"],
            audience=client_id,
            issuer=ISSUER,
            leeway=5,
            options={"require": ["sub", "exp", "iat", "nonce"]},
        )
        if not isinstance(claims["sub"], str) or not claims["sub"] or claims["nonce"] != nonce:
            raise ChatGPTError("ChatGPT sign-in identity could not be verified.")
        return claims
    except jwt.PyJWKClientConnectionError as exc:
        raise ChatGPTError("Could not securely fetch OpenAI's signing keys. Please try signing in again.") from exc
    except jwt.PyJWTError as exc:
        raise ChatGPTError("ChatGPT sign-in identity could not be verified.") from exc


def _complete_login(pending: dict, query: dict) -> str:
    if time.time() >= pending["deadline"] or not secrets.compare_digest(query.get("state", ""), pending["state"]):
        raise ChatGPTError("Sign-in expired or could not be verified. Start again in MayaKeeps.")
    if query.get("error"):
        raise ChatGPTError("ChatGPT sign-in was cancelled. You can try again in MayaKeeps.")
    client_id = query.get("client_id", pending.get("client_id", ""))
    if not client_id.startswith("oaiapp_") or (pending.get("client_id") and client_id != pending["client_id"]):
        raise ChatGPTError("ChatGPT did not return the expected app registration.")
    if not query.get("code"):
        raise ChatGPTError("ChatGPT did not return an authorization code.")
    tokens = _token_request(
        {
            "grant_type": "authorization_code",
            "code": query["code"],
            "client_id": client_id,
            "code_verifier": pending["verifier"],
            "redirect_uri": pending["redirect_uri"],
            "resource": API,
        }
    )
    claims = _verify_identity(tokens.get("id_token", ""), client_id, pending["nonce"])
    if pending.get("subject") and claims["sub"] != pending["subject"]:
        raise ChatGPTError("That is a different ChatGPT account. Disconnect before changing accounts.")
    scopes = tokens.get("scope", "").split()
    with secret_store.locked(state_dir()):
        _write(
            "credentials.bin",
            {
                "client_id": client_id,
                "subject": claims["sub"],
                "email": claims.get("email", ""),
                "id_token": tokens["id_token"],
                "access_token": tokens["access_token"],
                "refresh_token": tokens.get("refresh_token"),
                "scopes": scopes,
                "expires_at": time.time() + int(tokens.get("expires_in", 3600)),
            },
            protected=True,
        )
    if PLAN_SCOPE not in scopes:
        raise ChatGPTError("Signed in, but ChatGPT plan usage was not granted. Reconnect to enable it.")

    # Auto-pick the best available model and save both chat & extraction roles!
    chosen = MODEL
    try:
        models = available_models()
        ids = [m["id"] for m in models]
        if MODEL not in ids and ids:
            chosen = ids[0]
    except ChatGPTError:
        pass
    auto_select_if_unconfigured("chatgpt", chosen)
    return chosen


def begin_login() -> str:
    global _login
    with secret_store.locked(state_dir()):
        if _login["state"] == "pending":
            raise ChatGPTError("A sign-in is already waiting in your browser (expires after ten minutes).")
        host = _read("host.json")
        if not host:
            host = {"id": "urn:uuid:" + str(uuid.uuid4())}
            _write("host.json", host)
        account = _read("credentials.bin", protected=True)
        pending = {
            "state": secrets.token_urlsafe(32),
            "nonce": secrets.token_urlsafe(32),
            "verifier": secrets.token_urlsafe(64),
            "deadline": time.time() + 600,
            "client_id": account.get("client_id"),
            "subject": account.get("subject"),
        }

        class Callback(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                if url.path != "/auth/callback":
                    self.send_error(404)
                    return
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                if not secrets.compare_digest(query.get("state", ""), pending["state"]):
                    self.send_error(400, "Invalid sign-in state")
                    return
                try:
                    chosen = _complete_login(pending, query)
                    _login.update(
                        state="complete",
                        message=f"ChatGPT connected and configured ({chosen}). You're ready to chat!",
                    )
                except Exception as exc:
                    _login.update(
                        state="error",
                        message=str(exc) if isinstance(exc, ChatGPTError) else "Sign-in failed. Try again.",
                    )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(
                    b"<html><title>MayaKeeps</title><body style='font-family:system-ui;padding:2rem'>"
                    b"<h1>You're signed in!</h1>"
                    b"<p>MayaKeeps automatically configured your models. Return to the MayaKeeps tab and close this window.</p>"
                    b"</body></html>"
                )

        server = HTTPServer(("127.0.0.1", 0), Callback)
        server.timeout = 1
        pending["redirect_uri"] = f"http://127.0.0.1:{server.server_port}/auth/callback"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(pending["verifier"].encode()).digest()).decode().rstrip("=")
        params = {
            "client_id": pending["client_id"] or "dynamic_agent_client",
            "ext_agent_host_id": host["id"],
            "response_type": "code",
            "redirect_uri": pending["redirect_uri"],
            "scope": "openid profile email offline_access resource.invoke " + PLAN_SCOPE,
            "resource": API,
            "state": pending["state"],
            "nonce": pending["nonce"],
            "code_challenge_method": "S256",
            "code_challenge": challenge,
        }
        if not pending["client_id"]:
            params["agent_name_hint"] = "MayaKeeps"
        _login = {"state": "pending", "message": "Complete sign-in in your browser."}

        def listen():
            try:
                while _login["state"] == "pending" and time.time() < pending["deadline"]:
                    server.handle_request()
                if _login["state"] == "pending":
                    _login.update(state="error", message="Sign-in timed out. Continue with ChatGPT again.")
            finally:
                server.server_close()

        threading.Thread(target=listen, daemon=True, name="mayakeeps-chatgpt-login").start()
        return ISSUER + "/api/accounts/authorize?" + urlencode(params)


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
    with usage.request("chatgpt", body["model"]) as call:
        yield from _provider_events(body, call)


def _provider_events(body: dict, call):
    token = access_token()
    completed = False
    try:
        with httpx.stream(
            "POST",
            API + "/responses",
            headers={"Authorization": "Bearer " + token},
            json=body,
            timeout=httpx.Timeout(180, connect=10),
        ) as response:
            if response.status_code == 429:
                raise ChatGPTError("ChatGPT usage limit reached. Check ChatGPT settings or switch providers.")
            if response.status_code in (401, 403):
                raise ChatGPTError("ChatGPT access was denied. Reconnect your plan in Models.")
            if response.status_code == 400:
                raise ChatGPTError("ChatGPT rejected the request. Check model access and conversation length.")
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
                    raise ChatGPTError("ChatGPT did not complete the response. Check plan usage and try again.")
                if kind == "response.completed":
                    completed = True
                yield event
        if not completed:
            raise ChatGPTError("ChatGPT disconnected before completing the response. Please try again.")
    except ChatGPTError:
        call.status = "error"
        raise
    except (httpx.HTTPError, ValueError) as exc:
        call.status = "error"
        raise ChatGPTError("The connection to ChatGPT failed. Please try again.") from exc


def stream(messages: list[dict], model: str, max_chars: int | None = None):
    body = {"model": model, "input": _as_inputs(messages), "store": False, "stream": True}
    count = 0
    for event in _events(body):
        if event.get("type") in ("response.output_text.delta", "response.refusal.delta"):
            delta = event.get("delta", "")
            count += len(delta)
            if max_chars is not None and count > max_chars:
                raise ChatGPTError("ChatGPT extraction exceeded its response limit.")
            yield delta
    if not count:
        raise ChatGPTError("ChatGPT completed without a text response. Please try again.")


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
