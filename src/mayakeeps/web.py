"""FastAPI web server for MayaKeeps (Chat, CiteMem Inspector, OpenAI Realtime Voice, Keepsake Scrapbook)."""
from __future__ import annotations

from contextlib import asynccontextmanager, closing
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
from pathlib import Path
import queue
import secrets
import sys
import threading
import time
from typing import Callable, Optional
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

from . import (
    agent,
    approvals,
    attachments,
    background_worker,
    chatgpt,
    citemem_store,
    companion,
    config,
    db,
    gemini,
    provider_auth,
    mcp_bridge,
    memory,
    multimodal,
    openai_api,
    providers,
    search,
    session_close,
    temporal,
    timeparse,
    tools,
    usage,
)

STATIC_INDEX = Path(__file__).with_name("static") / "index.html"
STATIC_WIDGET = Path(__file__).with_name("static") / "widget.html"
STATIC_FONTS = Path(__file__).with_name("static") / "fonts"

_scrapbook_cookie_key = secrets.token_bytes(32)
_state_lock = threading.Lock()
_active_session_id: Optional[int] = None

_close_queue: "queue.Queue[Callable[[], None]]" = queue.Queue()
_close_worker_started = False
_close_worker_lock = threading.Lock()


def _close_worker_loop() -> None:
    while True:
        job = _close_queue.get()
        try:
            job()
        except Exception as exc:
            print(f"(mayakeeps: close-worker error: {exc!r})", file=sys.stderr)
        finally:
            _close_queue.task_done()


def _start_close_worker() -> None:
    global _close_worker_started
    with _close_worker_lock:
        if _close_worker_started:
            return
        _close_worker_started = True
    threading.Thread(target=_close_worker_loop, daemon=True, name="mayakeeps-close-worker").start()


def _ensure_session(conn) -> int:
    global _active_session_id
    with _state_lock:
        if _active_session_id is not None:
            row = db.get_session(conn, _active_session_id)
            if row is not None and row["ended_at"] is None:
                last_ts = db.get_last_message_time(conn, _active_session_id)
                if last_ts:
                    last_dt = temporal.aware(last_ts)
                    if last_dt and (datetime.now(timezone.utc) - last_dt.astimezone(timezone.utc)) > timedelta(
                        minutes=config.WEB_SESSION_IDLE_MINUTES
                    ):
                        old_id = _active_session_id
                        _active_session_id = db.start_session(conn)
                        _enqueue_close(old_id)
                return _active_session_id
        open_rows = db.get_open_sessions(conn)
        if open_rows:
            _active_session_id = int(open_rows[-1]["id"])
            for orphan in open_rows[:-1]:
                _enqueue_close(int(orphan["id"]))
        else:
            _active_session_id = db.start_session(conn)
        return _active_session_id


def _enqueue_close(session_id: int) -> None:
    def _job():
        c = db.get_conn()
        try:
            session_close.close_session(c, session_id)
        finally:
            c.close()

    _start_close_worker()
    _close_queue.put(_job)


def _is_loopback(request: Request) -> bool:
    host = request.client.host if request.client else ""
    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
        return False
    for hdr in ("origin", "referer"):
        val = request.headers.get(hdr)
        if val:
            parsed = urlsplit(val)
            if parsed.hostname not in ("127.0.0.1", "localhost", "::1"):
                return False
    return True


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _start_close_worker()
    conn = db.get_conn()
    try:
        _ensure_session(conn)
    finally:
        conn.close()
    background_worker.start()
    yield
    background_worker.stop()
    try:
        c = db.get_conn()
        try:
            c.execute("PRAGMA optimize")
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        finally:
            c.close()
    except Exception:
        pass


app = FastAPI(title="MayaKeeps", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
if STATIC_FONTS.is_dir():
    app.mount("/static/fonts", StaticFiles(directory=str(STATIC_FONTS)), name="fonts")

# Mount Keepsake Scrapbook at /scrapbook when present
try:
    from .scrapbook.server.app import app as _scrapbook_app
    from .scrapbook.server import db as _scrapbook_db

    _scrapbook_db.init_db()
    app.mount("/scrapbook", _scrapbook_app)
except Exception as _sb_exc:
    print(f"(mayakeeps: Keepsake scrapbook mount skipped: {_sb_exc})", file=sys.stderr)


@app.middleware("http")
async def _auth_middleware(request: Request, call_next):
    token = config.WEB_AUTH_TOKEN
    path = request.url.path
    is_scrapbook_shell = path in ("/scrapbook", "/scrapbook/") or path.startswith("/scrapbook/assets/") or path.startswith("/static/fonts/")
    if token and path not in ("/", "/widget", "/health", "/mcp") and not is_scrapbook_shell:
        auth = request.headers.get("authorization", "")
        cookie_tok = request.cookies.get("mayakeeps_token", "")
        bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        supplied = bearer or cookie_tok
        # Images and EventSource cannot set Authorization. Issue a separate,
        # same-origin browser credential for just those GETs, never a URL token.
        media_cookie = hmac.digest(_scrapbook_cookie_key, token.encode(), "sha256").hex()
        origin = request.headers.get("origin")
        is_media = request.method == "GET" and (
            path.startswith(("/scrapbook/data/stickers/", "/scrapbook/data/photos/",
                             "/scrapbook/api/maya/attachments/"))
            or (path.startswith("/scrapbook/api/") and path.endswith("/illustrate/stream"))
        )
        if supplied and secrets.compare_digest(supplied.encode(), token.encode()):
            if path == "/scrapbook/api/health":
                response = await call_next(request)
                response.set_cookie(
                    "mayakeeps_media", media_cookie, path="/scrapbook/", httponly=True,
                    samesite="strict", secure=request.url.scheme == "https",
                )
                return response
        elif not (
            is_media
            and request.headers.get("sec-fetch-site", "same-origin") == "same-origin"
            and (origin is None or origin == str(request.base_url).rstrip("/"))
            and secrets.compare_digest(request.cookies.get("mayakeeps_media", "").encode(), media_cookie.encode())
        ):
            return JSONResponse({"error": "Authentication required."}, status_code=401)
    response = await call_next(request)
    if path == "/scrapbook/assets/settings.js":
        response.headers["Cache-Control"] = "no-cache"
    if path.startswith("/static/fonts/"):
        response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


# --- Request models ----------------------------------------------------------

class ChatPayload(BaseModel):
    message: str
    client: str = "web"
    attachments: list[str] = []


class ApprovalPayload(BaseModel):
    approve: bool
    client: str = "web"


class ModelSelectionPayload(BaseModel):
    chat_provider: str
    chat_model: str
    extraction_provider: str
    extraction_model: str


class KeyPayload(BaseModel):
    api_key: str


class OAuthConfigPayload(BaseModel):
    client_id: str
    client_secret: str = ""
    issuer: str = ""


class VerifyProviderPayload(BaseModel):
    provider: str


class PresetPayload(BaseModel):
    provider: str


class McpServerUpdatePayload(BaseModel):
    enabled: bool | None = None
    allow_writes: bool | None = None
    require_token: bool | None = None
    rotate_token: bool = False


class McpClientPayload(BaseModel):
    server_id: str | None = None
    name: str
    transport: str = "stdio"
    command: str = ""
    args: list[str] = []
    url: str = ""
    enabled: bool = True


class PreferencesPayload(BaseModel):
    allow_extraction_fallback: bool | None = None
    lexical_only: bool | None = None
    weekly_budget_usd: Optional[float] = None
    checkin_enabled: Optional[bool] = None
    morning_checkin_hour: Optional[int] = None
    evening_checkin_hour: Optional[int] = None
    active_persona: Optional[str] = None


class PersonaSelectPayload(BaseModel):
    id: str


class RealtimeSettingsPayload(BaseModel):
    model: str = openai_api.DEFAULT_REALTIME_MODEL
    voice: str = openai_api.DEFAULT_VOICE
    vad_eagerness: str = "low"
    noise_reduction: str = "far_field"


class RealtimeToolPayload(BaseModel):
    name: str
    arguments: str = "{}"


class RealtimeTurnPayload(BaseModel):
    role: str
    content: str


class MemoryActionPayload(BaseModel):
    revision: int | None = None
    subject: str = "friend"
    key: str
    reason: str = ""


class TodoCreatePayload(BaseModel):
    content: str
    importance: str = "normal"
    due_at: Optional[str] = None


class TodoStatusPayload(BaseModel):
    status: str


class HabitCreatePayload(BaseModel):
    name: str
    kind: str = "boolean"
    unit: Optional[str] = None
    category: Optional[str] = None
    priority: Optional[str] = None
    schedule_kind: str = "daily"


class HabitCheckinPayload(BaseModel):
    value_number: Optional[float] = None
    value_note: Optional[str] = None


class ReminderCreatePayload(BaseModel):
    title: str
    occurs_at: str


class ReminderStatusPayload(BaseModel):
    status: str


# --- Core routes -------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
def index():
    if STATIC_INDEX.exists():
        return HTMLResponse(STATIC_INDEX.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>MayaKeeps</h1><p>UI bundle missing.</p>")


@app.get("/widget", response_class=HTMLResponse)
def widget_index():
    if STATIC_WIDGET.exists():
        return HTMLResponse(STATIC_WIDGET.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>MayaKeeps Widget</h1><p>Widget UI bundle missing.</p>")


@app.get("/health")
def health():
    st = chatgpt.settings()
    return {
        "status": "ok",
        "app": "mayakeeps",
        "memory_engine": "citemem",
        "configured": st.get("configured", False),
        "chat_provider": st.get("chat_provider"),
    }


@app.get("/session")
def get_session():
    conn = db.get_conn()
    try:
        sid = _ensure_session(conn)
        msgs = [dict(r) for r in db.get_session_messages(conn, sid)]
        return {"session_id": sid, "messages": msgs}
    finally:
        conn.close()


@app.post("/end")
def end_current_session():
    global _active_session_id
    conn = db.get_conn()
    try:
        with _state_lock:
            old_id = _active_session_id
            _active_session_id = db.start_session(conn)
            new_id = _active_session_id
        if old_id is not None:
            _enqueue_close(old_id)
        return {"closed_session_id": old_id, "session_id": new_id}
    finally:
        conn.close()


class PrivateChat(BaseModel):
    message: str
    history: list[dict[str, str]] = []


@app.post("/chat/private")
def private_chat(payload: PrivateChat):
    """Stateless text-only conversation. No journal, retrieval, tools or transcript logging."""
    if not payload.message.strip():
        return JSONResponse({"error": "Message cannot be empty."}, status_code=400)
    messages = [{"role": "system", "content": memory.load_persona() +
                 "\nPrivate chat. No memory, journal or tools are available. Do not claim to save anything."}]
    messages.extend({"role": m["role"], "content": m["content"]} for m in payload.history[-24:]
                    if m.get("role") in ("user", "assistant") and m.get("content"))
    messages.append({"role": "user", "content": payload.message})

    def generate():
        try:
            for token in providers.chat_stream(messages):
                yield _sse("token", {"text": token})
            yield _sse("done", {"private": True})
        except Exception:
            yield _sse("error", {"error": "Private reply failed. Check your provider connection."})

    return StreamingResponse(generate(), media_type="text/event-stream", headers={"Cache-Control": "no-store"})


@app.post("/chat")
def chat_endpoint(payload: ChatPayload):
    text = (payload.message or "").strip()
    if not text:
        return JSONResponse({"error": "Message cannot be empty."}, status_code=400)
    selected = chatgpt.settings()
    if not selected.get("configured"):
        return JSONResponse(
            {"error": "Choose a provider in Settings first."},
            status_code=400,
        )

    conn = db.get_conn()
    try:
        sid = _ensure_session(conn)
        att_rows = (
            attachments.validate_ids(conn, payload.attachments, sid, payload.client)
            if payload.attachments
            else []
        )
        ctx = memory.gather(conn, sid, text)
        chat_messages = memory.build_chat_messages(ctx, text)
        user_msg_id, user_ts = db.add_message(conn, sid, "user", text)
        if att_rows:
            attachments.bind(conn, att_rows, user_msg_id)
        notices: list[str] = []
        chat_messages = attachments.augment(conn, chat_messages, sid, payload.client, notices=notices)
        if config.TOOLS_ENABLED and selected["chat_provider"] in ("chatgpt", "openai", "gemini"):
            source = agent.run(
                chat_messages, selected["chat_model"], owner=json.dumps([sid, payload.client]),
                provider=selected["chat_provider"], user_message_id=user_msg_id,
            )
        else:
            source = search.stream_with_search(chat_messages, providers.chat_stream)
        stream = usage.bind_stream(source, conn, sid, "conversation")
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)
    finally:
        conn.close()

    # A journal entry stands on its own, even if the provider fails or asks for approval.
    _ingest_turn(user_msg_id, "user", text, user_ts)
    return _stream_reply(stream, sid, user_msg_id, notices, multimodal.has_images(chat_messages))


def _ingest_turn(message_id, role, text, timestamp):
    try:
        citemem_store.ingest_message(message_id, role, text, timestamp)
        background_worker.nudge()
    except Exception as exc:
        print(f"(citemem ingest warning: {exc})", file=sys.stderr)


def _stream_reply(stream, sid, user_msg_id, notices=(), has_images=False):
    def _generate():
        chunks: list[str] = []
        parked = False
        try:
            if notices:
                yield _sse("notice", {"messages": notices})
            for kind, value in stream:
                if kind == "approval":
                    parked = True
                    yield _sse("approval", value)
                elif kind in ("tool", "searching"):
                    name = f"search: {value}" if kind == "searching" else value
                    yield _sse("tool", {"name": name})
                else:
                    chunks.append(value)
                    yield _sse("token", {"text": value})

            reply = "".join(chunks).strip()
            if reply:
                # StreamingResponse may advance each yield on a different worker.
                with closing(db.get_conn()) as conn:
                    mid, ts = db.add_message(conn, sid, "assistant", reply, in_reply_to=user_msg_id)
                _ingest_turn(mid, "assistant", reply, ts)
            yield _sse("done", {"session_id": sid, "approval_pending": parked, "message_id": user_msg_id})
        except Exception as exc:
            yield _sse("error", {"error": multimodal.VISION_ERROR if has_images else str(exc)})
        finally:
            stream.close()

    return StreamingResponse(_generate(), media_type="text/event-stream")


@app.post("/approvals/{approval_id}")
def resolve_approval(approval_id: str, payload: ApprovalPayload):
    with closing(db.get_conn()) as conn:
        sid = _ensure_session(conn)
        try:
            pending = approvals.take(approval_id, json.dumps([sid, payload.client]))
        except approvals.ApprovalError as exc:
            return JSONResponse({"error": str(exc)}, status_code=404)
        stream = usage.bind_stream(agent.resume(pending, payload.approve), conn, sid, "conversation")
    return _stream_reply(stream, sid, pending.state["user_message_id"])


# --- Attachments -------------------------------------------------------------

@app.post("/attachments")
async def upload_attachment(request: Request, name: str = "upload", client: str = "web"):
    data = await request.body()
    conn = db.get_conn()
    try:
        sid = _ensure_session(conn)
        meta = attachments.store(conn, sid, client, name, data)
        return meta
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        conn.close()


@app.get("/attachments/{attachment_id}")
def get_attachment(attachment_id: str):
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT * FROM attachments WHERE id = ?", (attachment_id,)).fetchone()
        if not row:
            return JSONResponse({"error": "Not found"}, status_code=404)
        is_image = row["media_type"].startswith("image/")
        return Response(
            row["data"] if is_image else row["text"],
            media_type=row["media_type"] if is_image else "text/plain; charset=utf-8",
        )
    finally:
        conn.close()


# --- CiteMem Memory Inspector routes -----------------------------------------

@app.get("/memory/status")
def api_memory_status():
    return citemem_store.memory_status()


@app.get("/memory/list")
def api_memory_list(subject: Optional[str] = None, include_refuted: bool = False):
    return {"records": citemem_store.list_memories(subject=subject or None, include_refuted=include_refuted)}


class ProfileNote(BaseModel):
    text: str
    revision: int


@app.put("/memory/profile")
def edit_profile(payload: ProfileNote):
    try:
        return {"record": citemem_store.save_profile_note(payload.text, payload.revision)}
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/memory/history")
def api_memory_history(subject: str, key: str):
    return {"subject": subject, "key": key, "history": citemem_store.memory_history(subject, key)}


@app.post("/memory/verify")
def api_memory_verify(payload: MemoryActionPayload):
    try:
        rec = citemem_store.verify_memory(payload.subject, payload.key, reason=payload.reason or "Confirmed by user")
        return {"record": rec, "status": citemem_store.memory_status()}
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/memory/refute")
def api_memory_refute(payload: MemoryActionPayload):
    try:
        rec = citemem_store.refute_memory(
            payload.subject,
            payload.key,
            reason=payload.reason or "Marked as forgotten by user",
            expected_revision=payload.revision,
        )
        return {"record": rec, "status": citemem_store.memory_status()}
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/memory/sync")
def api_memory_sync():
    try:
        res = citemem_store.process_pending_once()
        return {"result": res, "status": citemem_store.memory_status()}
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/memory/upload")
async def api_memory_upload(
    request: Request,
    name: str = "document.txt",
    subject: str = "friend",
    sync: bool = True,
):
    data = await request.body()
    try:
        clean_name, media_type, text, _ = attachments.parse(name, data)
        if media_type.startswith("image/") or not text.strip():
            return JSONResponse(
                {"error": "Memory file upload requires a text-extractable document (PDF, DOCX, TXT, MD, CSV, or JSON)."},
                status_code=400,
            )
        ingested = citemem_store.ingest_document(clean_name, text, subject=subject)
        sync_res = None
        sync_error = None
        if sync:
            try:
                sync_res = citemem_store.process_pending_once()
            except Exception as exc:
                sync_error = str(exc)
                background_worker.nudge()
        else:
            background_worker.nudge()
        return {
            "upload": ingested,
            "sync": sync_res,
            "sync_error": sync_error,
            "status": citemem_store.memory_status(),
        }
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


# --- Models & Onboarding routes ----------------------------------------------

def _model_result(fn):
    try:
        return fn()
    except (chatgpt.ChatGPTError, openai_api.OpenAIError, gemini.GeminiError, providers.LocalProviderUnavailable) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/models/status")
def model_status():
    return _model_result(chatgpt.status)


@app.post("/models/chatgpt/login")
def model_chatgpt_login(request: Request):
    if not _is_loopback(request):
        return JSONResponse(
            {"error": "Open MayaKeeps on http://127.0.0.1:8765 on your computer to sign in with ChatGPT."},
            status_code=403,
        )
    return _model_result(lambda: {"url": chatgpt.begin_login()})


@app.get("/models/chatgpt/catalog")
def model_chatgpt_catalog():
    return _model_result(lambda: {"models": chatgpt.available_models()})


@app.post("/models/chatgpt/disconnect")
def model_chatgpt_disconnect():
    def _do():
        chatgpt.disconnect()
        return chatgpt.status()

    return _model_result(_do)


@app.post("/models/openai/key")
def model_openai_key(payload: KeyPayload, request: Request):
    if not _is_loopback(request):
        return JSONResponse(
            {"error": "Open MayaKeeps on http://127.0.0.1:8765 on your computer to save an API key."},
            status_code=403,
        )

    def _do():
        openai_api.save_key(payload.api_key)
        return chatgpt.status()

    return _model_result(_do)


@app.get("/models/openai/catalog")
def model_openai_catalog():
    return _model_result(lambda: {"models": openai_api.available_models()})


@app.post("/models/openai/disconnect")
def model_openai_disconnect():
    def _do():
        openai_api.clear_key()
        if not openai_api.has_key():
            chatgpt.reset_provider("openai")
        return chatgpt.status()

    return _model_result(_do)


@app.post("/models/openai/realtime")
def model_openai_realtime(payload: RealtimeSettingsPayload):
    def _do():
        openai_api.save_realtime_settings(payload.model_dump())
        return chatgpt.status()

    return _model_result(_do)


@app.post("/models/{provider}/credential/{mode}")
def change_credential(provider: str, mode: str, request: Request, remove: bool = False):
    if not _is_loopback(request):
        return JSONResponse({"error": "Manage credentials on localhost."}, status_code=403)
    module = {"gemini": gemini}.get(provider)
    if not module or mode not in ("api_key", "oauth"):
        return JSONResponse({"error": "Unknown credential."}, status_code=400)

    def change():
        if remove:
            if mode == "oauth":
                module.disconnect_oauth()
            else:
                module.clear_key()
            if not module.status()["connected"]:
                chatgpt.reset_provider(provider)
        else:
            module._fetch_models(module.oauth_headers() if mode == "oauth" else {"x-goog-api-key": module.api_key()})
            provider_auth.select(module.state_dir(), mode)
        return module.status()

    return _model_result(change)


@app.post("/models/gemini/key")
def model_gemini_key(payload: KeyPayload, request: Request):
    if not _is_loopback(request):
        return JSONResponse(
            {"error": "Open MayaKeeps on http://127.0.0.1:8765 on your computer to save an API key."},
            status_code=403,
        )

    def _do():
        gemini.save_key(payload.api_key)
        return chatgpt.status()

    return _model_result(_do)


@app.get("/models/gemini/catalog")
def model_gemini_catalog():
    return _model_result(lambda: {"models": gemini.available_models()})


@app.post("/models/gemini/disconnect")
def model_gemini_disconnect():
    def _do():
        gemini.clear_key()
        gemini.disconnect_oauth()
        provider_auth.forget_selection(gemini.state_dir())
        if not gemini.status()["connected"]:
            chatgpt.reset_provider("gemini")
        return chatgpt.status()

    return _model_result(_do)


@app.post("/models/gemini/login")
def model_gemini_login(request: Request, source: str = "browser"):
    if not _is_loopback(request):
        return JSONResponse(
            {"error": "Open MayaKeeps on http://127.0.0.1:8765 on your computer to sign in with Google."},
            status_code=403,
        )
    return _model_result(lambda: gemini.begin_login(source))


@app.post("/models/gemini/oauth-config")
def model_gemini_oauth_config(payload: OAuthConfigPayload, request: Request):
    if not _is_loopback(request):
        return JSONResponse(
            {"error": "Open MayaKeeps on http://127.0.0.1:8765 on your computer to configure Google sign-in."},
            status_code=403,
        )
    return _model_result(lambda: gemini.save_oauth_config(payload.client_id, payload.client_secret))


@app.get("/models/local/catalog")
def model_local_catalog():
    return _model_result(lambda: {"models": providers.local_available_models()})


@app.post("/models/verify")
def model_verify(payload: VerifyProviderPayload):
    return providers.verify_provider(payload.provider)


@app.post("/models/preset")
def model_preset(payload: PresetPayload):
    return _model_result(lambda: companion.apply_best_value_preset(payload.provider))


# ---------- Bidirectional MCP (Model Context Protocol) Bridge ----------


@app.post("/mcp")
async def mcp_http_endpoint(request: Request):
    """Streamable HTTP MCP JSON-RPC 2.0 endpoint (loopback-only + bearer token auth)."""
    if not _is_loopback(request):
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32000, "message": "MCP endpoint is loopback-only."}},
            status_code=403,
        )
    auth_hdr = request.headers.get("authorization") or ""
    if not mcp_bridge.verify_http_auth(auth_hdr):
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32001, "message": "Missing or invalid MCP token."}},
            status_code=401,
        )
    raw_body = await request.body()
    if len(raw_body) > mcp_bridge.MAX_MCP_REQUEST_BYTES:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "MCP request body exceeds 512 KB limit."}},
            status_code=413,
        )
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception:
        return JSONResponse(
            {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Invalid JSON body."}},
            status_code=400,
        )
    reply = mcp_bridge.handle_jsonrpc(payload, token=auth_hdr.strip()[7:].strip())
    if reply is None:
        return JSONResponse({"ok": True}, status_code=202)
    return JSONResponse(reply)


class GrantPayload(BaseModel):
    scopes: list[str]


@app.post("/api/mcp/grants/{client}")
def grant_integration(client: str, payload: GrantPayload, request: Request):
    if not _is_loopback(request):
        return JSONResponse({"error": "Manage access on localhost."}, status_code=403)
    try:
        token = mcp_bridge.grant_access(client, payload.scopes)
    except mcp_bridge.McpError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"token": token}, headers={"Cache-Control": "no-store"})


@app.post("/api/mcp/server/token")
def api_mcp_server_reveal_token(request: Request):
    if not _is_loopback(request):
        return JSONResponse({"error": "MCP token can only be revealed on localhost."}, status_code=403)
    tok = mcp_bridge.reveal_server_token()
    if not tok:
        return JSONResponse({"error": "MCP Bearer token authentication is not enabled."}, status_code=400)
    return {"auth_token": tok}


@app.get("/api/mcp/status")
def api_mcp_status(request: Request):
    base = str(request.base_url).rstrip("/")
    return mcp_bridge.status(base_url=base)


@app.patch("/api/mcp/server")
def api_mcp_server_update(payload: McpServerUpdatePayload, request: Request):
    if not _is_loopback(request):
        return JSONResponse({"error": "MCP settings can only be changed on localhost."}, status_code=403)
    mcp_bridge.update_server_settings(
        enabled=payload.enabled,
        allow_writes=payload.allow_writes,
        require_token=payload.require_token,
        rotate_token=payload.rotate_token,
    )
    return mcp_bridge.status(base_url=str(request.base_url).rstrip("/"))


@app.post("/api/mcp/clients")
def api_mcp_client_save(payload: McpClientPayload, request: Request):
    if not _is_loopback(request):
        return JSONResponse({"error": "MCP servers can only be configured on localhost."}, status_code=403)
    try:
        entry = mcp_bridge.save_client(
            server_id=payload.server_id,
            name=payload.name,
            transport=payload.transport,
            command=payload.command,
            args=payload.args,
            url=payload.url,
            enabled=payload.enabled,
        )
        return {"client": entry, "status": mcp_bridge.status(base_url=str(request.base_url).rstrip("/"))}
    except mcp_bridge.McpError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.delete("/api/mcp/clients/{server_id}")
def api_mcp_client_delete(server_id: str, request: Request):
    if not _is_loopback(request):
        return JSONResponse({"error": "MCP servers can only be removed on localhost."}, status_code=403)
    mcp_bridge.delete_client(server_id)
    return {"ok": True, "status": mcp_bridge.status(base_url=str(request.base_url).rstrip("/"))}


@app.post("/api/mcp/clients/{server_id}/discover")
def api_mcp_client_discover(server_id: str, request: Request):
    if not _is_loopback(request):
        return JSONResponse({"error": "MCP discovery can only be run on localhost."}, status_code=403)
    try:
        srv = mcp_bridge.discover_client_tools(server_id)
        return {"client": srv, "status": mcp_bridge.status(base_url=str(request.base_url).rstrip("/"))}
    except mcp_bridge.McpError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


try:
    mcp_bridge.sync_external_tools()
except Exception:
    pass


@app.post("/models/select")
def model_select(payload: ModelSelectionPayload):
    def _do():
        chatgpt.save_settings(payload.model_dump())
        return chatgpt.status()

    return _model_result(_do)


# --- OpenAI Realtime Voice ("Dots") ------------------------------------------

def _realtime_readonly_tools() -> list[dict]:
    if not config.TOOLS_ENABLED:
        return []
    return [
        {
            "type": "function",
            "name": t.name,
            "description": t.description,
            "parameters": t.parameters,
        }
        for t in tools.REGISTRY.values()
        if not t.needs_approval
    ]


@app.post("/realtime/session")
def realtime_session():
    conn = db.get_conn()
    try:
        sid = _ensure_session(conn)
        ctx = memory.gather(conn, sid, "")
        instructions = (
            memory.build_system_prompt(ctx)
            + "\n\n## Live Voice Conversation\n"
            "You are speaking aloud in a live voice conversation. Keep replies natural, warm, "
            "and conversational — concise sentences, no markdown formatting or bullet points."
        )
        data = openai_api.create_realtime_session(instructions, tools_list=_realtime_readonly_tools())
        return data
    except openai_api.OpenAIError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        conn.close()


@app.post("/realtime/tool")
def realtime_tool(payload: RealtimeToolPayload):
    tool = tools.REGISTRY.get(payload.name)
    if not config.TOOLS_ENABLED or not tool or tool.needs_approval:
        return JSONResponse({"error": "Only read-only tools are available during voice calls."}, status_code=403)
    try:
        args = tools.validate(payload.name, payload.arguments)
        result = tools.execute(payload.name, args)
        if len(result) > 6000:
            result = result[:6000] + "\n...[truncated for voice]"
        return {"output": result}
    except Exception as exc:
        return {"output": f"ERROR: {exc}"}


@app.post("/realtime/turn")
def realtime_turn(payload: RealtimeTurnPayload):
    if payload.role not in ("user", "assistant") or not payload.content.strip():
        return JSONResponse({"error": "Invalid voice turn"}, status_code=400)
    conn = db.get_conn()
    try:
        sid = _ensure_session(conn)
        mid, ts = db.add_message(conn, sid, payload.role, payload.content.strip())
        _ingest_turn(mid, payload.role, payload.content.strip(), ts)
        return {"message_id": mid, "session_id": sid}
    finally:
        conn.close()


# --- Todos, Habits, Reminders & Usage ----------------------------------------

@app.get("/todos")
def api_todos():
    conn = db.get_conn()
    try:
        return {
            "open": [dict(r) for r in db.get_open_todos(conn, "user")],
            "recent": [dict(r) for r in db.get_recent_closed_todos(conn)],
        }
    finally:
        conn.close()


@app.post("/todos")
def api_todo_add(payload: TodoCreatePayload):
    conn = db.get_conn()
    try:
        tid = db.add_todo(conn, payload.content, importance=payload.importance, due_at=payload.due_at)
        return {"id": tid}
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        conn.close()


@app.post("/todos/{todo_id}/status")
def api_todo_status(todo_id: int, payload: TodoStatusPayload):
    conn = db.get_conn()
    try:
        ok = db.update_todo_status(conn, todo_id, payload.status)
        return {"ok": ok}
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        conn.close()


@app.get("/habits")
def api_habits():
    conn = db.get_conn()
    try:
        rows = db.get_active_habits(conn)
        out = []
        for h in rows:
            checkins = [dict(c) for c in db.get_recent_checkins(conn, h["id"], limit=7)]
            out.append({**dict(h), "recent_checkins": checkins, "streak": companion.habit_streak(conn, int(h["id"]))})
        return {"habits": out}
    finally:
        conn.close()


@app.post("/habits")
def api_habit_add(payload: HabitCreatePayload):
    conn = db.get_conn()
    try:
        hid = db.add_habit(
            conn,
            payload.name,
            kind=payload.kind,
            unit=payload.unit,
            category=payload.category,
            priority=payload.priority,
            schedule_kind=payload.schedule_kind,
        )
        return {"id": hid}
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        conn.close()


@app.post("/habits/{habit_id}/checkin")
def api_habit_checkin(habit_id: int, payload: HabitCheckinPayload):
    conn = db.get_conn()
    try:
        cid = db.record_habit_checkin(
            conn, habit_id, value_number=payload.value_number, value_note=payload.value_note
        )
        return {"id": cid}
    finally:
        conn.close()


@app.delete("/habits/{habit_id}")
def api_habit_delete(habit_id: int):
    conn = db.get_conn()
    try:
        return {"ok": db.deactivate_habit(conn, habit_id)}
    finally:
        conn.close()


@app.get("/reminders")
def api_reminders():
    conn = db.get_conn()
    try:
        return db.list_reminders(conn)
    finally:
        conn.close()


@app.post("/reminders")
def api_reminder_add(payload: ReminderCreatePayload):
    conn = db.get_conn()
    try:
        parsed = timeparse.parse(payload.occurs_at)
        if parsed is None:
            raise ValueError("Enter a valid reminder date and time, including an offset if ambiguous.")
        occurs = parsed.isoformat()
        rid = db.add_reminder(conn, payload.title, occurs)
        return {"id": rid, "occurs_at": occurs}
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        conn.close()


@app.post("/reminders/{reminder_id}/status")
def api_reminder_status(reminder_id: int, payload: ReminderStatusPayload):
    conn = db.get_conn()
    try:
        ok = db.update_reminder_status(conn, reminder_id, payload.status)
        return {"ok": ok}
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    finally:
        conn.close()


@app.get("/usage")
def api_usage():
    conn = db.get_conn()
    try:
        sid = _ensure_session(conn)
        rep = usage.report(conn, sid)
        prefs = companion.get_preferences()
        week_cost = rep["week"]["totals"].get("estimated_cost_usd") or 0.0
        budget = prefs.get("weekly_budget_usd")
        rep["budget"] = {
            "weekly_budget_usd": budget,
            "week_cost_usd": week_cost,
            "ratio": round(week_cost / budget, 3) if (budget and budget > 0) else 0.0,
            "near_budget": bool(budget and budget > 0 and week_cost >= 0.8 * budget),
            "over_budget": bool(budget and budget > 0 and week_cost >= budget),
        }
        rep["preferences"] = prefs
        return rep
    finally:
        conn.close()


@app.get("/preferences")
def api_get_preferences():
    return companion.get_preferences()


@app.patch("/preferences")
def api_patch_preferences(payload: PreferencesPayload):
    try:
        return companion.save_preferences(payload.model_dump(exclude_unset=True))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/search")
def api_search(q: str = "", limit: int = 20):
    conn = db.get_conn()
    try:
        return companion.search_all(conn, q, limit=min(max(limit, 1), 50))
    finally:
        conn.close()


@app.get("/export/backup")
def api_export_backup():
    conn = db.get_conn()
    try:
        data, filename = companion.build_backup_zip(conn)
        return Response(
            content=data,
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )
    finally:
        conn.close()


@app.get("/widget/ambient")
def api_widget_ambient():
    conn = db.get_conn()
    try:
        sid = _ensure_session(conn)
        return companion.widget_ambient_state(conn, sid)
    finally:
        conn.close()


@app.get("/personas")
def api_list_personas():
    return companion.list_personas()


@app.post("/personas/select")
def api_select_persona(payload: PersonaSelectPayload):
    try:
        return companion.select_persona(payload.id)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/digest/weekly")
def api_weekly_digest():
    conn = db.get_conn()
    try:
        return companion.weekly_digest(conn)
    finally:
        conn.close()


@app.get("/system/commands")
def api_system_commands(os_name: Optional[str] = None):
    return companion.os_command_suggestions(os_name)


def serve() -> None:
    token = config.WEB_AUTH_TOKEN
    default_host = "0.0.0.0" if token else "127.0.0.1"
    host = os.environ.get("MAYAKEEPS_HOST", default_host)
    port = int(os.environ.get("MAYAKEEPS_PORT", "8765"))
    if not token and host not in ("127.0.0.1", "localhost", "::1"):
        print(
            "Refusing to bind non-loopback host without MAYAKEEPS_WEB_TOKEN set.",
            file=sys.stderr,
        )
        sys.exit(1)
    print(f"MayaKeeps running at http://{host}:{port}  (CiteMem memory + Keepsake Scrapbook)")
    uvicorn.run(app, host=host, port=port)
