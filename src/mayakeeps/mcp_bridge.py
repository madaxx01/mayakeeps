"""Bidirectional Model Context Protocol (MCP) Server & Client for MayaKeeps.

1. MCP Server: Exposes MayaKeeps CiteMem memories, profiles, tasks/habits/reminders,
   and journal summaries to external agent apps (Claude Desktop, Claude Code, Cursor,
   VS Code / GitHub Copilot, Windsurf, Codex, Gemini CLI) via stdio (`mayakeeps-mcp`)
   or loopback Streamable HTTP (`POST /mcp`). Disabled by default; write tools can
   be enabled explicitly in Settings.

2. MCP Client: Connects MayaKeeps to external MCP servers (stdio or HTTP), discovers
   their tools, and registers them into `tools.REGISTRY` with `needs_approval=True`
   so Maya can control external agent apps & tools safely through the approval gate.
"""
from __future__ import annotations

from functools import wraps
import hashlib
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from . import citemem_store, config, db, secret_store

MCP_PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "mayakeeps", "version": "0.1.0"}
_ID_SAFE = re.compile(r"[^a-z0-9_]+")
_SECRET_ENV = re.compile(r"TOKEN|SECRET|PASSWORD|PASSWD|API_KEY|_KEY$|CREDENTIAL", re.I)
_BLOCKED_SHELL_BINS = {
    "sh", "bash", "zsh", "fish", "dash", "csh", "tcsh", "ksh",
    "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe",
    "wscript", "wscript.exe", "cscript", "cscript.exe",
}
MAX_MCP_REQUEST_BYTES = 512 * 1024
MAX_MCP_RESPONSE_BYTES = 2 * 1024 * 1024
_lock = threading.Lock()


class McpError(RuntimeError):
    """Safe user-facing MCP error."""


def _state_path() -> Path:
    override = os.environ.get("MAYAKEEPS_MCP_CONFIG")
    if override:
        return Path(override)
    return config.state_root() / "mcp.json"


MAX_AUDIT_ENTRIES = 50

MCP_CLIENT_PRESETS: list[dict[str, Any]] = [
    {
        "id": "filesystem",
        "name": "Filesystem",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "."],
        "desc": "Read/search files in a local folder",
    },
    {
        "id": "github",
        "name": "GitHub",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-github"],
        "desc": "Issues, PRs, and repositories on GitHub",
    },
    {
        "id": "fetch",
        "name": "Web Fetch",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-fetch"],
        "desc": "Fetch and convert web pages to Markdown",
    },
    {
        "id": "notion",
        "name": "Notion",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "@notionhq/notion-mcp-server"],
        "desc": "Search and update Notion pages & databases",
    },
    {
        "id": "obsidian",
        "name": "Obsidian",
        "transport": "stdio",
        "command": "npx",
        "args": ["-y", "mcp-obsidian"],
        "desc": "Read and search local Obsidian vault notes",
    },
]


def _default_config() -> dict[str, Any]:
    return {
        "server": {
            "enabled": False,
            "allow_writes": False,
            "require_token": True,
        },
        "clients": [],
        "audit_log": [],
    }


def _token_dir() -> Path:
    return _state_path().parent


def _read_stored_token() -> str:
    root = _token_dir()
    try:
        if (root / "mcp_token.bin").exists():
            with secret_store.locked(root):
                return str(secret_store.read_json(root, "mcp_token.bin", protected=True).get("token") or "").strip()
    except (secret_store.SecretStoreError, OSError):
        pass
    return ""


def _write_stored_token(token: str) -> None:
    root = _token_dir()
    root.mkdir(parents=True, exist_ok=True)
    with secret_store.locked(root):
        secret_store.write_json(root, "mcp_token.bin", {"token": token}, protected=True)


def load_config() -> dict[str, Any]:
    path = _state_path()
    with _lock:
        if not path.exists():
            return _default_config()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return _default_config()
    cfg = _default_config()
    if isinstance(raw, dict):
        srv = raw.get("server")
        if isinstance(srv, dict):
            cfg["server"]["enabled"] = bool(srv.get("enabled", False))
            cfg["server"]["allow_writes"] = bool(srv.get("allow_writes", False))
            # Migrate any legacy plaintext auth_token out of mcp.json into encrypted secret_store
            legacy_tok = str(srv.get("auth_token") or "").strip()
            if legacy_tok and not _read_stored_token():
                _write_stored_token(legacy_tok)
        clients = raw.get("clients")
        if isinstance(clients, list):
            cfg["clients"] = [c for c in clients if isinstance(c, dict) and c.get("id")]
        audit = raw.get("audit_log")
        if isinstance(audit, list):
            cfg["audit_log"] = [a for a in audit if isinstance(a, dict)][-MAX_AUDIT_ENTRIES:]
    return cfg


def save_config(cfg: dict[str, Any]) -> dict[str, Any]:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    clean_cfg = {
        "server": {
            "enabled": bool(cfg.get("server", {}).get("enabled", False)),
            "allow_writes": bool(cfg.get("server", {}).get("allow_writes", False)),
            "require_token": True,
        },
        "clients": cfg.get("clients", []),
        "audit_log": (cfg.get("audit_log") or [])[-MAX_AUDIT_ENTRIES:],
    }
    with _lock:
        secret_store.write_json(path.parent, path.name, clean_cfg)
    return clean_cfg


def _active_mcp_token(cfg: dict[str, Any] | None = None) -> str:
    env_tok = (os.environ.get("MAYAKEEPS_MCP_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    return _read_stored_token()


def reveal_server_token() -> str:
    """Explicitly return the active MCP bearer token for local Copy Token actions."""
    return _active_mcp_token()


INTEGRATIONS = ("cursor", "antigravity", "claude", "vscode")
SCOPES = ("tasks", "memory", "journal", "writes")


def grants() -> dict:
    root = _token_dir()
    with secret_store.locked(root):
        return secret_store.read_json(root, "mcp_grants.json")


def grant_access(app: str, scopes: list[str]) -> str:
    """Issue one revocable capability per client. Only persist its digest."""
    if app not in INTEGRATIONS or not set(scopes).issubset(SCOPES):
        raise McpError("Unknown client or permission.")
    token = ""
    root = _token_dir()
    with secret_store.locked(root):
        data = secret_store.read_json(root, "mcp_grants.json")
        if scopes:
            token = "mk_app_" + secrets.token_urlsafe(32)
            data[app] = {"digest": hashlib.sha256(token.encode()).hexdigest(), "scopes": sorted(set(scopes))}
        else:
            data.pop(app, None)
        secret_store.write_json(root, "mcp_grants.json", data)
    return token


def authenticate(token: str) -> tuple[str, set[str]] | None:
    tok = (token or "").strip()
    if not tok:
        return None
    if tok.startswith("mk_app_"):
        digest = hashlib.sha256(tok.encode()).hexdigest()
        for app, grant in grants().items():
            if hmac.compare_digest(grant["digest"], digest):
                return app, set(grant["scopes"])
        return None
    active = _active_mcp_token()
    if active and hmac.compare_digest(tok.encode(), active.encode()):
        return "manual", {"tasks", "memory", "writes"}
    return None


def verify_http_auth(auth_header: str | None) -> bool:
    raw = (auth_header or "").strip()
    return raw.lower().startswith("bearer ") and authenticate(raw[7:].strip()) is not None


def _serialized(fn):
    @wraps(fn)
    def guarded(*args, **kwargs):
        with secret_store.locked(_token_dir() / "mcp-lock"):
            return fn(*args, **kwargs)
    return guarded


@_serialized
def _record_audit(direction: str, server: str, tool: str, ok: bool, summary: str = "") -> None:
    try:
        cfg = load_config()
        entry = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
            "direction": direction,
            "server": server[:60],
            "tool": tool[:80],
            "ok": bool(ok),
            "summary": summary[:160],
        }
        cfg["audit_log"] = (cfg.get("audit_log") or [])[-(MAX_AUDIT_ENTRIES - 1):] + [entry]
        save_config(cfg)
    except Exception:
        pass


@_serialized
def update_server_settings(
    *,
    enabled: bool | None = None,
    allow_writes: bool | None = None,
    require_token: bool | None = None,
    rotate_token: bool = False,
) -> dict[str, Any]:
    cfg = load_config()
    if enabled is not None:
        cfg["server"]["enabled"] = bool(enabled)
    if allow_writes is not None:
        cfg["server"]["allow_writes"] = bool(allow_writes)
    if rotate_token or ((cfg["server"]["enabled"] or require_token) and not _active_mcp_token()):
        _write_stored_token("mk_mcp_" + secrets.token_urlsafe(24))
    save_config(cfg)
    return cfg["server"]


def _slug(text: str) -> str:
    cleaned = _ID_SAFE.sub("_", (text or "").strip().lower()).strip("_")
    return cleaned[:32] or "server"


def _sanitize_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    clean = {k: v for k, v in os.environ.items() if not _SECRET_ENV.search(k)}
    if extra:
        for k, v in extra.items():
            if isinstance(k, str) and isinstance(v, str) and k.strip():
                clean[k.strip()] = v
    return clean


# =============================================================================
# Part A: MayaKeeps as an MCP Server
# =============================================================================

def _server_tool_definitions(allow_writes: bool) -> list[dict[str, Any]]:
    tools_list: list[dict[str, Any]] = [
        {
            "name": "mayakeeps_search_memories",
            "description": "Search active quote-backed CiteMem memories in MayaKeeps.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query (leave empty for latest memories)."},
                    "limit": {"type": "integer", "description": "Max items to return (default 10, max 30)."},
                },
            },
        },
        {
            "name": "mayakeeps_get_profile",
            "description": "Read the synthesized CiteMem profile for 'friend' (user) or 'maya'.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "subject": {"type": "string", "description": "'friend' or 'maya' (default 'friend')."},
                },
            },
        },
        {
            "name": "mayakeeps_list_tasks",
            "description": "List MayaKeeps todos, active habits, and pending reminders.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "include_done": {"type": "boolean", "description": "Include completed todos (default false)."},
                },
            },
        },
        {
            "name": "mayakeeps_recent_journal",
            "description": "List recent user journal messages stored in MayaKeeps.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Max messages to return (default 10, max 30)."},
                },
            },
        },
    ]

    if allow_writes:
        tools_list.extend(
            [
                {
                    "name": "mayakeeps_add_todo",
                    "description": "Create a new todo item in MayaKeeps.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "content": {"type": "string", "description": "Todo description."},
                            "importance": {"type": "string", "description": "'low', 'normal', or 'high'."},
                        },
                        "required": ["content"],
                    },
                },
                {
                    "name": "mayakeeps_add_habit",
                    "description": "Create a new habit in MayaKeeps.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string", "description": "Habit name."},
                            "schedule_kind": {"type": "string", "description": "'daily' or 'weekly'."},
                        },
                        "required": ["name"],
                    },
                },
                {
                    "name": "mayakeeps_add_reminder",
                    "description": "Create a new reminder in MayaKeeps.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "Reminder title."},
                            "occurs_at_label": {"type": "string", "description": "When (e.g. 'Tomorrow 9:00 AM')."},
                        },
                        "required": ["title"],
                    },
                },
                {
                    "name": "mayakeeps_log_note",
                    "description": "Save a quick note into MayaKeeps' active journal session.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "description": "Note text to log."},
                        },
                        "required": ["text"],
                    },
                },
            ]
        )
    return tools_list


def _call_server_tool(name: str, args: dict[str, Any], allow_writes: bool) -> str:
    if name == "mayakeeps_search_memories":
        query = str(args.get("query") or "").strip().lower()
        limit = max(1, min(30, int(args.get("limit") or 10)))
        items = citemem_store.list_memories(include_refuted=False)
        items.sort(key=lambda item: item["observed_at"], reverse=True)
        for item in items:
            item["quote"] = (item.get("evidence") or [{}])[0].get("quote", "")
        if query:
            tokens = [t for t in query.split() if t]
            items = [
                m for m in items
                if all(
                    t in f"{m.get('subject','')} {m.get('key','')} {m.get('text','')} {m.get('quote','')}".lower()
                    for t in tokens
                )
            ]
        items = items[:limit]
        if not items:
            return "No matching CiteMem memories found."
        return json.dumps(
            [
                {
                    "subject": m.get("subject"),
                    "key": m.get("key"),
                    "text": m.get("text"),
                    "quote": m.get("quote"),
                    "status": m.get("status"),
                }
                for m in items
            ],
            indent=2,
        )

    if name == "mayakeeps_get_profile":
        subject = "maya" if str(args.get("subject") or "").strip().lower() == "maya" else "friend"
        profiles = citemem_store.memory_status()["profiles"]
        texts = [a["text"] for a in profiles if a["subject"] == subject
                 and a["kind"] == "subject_profile" and not a["stale"]]
        if subject == "friend":
            history = citemem_store.memory_history(subject, "personal_profile")
            if history and history[-1]["status"] != "refuted":
                texts.insert(0, history[-1]["text"])
        return "\n".join(texts) or f"No current profile exists for '{subject}' yet."

    if name == "mayakeeps_list_tasks":
        include_done = bool(args.get("include_done", False))
        conn = db.get_conn()
        try:
            todos = conn.execute(
                "SELECT id, content, status, importance, due_at FROM todos ORDER BY id DESC LIMIT 40"
            ).fetchall()
            habits = conn.execute(
                "SELECT id, name, schedule_kind, active FROM habits WHERE active = 1 ORDER BY id DESC LIMIT 30"
            ).fetchall()
            reminders = conn.execute(
                "SELECT id, title, occurs_at, status FROM reminders WHERE status = 'pending' ORDER BY id DESC LIMIT 20"
            ).fetchall()
        finally:
            conn.close()
        todo_rows = [dict(r) for r in todos if include_done or r["status"] == "open"]
        return json.dumps(
            {
                "todos": todo_rows,
                "habits": [dict(r) for r in habits],
                "reminders": [dict(r) for r in reminders],
            },
            indent=2,
        )

    if name == "mayakeeps_recent_journal":
        limit = max(1, min(30, int(args.get("limit") or 10)))
        conn = db.get_conn()
        try:
            rows = conn.execute(
                "SELECT id, role, content, created_at FROM messages WHERE role = 'user' ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
        finally:
            conn.close()
        return json.dumps([dict(r) for r in rows], indent=2)

    # Write tools require explicit opt-in
    if name in ("mayakeeps_add_todo", "mayakeeps_add_habit", "mayakeeps_add_reminder", "mayakeeps_log_note"):
        if not allow_writes:
            raise McpError("Write tools are disabled in MayaKeeps MCP settings (Read-Only mode).")

    if name == "mayakeeps_add_todo":
        content = str(args.get("content") or "").strip()[:400]
        if not content:
            raise McpError("content is required.")
        imp = str(args.get("importance") or "normal").strip().lower()
        if imp not in ("low", "normal", "high"):
            imp = "normal"
        conn = db.get_conn()
        try:
            tid = db.add_todo(conn, content=content, importance=imp)
            return json.dumps({"ok": True, "todo_id": tid, "content": content, "importance": imp})
        finally:
            conn.close()

    if name == "mayakeeps_add_habit":
        hname = str(args.get("name") or "").strip()[:120]
        if not hname:
            raise McpError("name is required.")
        sched = "weekly" if str(args.get("schedule_kind") or "").lower() == "weekly" else "daily"
        conn = db.get_conn()
        try:
            hid = db.add_habit(conn, name=hname, schedule_kind=sched)
            return json.dumps({"ok": True, "habit_id": hid, "name": hname, "schedule_kind": sched})
        finally:
            conn.close()

    if name == "mayakeeps_add_reminder":
        title = str(args.get("title") or "").strip()[:240]
        if not title:
            raise McpError("title is required.")
        when = str(args.get("occurs_at_label") or "Soon").strip()[:80]
        conn = db.get_conn()
        try:
            rid = db.add_reminder(conn, title=title, occurs_at=when)
            return json.dumps({"ok": True, "reminder_id": rid, "title": title, "occurs_at": when})
        finally:
            conn.close()

    if name == "mayakeeps_log_note":
        text = str(args.get("text") or "").strip()[:8000]
        if not text:
            raise McpError("text is required.")
        conn = db.get_conn()
        try:
            open_sessions = db.get_open_sessions(conn)
            sid = open_sessions[0]["id"] if open_sessions else db.start_session(conn)
            mid, _ = db.add_message(conn, sid, "user", f"[MCP Note] {text}")
            return json.dumps({"ok": True, "message_id": mid, "session_id": sid})
        finally:
            conn.close()

    raise McpError(f"Unknown MayaKeeps MCP tool '{name}'.")


def _list_server_resources() -> list[dict[str, Any]]:
    return [
        {
            "uri": "mayakeeps://profile/friend",
            "name": "Friend Profile (CiteMem)",
            "mimeType": "text/plain",
            "description": "Synthesized CiteMem profile of the user.",
        },
        {
            "uri": "mayakeeps://tasks/open",
            "name": "Open Tasks, Habits & Reminders",
            "mimeType": "application/json",
            "description": "Current open todos, active habits, and pending reminders.",
        },
        {
            "uri": "mayakeeps://memories/active",
            "name": "Active CiteMem Memories",
            "mimeType": "application/json",
            "description": "Recent verified and asserted quote-backed memories.",
        },
    ]


def _read_server_resource(uri: str) -> dict[str, Any]:
    if uri == "mayakeeps://profile/friend":
        return {"uri": uri, "mimeType": "text/plain", "text": _call_server_tool("mayakeeps_get_profile", {"subject": "friend"}, False)}
    if uri == "mayakeeps://tasks/open":
        return {"uri": uri, "mimeType": "application/json", "text": _call_server_tool("mayakeeps_list_tasks", {"include_done": False}, False)}
    if uri == "mayakeeps://memories/active":
        return {"uri": uri, "mimeType": "application/json", "text": _call_server_tool("mayakeeps_search_memories", {"limit": 20}, False)}
    raise McpError(f"Unknown resource URI: {uri}")


def _permitted_tools(scopes: set[str], writes: bool) -> list[dict]:
    permissions = {"mayakeeps_search_memories": "memory", "mayakeeps_get_profile": "memory",
                   "mayakeeps_list_tasks": "tasks", "mayakeeps_recent_journal": "journal"}
    return [t for t in _server_tool_definitions(writes and "writes" in scopes)
            if permissions.get(t["name"], "writes") in scopes]


def handle_jsonrpc(message: dict[str, Any], *, token: str = "") -> dict[str, Any] | None:
    """Process a single MCP JSON-RPC 2.0 request and return a response dict (or None for notifications)."""
    if not isinstance(message, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid JSON-RPC request."}}

    req_id = message.get("id")
    method = str(message.get("method") or "")
    params = message.get("params") or {}
    cfg = load_config()["server"]

    # Notifications have no id and expect no reply
    if method.startswith("notifications/"):
        return None

    if not cfg.get("enabled", False):
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32000, "message": "MayaKeeps MCP Server is disabled in Settings."},
        }

    identity = authenticate(token)
    if identity is None:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32001, "message": "Reconnect in Integrations."}}
    client, scopes = identity
    allowed = _permitted_tools(scopes, cfg["allow_writes"])
    resources = [r for r in _list_server_resources()
                 if ("tasks" if r["uri"] == "mayakeeps://tasks/open" else "memory") in scopes]
    try:
        if method == "initialize":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {"tools": {}, "resources": {}},
                    "serverInfo": SERVER_INFO,
                },
            }
        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}
        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"tools": allowed},
            }
        if method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
            try:
                if not any(t["name"] == tname for t in allowed):
                    raise McpError("Permission denied for this integration.")
                text = _call_server_tool(tname, targs, bool(cfg.get("allow_writes")))
                _record_audit("inbound", client, tname, True, "ok")
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {"content": [{"type": "text", "text": text}], "isError": False},
                }
            except McpError as exc:
                _record_audit("inbound", client, tname, False, str(exc))
                raise
        if method == "resources/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": resources}}
        if method == "resources/read":
            uri = str(params.get("uri") or "")
            ok = any(r["uri"] == uri for r in resources)
            _record_audit("inbound", client, uri if ok else "resource denied", ok)
            if not ok:
                raise McpError("Permission denied for this resource.")
            return {"jsonrpc": "2.0", "id": req_id, "result": {"contents": [_read_server_resource(uri)]}}
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }
    except McpError as exc:
        if method == "tools/call":
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": f"Error: {exc}"}], "isError": True},
            }
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32001, "message": str(exc)}}
    except Exception as exc:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32603, "message": f"Internal error: {exc}"}}


# =============================================================================
# Part B: MayaKeeps as an MCP Client (Control External MCP Servers / Agents)
# =============================================================================

def _executable_basename(path_str: str) -> str:
    """Extract executable filename across both POSIX and Windows path separators."""
    parts = [p for p in re.split(r"[/\\]+", (path_str or "").strip()) if p]
    return parts[-1].lower() if parts else ""


def _validate_stdio_command(command: str, args: list[str]) -> None:
    cmd = (command or "").strip()
    if not cmd or any(ch in cmd for ch in ("\x00", "\n", "\r")):
        raise McpError("Invalid MCP stdio command.")
    base = _executable_basename(cmd)
    if base in _BLOCKED_SHELL_BINS:
        raise McpError(
            f"Direct shell interpreter '{base}' is blocked for MCP servers. "
            "Invoke the MCP server executable directly (e.g. npx, uvx, python, node)."
        )
    for a in args:
        if any(ch in str(a) for ch in ("\x00", "\n", "\r")):
            raise McpError("Invalid control character in MCP command arguments.")


def _validate_http_url(url: str) -> str:
    clean = (url or "").strip()
    parsed = urlsplit(clean)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise McpError("Valid http:// or https:// URL is required for HTTP MCP servers.")
    host = parsed.hostname.lower().strip("[]")
    if host in ("metadata.google.internal", "metadata", "0.0.0.0"):
        raise McpError("Blocked metadata/unspecified host for HTTP MCP server.")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            raise McpError("Blocked link-local or metadata IP for HTTP MCP server.")
    except ValueError:
        # Hostname: check resolved IPs if resolvable, blocking link-local/metadata
        try:
            for _, _, _, _, sockaddr in socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80)):
                ip = ipaddress.ip_address(sockaddr[0])
                if ip.is_link_local or ip.is_unspecified or ip.is_multicast:
                    raise McpError("HTTP MCP server hostname resolves to a blocked link-local/metadata IP.")
        except socket.gaierror:
            pass
    return clean


def _resolve_stdio_executable(command: str) -> str:
    """Resolve stdio command across platforms (e.g., npx -> npx.cmd on Windows)."""
    resolved = shutil.which(command)
    if resolved:
        candidates = {_executable_basename(resolved)}
        try:
            candidates.add(_executable_basename(str(Path(resolved).resolve())))
        except OSError:
            pass
        blocked = candidates & _BLOCKED_SHELL_BINS
        if blocked:
            raise McpError(
                f"Direct shell interpreter '{next(iter(blocked))}' is blocked for MCP servers."
            )
        return resolved
    return command


def _stdio_rpc_exchange(
    command: str,
    args: list[str],
    requests: list[dict[str, Any]],
    *,
    env_extra: dict[str, str] | None = None,
    timeout_s: float = 20.0,
) -> list[dict[str, Any]]:
    _validate_stdio_command(command, args)
    exe = _resolve_stdio_executable(command)
    payload = "".join(json.dumps(r) + "\n" for r in requests)
    try:
        proc = subprocess.run(
            [exe, *args],
            input=payload,
            capture_output=True,
            text=True,
            env=_sanitize_env(env_extra),
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError as exc:
        raise McpError(f"MCP command not found: {command}") from exc
    except subprocess.TimeoutExpired as exc:
        raise McpError(f"MCP server '{command}' timed out after {int(timeout_s)}s.") from exc

    stdout_text = (proc.stdout or "")[:MAX_MCP_RESPONSE_BYTES]
    responses: list[dict[str, Any]] = []
    for line in stdout_text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
            if isinstance(obj, dict) and ("result" in obj or "error" in obj):
                responses.append(obj)
        except ValueError:
            continue
    if not responses and proc.returncode != 0:
        err_hint = (proc.stderr or "").strip()[:240]
        raise McpError(f"MCP server exited with code {proc.returncode}: {err_hint or 'no response'}")
    return responses


def _http_rpc_call(url: str, request_obj: dict[str, Any], headers: dict[str, str] | None = None, timeout_s: float = 20.0) -> dict[str, Any]:
    safe_url = _validate_http_url(url)
    hdrs = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        hdrs.update(headers)
    try:
        with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
            with client.stream("POST", safe_url, json=request_obj, headers=hdrs) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    raise McpError("HTTP MCP server attempted a redirect (blocked for security).")
                resp.raise_for_status()
                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    total += len(chunk)
                    if total > MAX_MCP_RESPONSE_BYTES:
                        raise McpError("HTTP MCP server response exceeded 2 MB safety limit.")
                    chunks.append(chunk)
                return json.loads(b"".join(chunks).decode("utf-8"))
    except McpError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise McpError(f"Could not reach HTTP MCP server at {safe_url}.") from exc


@_serialized
def save_client(
    *,
    name: str,
    transport: str,
    command: str = "",
    args: list[str] | None = None,
    url: str = "",
    enabled: bool = True,
    server_id: str | None = None,
) -> dict[str, Any]:
    clean_name = (name or "").strip()[:60]
    if not clean_name:
        raise McpError("Server name is required.")
    clean_transport = "http" if (transport or "").strip().lower() == "http" else "stdio"
    clean_args = [str(a) for a in (args or []) if str(a).strip()]
    if clean_transport == "stdio":
        _validate_stdio_command(command, clean_args)
    else:
        url = _validate_http_url(url)

    sid = _slug(server_id or clean_name)
    cfg = load_config()
    existing = next((c for c in cfg["clients"] if c["id"] == sid), None)
    entry = {
        "id": sid,
        "name": clean_name,
        "transport": clean_transport,
        "command": (command or "").strip(),
        "args": clean_args,
        "url": (url or "").strip(),
        "enabled": bool(enabled),
        "tools": existing.get("tools", []) if existing else [],
    }
    cfg["clients"] = [c for c in cfg["clients"] if c["id"] != sid] + [entry]
    save_config(cfg)
    sync_external_tools()
    return entry


@_serialized
def delete_client(server_id: str) -> None:
    cfg = load_config()
    cfg["clients"] = [c for c in cfg["clients"] if c["id"] != server_id]
    save_config(cfg)
    sync_external_tools()


def discover_client_tools(server_id: str) -> dict[str, Any]:
    cfg = load_config()
    srv = next((c for c in cfg["clients"] if c["id"] == server_id), None)
    if not srv:
        raise McpError(f"MCP client server '{server_id}' not found.")

    init_req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": SERVER_INFO,
        },
    }
    notif = {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
    list_req = {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}

    if srv["transport"] == "http":
        _http_rpc_call(srv["url"], init_req)
        res = _http_rpc_call(srv["url"], list_req)
        if "error" in res:
            raise McpError(res["error"].get("message", "MCP tools/list failed."))
        discovered = (res.get("result") or {}).get("tools") or []
    else:
        responses = _stdio_rpc_exchange(srv["command"], srv.get("args") or [], [init_req, notif, list_req])
        list_resp = next((r for r in responses if r.get("id") == 2), None)
        if not list_resp:
            raise McpError("MCP server did not reply to tools/list.")
        if "error" in list_resp:
            raise McpError(list_resp["error"].get("message", "MCP tools/list failed."))
        discovered = (list_resp.get("result") or {}).get("tools") or []

    normalized = []
    for t in discovered:
        if isinstance(t, dict) and t.get("name"):
            normalized.append(
                {
                    "name": str(t["name"]),
                    "description": str(t.get("description") or "")[:300],
                    "inputSchema": t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {"type": "object", "properties": {}},
                }
            )

    return _save_discovery(srv, normalized)


@_serialized
def _save_discovery(original: dict, normalized: list[dict]) -> dict:
    cfg = load_config()
    srv = next((c for c in cfg["clients"] if c == original), None)
    if not srv:
        raise McpError("Server changed during discovery. Try again.")
    srv["tools"] = normalized
    save_config(cfg)
    sync_external_tools()
    return srv


def call_client_tool(server_id: str, tool_name: str, arguments: dict[str, Any]) -> str:
    cfg = load_config()
    srv = next((c for c in cfg["clients"] if c["id"] == server_id), None)
    if not srv or not srv.get("enabled"):
        raise McpError(f"External MCP server '{server_id}' is not enabled.")

    init_req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": SERVER_INFO,
        },
    }
    notif = {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}}
    call_req = {
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": tool_name, "arguments": arguments},
    }

    if srv["transport"] == "http":
        res = _http_rpc_call(srv["url"], call_req)
    else:
        responses = _stdio_rpc_exchange(srv["command"], srv.get("args") or [], [init_req, notif, call_req])
        res = next((r for r in responses if r.get("id") == 2), None)
        if not res:
            raise McpError(f"MCP server '{srv['name']}' returned no response for '{tool_name}'.")

    if "error" in res:
        err_msg = res["error"].get("message", "External MCP tool call failed.")
        _record_audit("outbound", srv["name"], tool_name, False, err_msg)
        raise McpError(err_msg)

    result = res.get("result") or {}
    parts = []
    for item in result.get("content") or []:
        if isinstance(item, dict) and item.get("text"):
            parts.append(str(item["text"]))
    text = "\n".join(parts).strip() or json.dumps(result)
    if result.get("isError"):
        _record_audit("outbound", srv["name"], tool_name, False, text)
        raise McpError(text)
    _record_audit("outbound", srv["name"], tool_name, True, f"{len(text)} chars")
    return text


def sync_external_tools() -> int:
    """Register all enabled external MCP server tools into tools.REGISTRY (with approval required)."""
    from . import tools

    # Remove stale mcp__* registrations
    for existing in [k for k in list(tools.REGISTRY) if k.startswith("mcp__")]:
        tools.REGISTRY.pop(existing, None)

    cfg = load_config()
    count = 0
    for srv in cfg["clients"]:
        if not srv.get("enabled"):
            continue
        sid = srv["id"]
        sname = srv["name"]
        for t in srv.get("tools") or []:
            tname = t["name"]
            reg_name = f"mcp__{sid}__{_slug(tname)}"
            raw_schema = t.get("inputSchema") or {"type": "object", "properties": {}}
            # Keep only supported JSON schema property types for Maya's validator
            props = {}
            for pk, pv in (raw_schema.get("properties") or {}).items():
                if isinstance(pv, dict) and pv.get("type") in ("string", "integer", "boolean", "array", "object"):
                    props[pk] = {"type": pv["type"], "description": str(pv.get("description") or "")}
            req = [r for r in (raw_schema.get("required") or []) if r in props]
            schema = {"type": "object", "properties": props, "required": req}

            def _make_handler(server_key: str, tool_key: str):
                def _handler(args: dict) -> str:
                    try:
                        return call_client_tool(server_key, tool_key, args)
                    except McpError as exc:
                        raise tools.ToolError(str(exc)) from exc
                return _handler

            tools.register(
                tools.Tool(
                    name=reg_name,
                    description=f"[MCP: {sname}] {t.get('description') or tname} (requires user approval)",
                    parameters=schema,
                    handler=_make_handler(sid, tname),
                    needs_approval=True,
                )
            )
            count += 1
    return count


def client_setup_snippets(base_url: str = "http://127.0.0.1:8765") -> dict[str, str]:
    """Generate copy-paste MCP config snippets for popular agent apps."""
    py_exe = sys.executable
    stdio_cfg = {
        "mcpServers": {
            "mayakeeps": {
                "command": py_exe,
                "args": ["-m", "mayakeeps.mcp_server"],
                "env": {"MAYAKEEPS_CLIENT_TOKEN": "<PASTE_MAYAKEEPS_MCP_TOKEN>"},
            }
        }
    }
    vscode_server: dict[str, Any] = {
        "type": "http",
        "url": f"{base_url.rstrip('/')}/mcp",
    }
    vscode_server["headers"] = {"Authorization": "Bearer <PASTE_MAYAKEEPS_MCP_TOKEN>"}
    vscode_cfg = {"servers": {"mayakeeps": vscode_server}}
    return {
        "claude_desktop_and_cursor": json.dumps(stdio_cfg, indent=2),
        "antigravity": json.dumps(stdio_cfg, indent=2),
        "vscode_copilot": json.dumps(vscode_cfg, indent=2),
        "claude_code_cli": f'claude mcp add -e MAYAKEEPS_CLIENT_TOKEN="<PASTE_MAYAKEEPS_MCP_TOKEN>" mayakeeps -- "{py_exe}" -m mayakeeps.mcp_server',
        "http_endpoint": f"{base_url.rstrip('/')}/mcp",
    }


def status(base_url: str = "http://127.0.0.1:8765") -> dict[str, Any]:
    cfg = load_config()
    allow_writes = bool(cfg["server"].get("allow_writes"))
    tok = _active_mcp_token(cfg)
    env_tok = bool((os.environ.get("MAYAKEEPS_MCP_TOKEN") or "").strip())
    preview = (tok[:10] + "••••••••") if len(tok) >= 10 else ""
    return {
        "server": {
            "enabled": bool(cfg["server"].get("enabled", True)),
            "allow_writes": allow_writes,
            "require_token": True,
            "token_from_env": env_tok,
            "has_token": bool(tok),
            "token_preview": preview,
            "protocol_version": MCP_PROTOCOL_VERSION,
            "tools": [t["name"] for t in _permitted_tools({"tasks", "memory", "writes"}, allow_writes)],
            "resources": [r["uri"] for r in _list_server_resources()],
        },
        "clients": cfg["clients"],
        "presets": MCP_CLIENT_PRESETS,
        "grants": {app: grant["scopes"] for app, grant in grants().items()},
        "audit_log": list(reversed(cfg.get("audit_log") or []))[:20],
        "snippets": client_setup_snippets(base_url),
    }
