"""Google Gemini Developer API provider (optional alongside OpenAI default)."""
from __future__ import annotations

import base64
import hashlib
import html
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import threading
import time
from urllib.parse import parse_qs, urlencode, urlsplit
import uuid

import httpx

from . import config, provider_auth, secret_store, usage

MODEL = "gemini-2.5-flash"
API = "https://generativelanguage.googleapis.com/v1beta"
MANAGE_URL = "https://aistudio.google.com/apikey"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_SCOPES = (
    "openid email "
    "https://www.googleapis.com/auth/generative-language.retriever "
    "https://www.googleapis.com/auth/cloud-platform"
)
_login = {"state": "idle", "message": ""}
_oauth_cancel_lock = threading.Lock()
_oauth_cancel_event: threading.Event | None = None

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


def _oauth_client_config() -> tuple[str, str]:
    cid = (os.environ.get("MAYAKEEPS_GOOGLE_OAUTH_CLIENT_ID") or "").strip()
    csec = (os.environ.get("MAYAKEEPS_GOOGLE_OAUTH_CLIENT_SECRET") or "").strip()
    if cid:
        return cid, csec
    root = state_dir()
    try:
        if (root / "oauth_client.bin").exists():
            with secret_store.locked(root):
                saved = secret_store.read_json(root, "oauth_client.bin", protected=True)
            scid = (saved.get("client_id") or "").strip()
            scsec = (saved.get("client_secret") or "").strip()
            if scid:
                return scid, scsec
    except (secret_store.SecretStoreError, OSError):
        pass
    return "", ""


def save_oauth_config(client_id: str, client_secret: str = "") -> dict:
    cid = (client_id or "").strip()
    csec = (client_secret or "").strip()
    if not cid:
        raise GeminiError("Enter a Google OAuth Client ID.")
    root = state_dir()
    with secret_store.locked(root):
        secret_store.write_json(
            root,
            "oauth_client.bin",
            {"client_id": cid, "client_secret": csec},
            protected=True,
        )
    return status()


def _gcloud_bin() -> str | None:
    return shutil.which("gcloud")


def _adc_path() -> Path | None:
    env_p = (os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    candidates = [Path(env_p)] if env_p else []
    candidates.append(Path.home() / ".config" / "gcloud" / "application_default_credentials.json")
    if os.environ.get("APPDATA"):
        candidates.append(Path(os.environ["APPDATA"]) / "gcloud" / "application_default_credentials.json")
    for p in candidates:
        try:
            if p.is_file():
                data = json.loads(p.read_text(encoding="utf-8"))
                if data.get("type") == "authorized_user" and data.get("refresh_token") and data.get("client_id"):
                    return p
        except Exception:
            continue
    return None


def _gemini_cli_creds_path() -> Path | None:
    p = Path.home() / ".gemini" / "oauth_creds.json"
    try:
        if p.is_file():
            data = json.loads(p.read_text(encoding="utf-8"))
            if data.get("access_token") or data.get("refresh_token"):
                return p
    except Exception:
        pass
    return None


def _read_oauth() -> dict:
    root = state_dir()
    try:
        if (root / "oauth.bin").exists():
            with secret_store.locked(root):
                return secret_store.read_json(root, "oauth.bin", protected=True)
    except (secret_store.SecretStoreError, OSError):
        pass
    return {}


def _refresh_google_token(client_id: str, client_secret: str, refresh_token: str) -> dict:
    body = {
        "grant_type": "refresh_token",
        "client_id": client_id,
        "refresh_token": refresh_token,
    }
    if client_secret:
        body["client_secret"] = client_secret
    try:
        resp = httpx.post(GOOGLE_TOKEN_URL, data=body, timeout=20)
        if resp.status_code in (400, 401, 403):
            raise GeminiError("Google sign-in expired or was revoked. Sign in with Google again.")
        resp.raise_for_status()
        data = resp.json()
        if not data.get("access_token"):
            raise GeminiError("Google did not return a usable access token.")
        return data
    except GeminiError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise GeminiError("Could not refresh Google access token. Please try again.") from exc


def _oauth_headers() -> dict | None:
    acc = _read_oauth()
    if not acc:
        return None
    if acc.get("source") == "gcloud_adc":
        adc_p = _adc_path()
        if not adc_p:
            raise GeminiError("Google Cloud ADC file not found. Run `gcloud auth application-default login`.")
        adc = json.loads(adc_p.read_text(encoding="utf-8"))
        if time.time() >= acc.get("expires_at", 0) - 60 or not acc.get("access_token"):
            tokens = _refresh_google_token(adc["client_id"], adc.get("client_secret", ""), adc["refresh_token"])
            acc["access_token"] = tokens["access_token"]
            acc["expires_at"] = time.time() + int(tokens.get("expires_in", 3600))
            with secret_store.locked(state_dir()):
                secret_store.write_json(state_dir(), "oauth.bin", acc, protected=True)
        headers = {"Authorization": "Bearer " + acc["access_token"]}
        if adc.get("quota_project_id"):
            headers["x-goog-user-project"] = adc["quota_project_id"]
        return headers

    if time.time() >= acc.get("expires_at", 0) - 60 or not acc.get("access_token"):
        if not acc.get("refresh_token") or not acc.get("client_id"):
            raise GeminiError("Google sign-in expired. Sign in with Google again.")
        tokens = _refresh_google_token(acc["client_id"], acc.get("client_secret", ""), acc["refresh_token"])
        acc["access_token"] = tokens["access_token"]
        acc["expires_at"] = time.time() + int(tokens.get("expires_in", 3600))
        if tokens.get("refresh_token"):
            acc["refresh_token"] = tokens["refresh_token"]
        with secret_store.locked(state_dir()):
            secret_store.write_json(state_dir(), "oauth.bin", acc, protected=True)
    return {"Authorization": "Bearer " + acc["access_token"]}


def has_oauth() -> bool:
    return provider_auth.usable(_read_oauth(), _adc_path() is not None)


def oauth_headers() -> dict:
    """Return Bearer headers strictly from the signed-in Google account / ADC (never API key)."""
    headers = _oauth_headers()
    if not headers:
        raise GeminiError("Sign in with Google first to use the Gemini API.")
    return headers


def _auth_headers() -> dict:
    if status()["auth_mode"] == "oauth":
        return oauth_headers()
    return {"x-goog-api-key": api_key()}


def status() -> dict:
    return provider_auth.describe(
        state_dir(), _read_oauth(), _env_key()[1], client_id=_oauth_client_config()[0],
        login=_login, default_model=MODEL, manage_url=MANAGE_URL,
        adc_available=_adc_path() is not None, gcloud_available=_gcloud_bin() is not None,
        cli_available=(Path.home() / ".gemini" / "oauth_creds.json").is_file(),
    )


def _connect_account(acc: dict) -> list[dict]:
    """Validate this exact credential before replacing any working connection."""
    headers = {"Authorization": "Bearer " + acc["access_token"]}
    if acc.get("quota_project_id"):
        headers["x-goog-user-project"] = acc["quota_project_id"]
    models = _fetch_models(headers)
    with secret_store.locked(state_dir()):
        secret_store.write_json(state_dir(), "oauth.bin", acc, protected=True)
    provider_auth.select(state_dir(), "oauth")
    return models


def disconnect_oauth() -> None:
    root = state_dir()
    with secret_store.locked(root):
        (root / "oauth.bin").unlink(missing_ok=True)
    _login.update(state="idle", message="")


def begin_login(source: str = "browser") -> dict:
    """Start Google OAuth 2.0 PKCE browser sign-in or link local gcloud ADC credentials."""
    cid, csec = _oauth_client_config()
    if source == "cli":
        cli_p = _gemini_cli_creds_path()
        if not cli_p:
            raise GeminiError("Sign in to Gemini CLI first.")
        cli = json.loads(cli_p.read_text(encoding="utf-8"))
        try:
            expiry = float(cli.get("expiry_date") or 0)
        except (TypeError, ValueError) as exc:
            raise GeminiError("Refresh your Gemini CLI session, then reconnect.") from exc
        acc = {"source": "gemini_cli", "access_token": cli.get("access_token"),
               "expires_at": expiry / 1000 if expiry > 1e12 else expiry, "email": "Gemini CLI"}
        if not provider_auth.usable(acc):
            raise GeminiError("Refresh your Gemini CLI session, then reconnect.")
        models = _connect_account(acc)
        from . import chatgpt
        chatgpt.auto_select_if_unconfigured("gemini", models[0]["id"] if models else MODEL)
        _login.update(state="connected", message="Connected via Gemini CLI.")
        return {"connected": True, "source": "gemini_cli"}
    if source == "gcloud" or not cid:
        adc_p = _adc_path() if source == "gcloud" else None
        if adc_p:
            adc = json.loads(adc_p.read_text(encoding="utf-8"))
            tokens = _refresh_google_token(adc["client_id"], adc.get("client_secret", ""), adc["refresh_token"])
            acc = {
                "source": "gcloud_adc",
                "access_token": tokens["access_token"],
                "expires_at": time.time() + int(tokens.get("expires_in", 3600)),
                "email": adc.get("quota_project_id") or "Google Cloud ADC",
                "quota_project_id": adc.get("quota_project_id"),
            }
            models = _connect_account(acc)
            from . import chatgpt

            chatgpt.auto_select_if_unconfigured("gemini", models[0]["id"] if models else MODEL)
            _login.update(state="connected", message="Connected via Google Cloud ADC.")
            return {"connected": True, "source": "gcloud_adc"}
        gcloud_exe = _gcloud_bin()
        if gcloud_exe and source == "gcloud":
            _login.update(state="pending", message="Opening Google sign-in via gcloud...")

            def _run_gcloud():
                try:
                    proc = subprocess.run(
                        [gcloud_exe, "auth", "application-default", "login", "--scopes", GOOGLE_SCOPES.replace(" ", ",")],
                        capture_output=True,
                        text=True,
                        timeout=240,
                        check=False,
                    )
                    if proc.returncode != 0:
                        _login.update(state="error", message="Google sign-in via gcloud did not complete.")
                        return
                    adc_now = _adc_path()
                    if not adc_now:
                        _login.update(state="error", message="Google sign-in completed, but ADC credentials were not found.")
                        return
                    adc = json.loads(adc_now.read_text(encoding="utf-8"))
                    tokens = _refresh_google_token(adc["client_id"], adc.get("client_secret", ""), adc["refresh_token"])
                    acc = {
                        "source": "gcloud_adc",
                        "access_token": tokens["access_token"],
                        "expires_at": time.time() + int(tokens.get("expires_in", 3600)),
                        "email": adc.get("quota_project_id") or "Google Cloud ADC",
                        "quota_project_id": adc.get("quota_project_id"),
                    }
                    models = _connect_account(acc)
                    from . import chatgpt

                    chatgpt.auto_select_if_unconfigured("gemini", models[0]["id"] if models else MODEL)
                    _login.update(state="connected", message="Signed in to Google via gcloud ADC.")
                except Exception as exc:
                    _login.update(state="error", message=str(exc))

            threading.Thread(target=_run_gcloud, daemon=True).start()
            return {"pending": True, "source": "gcloud_cli"}
        return {
            "needs_oauth_config": True,
            "message": "Enter your Google OAuth Client ID below to sign in directly in your browser (or install gcloud CLI).",
        }

    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(24)

    result_box = {"done": False}

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            parsed = urlsplit(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            try:
                if qs.get("error"):
                    raise GeminiError(f"Google sign-in cancelled: {qs['error']}")
                if not secrets.compare_digest(qs.get("state", ""), state):
                    raise GeminiError("Google sign-in state mismatch.")
                code = qs.get("code", "")
                if not code:
                    raise GeminiError("Google did not return an authorization code.")
                body = {
                    "grant_type": "authorization_code",
                    "code": code,
                    "client_id": cid,
                    "code_verifier": verifier,
                    "redirect_uri": redirect_uri,
                }
                if csec:
                    body["client_secret"] = csec
                resp = httpx.post(GOOGLE_TOKEN_URL, data=body, timeout=20)
                resp.raise_for_status()
                tokens = resp.json()
                email = ""
                try:
                    ui = httpx.get(
                        GOOGLE_USERINFO_URL,
                        headers={"Authorization": "Bearer " + tokens["access_token"]},
                        timeout=10,
                    )
                    if ui.status_code == 200:
                        email = ui.json().get("email", "")
                except Exception:
                    pass
                acc = {
                    "source": "oauth",
                    "client_id": cid,
                    "client_secret": csec,
                    "access_token": tokens["access_token"],
                    "refresh_token": tokens.get("refresh_token", ""),
                    "expires_at": time.time() + int(tokens.get("expires_in", 3600)),
                    "email": email,
                }
                models = _connect_account(acc)
                from . import chatgpt

                chatgpt.auto_select_if_unconfigured("gemini", models[0]["id"] if models else MODEL)
                _login.update(state="connected", message=f"Signed in as {email or 'Google user'}.")
                msg = "<h1>Signed in to Google AI!</h1><p>You can close this tab and return to MayaKeeps.</p>"
                self.send_response(200)
            except Exception as exc:
                _login.update(state="error", message=str(exc))
                msg = f"<h1>Google Sign-In Failed</h1><p>{html.escape(str(exc))}</p>"
                self.send_response(400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", "default-src 'none'")
            self.end_headers()
            self.wfile.write(msg.encode("utf-8"))
            result_box["done"] = True

    global _oauth_cancel_event
    cancel_ev = threading.Event()
    with _oauth_cancel_lock:
        if _oauth_cancel_event is not None:
            _oauth_cancel_event.set()
        _oauth_cancel_event = cancel_ev

    server = HTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/callback"
    _login.update(state="pending", message="Waiting for Google sign-in...")

    def _serve():
        server.timeout = 0.5
        deadline = time.time() + 300
        try:
            while not result_box["done"] and not cancel_ev.is_set() and time.time() < deadline:
                server.handle_request()
        finally:
            server.server_close()
            if not result_box["done"] and not cancel_ev.is_set():
                _login.update(state="idle", message="")

    threading.Thread(target=_serve, daemon=True, name="mayakeeps-google-oauth").start()
    auth_url = GOOGLE_AUTH_URL + "?" + urlencode(
        {
            "client_id": cid,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_SCOPES,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": state,
            "access_type": "offline",
            "prompt": "consent",
        }
    )
    return {"url": auth_url}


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


def _fetch_models(headers: dict) -> list[dict]:
    try:
        response = httpx.get(
            API + "/models",
            params={"pageSize": 100},
            headers=headers,
            timeout=20,
        )
        if response.status_code in (400, 401, 403):
            raise GeminiError("Google AI rejected those credentials. Check your API key or Google sign-in.")
        response.raise_for_status()
        payload = response.json()
    except GeminiError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise GeminiError("Could not load Gemini models. Check your network and credentials.") from exc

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


def save_key(key: str) -> None:
    if _env_key()[0]:
        raise GeminiError("Remove the environment key before saving a different key.")
    cleaned = (key or "").strip()
    if not cleaned:
        raise GeminiError("Enter a Gemini API key.")
    models = _fetch_models({"x-goog-api-key": cleaned})
    root = state_dir()
    with secret_store.locked(root):
        secret_store.write_json(root, "credentials.bin", {"api_key": cleaned}, protected=True)
    provider_auth.select(root, "api_key")
    from . import chatgpt
    picked = models[0]["id"] if models else MODEL
    chatgpt.auto_select_if_unconfigured("gemini", picked)


def available_models() -> list[dict]:
    return _fetch_models(_auth_headers())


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
    headers = _auth_headers()
    completed = False
    url = f"{API}/models/{model}:streamGenerateContent"
    try:
        with httpx.stream(
            "POST",
            url,
            params={"alt": "sse"},
            headers=headers,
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
