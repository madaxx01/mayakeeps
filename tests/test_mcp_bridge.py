"""End-to-end tests for MayaKeeps bidirectional MCP Server & MCP Client bridge."""
from __future__ import annotations

import json
import sys

from fastapi.testclient import TestClient

from mayakeeps import config, db, mcp_bridge, tools, web


def test_mcp_server_readonly_and_readwrite_tools(tmp_path, monkeypatch):
    monkeypatch.setenv("MAYAKEEPS_MCP_CONFIG", str(tmp_path / "mcp.json"))
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "maya.db")
    monkeypatch.setattr(config, "MEMORY_DB_PATH", tmp_path / "mem.db")
    conn = db.get_conn()
    conn.close()

    assert "error" in mcp_bridge.handle_jsonrpc({"id": 0, "method": "initialize"})
    mcp_bridge.update_server_settings(enabled=True)
    token = mcp_bridge.reveal_server_token()

    def rpc(msg):
        return mcp_bridge.handle_jsonrpc(msg, token=token)

    # 1. Initialize
    init = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"]["name"] == "mayakeeps"

    # 2. Default mode is Read-Only -> write tools must not be listed and must be rejected
    listed = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    names = {t["name"] for t in listed["result"]["tools"]}
    assert "mayakeeps_search_memories" in names
    assert "mayakeeps_list_tasks" in names
    assert "mayakeeps_add_todo" not in names

    denied = rpc(
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "mayakeeps_add_todo", "arguments": {"content": "Blocked write"}},
        }
    )
    assert denied["result"]["isError"] is True

    # 3. Enable writes -> mayakeeps_add_todo succeeds and shows up in mayakeeps_list_tasks
    mcp_bridge.update_server_settings(enabled=True, allow_writes=True)
    added = rpc(
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "mayakeeps_add_todo", "arguments": {"content": "Ship MCP bridge", "importance": "high"}},
        }
    )
    assert added["result"]["isError"] is False
    assert "Ship MCP bridge" in added["result"]["content"][0]["text"]

    tasks = rpc(
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "mayakeeps_list_tasks", "arguments": {}}}
    )
    parsed = json.loads(tasks["result"]["content"][0]["text"])
    assert any(t["content"] == "Ship MCP bridge" for t in parsed["todos"])

    # 4. Resources list & read
    res_list = rpc({"jsonrpc": "2.0", "id": 6, "method": "resources/list", "params": {}})
    uris = {r["uri"] for r in res_list["result"]["resources"]}
    assert "mayakeeps://tasks/open" in uris
    res_read = rpc(
        {"jsonrpc": "2.0", "id": 7, "method": "resources/read", "params": {"uri": "mayakeeps://tasks/open"}}
    )
    assert "Ship MCP bridge" in res_read["result"]["contents"][0]["text"]


def test_mcp_http_route_and_stdio_client_end_to_end(tmp_path, monkeypatch):
    mcp_cfg = tmp_path / "mcp.json"
    monkeypatch.setenv("MAYAKEEPS_MCP_CONFIG", str(mcp_cfg))
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "maya.db")
    monkeypatch.setattr(config, "MEMORY_DB_PATH", tmp_path / "mem.db")
    conn = db.get_conn()
    conn.close()

    # Test HTTP /mcp endpoint and /api/mcp/status
    client = TestClient(web.app)
    assert client.post("/mcp", json={}).status_code == 401
    mcp_bridge.update_server_settings(enabled=True)
    token = mcp_bridge.reveal_server_token()
    orig_sanitize = mcp_bridge._sanitize_env
    monkeypatch.setattr(mcp_bridge, "_sanitize_env", lambda extra: orig_sanitize({
        **(extra or {}),
        "MAYAKEEPS_CLIENT_TOKEN": token,
        "MAYAKEEPS_MCP_CONFIG": str(mcp_cfg),
        "MAYAKEEPS_DATA_DIR": str(tmp_path),
        "MAYAKEEPS_STATE_DIR": str(tmp_path),
    }))
    r = client.post("/mcp", headers={"Authorization": "Bearer " + token}, json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}})
    assert r.status_code == 200
    assert r.json()["result"] == {}

    st = client.get("/api/mcp/status").json()
    assert st["server"]["enabled"] is True
    assert "claude_desktop_and_cursor" in st["snippets"]
    assert "vscode_copilot" in st["snippets"]

    # End-to-end MCP Client <-> Stdio MCP Server discovery & approval-gated tool registration
    srv = mcp_bridge.save_client(
        name="Self Stdio",
        transport="stdio",
        command=sys.executable,
        args=["-m", "mayakeeps.mcp_server"],
        enabled=True,
    )
    discovered = mcp_bridge.discover_client_tools(srv["id"])
    assert len(discovered["tools"]) == 3

    # Verify registered into tools.REGISTRY with needs_approval=True
    reg_name = f"mcp__{srv['id']}__mayakeeps_list_tasks"
    assert reg_name in tools.REGISTRY
    assert tools.REGISTRY[reg_name].needs_approval is True

    # Execute the discovered tool over stdio
    out = tools.execute(reg_name, {})
    assert "todos" in out

    # Cleanup removes mcp__* tools cleanly
    mcp_bridge.delete_client(srv["id"])
    assert reg_name not in tools.REGISTRY

    # Verify audit log recorded both inbound and outbound calls and presets exist
    after = client.get("/api/mcp/status").json()
    assert len(after["presets"]) >= 5
    directions = {a["direction"] for a in after["audit_log"]}
    assert "outbound" in directions


def test_mcp_http_bearer_token_enforcement(tmp_path, monkeypatch):
    mcp_cfg = tmp_path / "mcp.json"
    monkeypatch.setenv("MAYAKEEPS_MCP_CONFIG", str(mcp_cfg))
    monkeypatch.delenv("MAYAKEEPS_MCP_TOKEN", raising=False)
    monkeypatch.setattr(config, "WEB_AUTH_TOKEN", "web-secret-token")
    client = TestClient(web.app)
    web_headers = {"Authorization": "Bearer web-secret-token"}

    # Enable bearer token requirement -> auto-generates encrypted token, NEVER exposed in status or mcp.json
    updated = client.patch("/api/mcp/server", headers=web_headers, json={"enabled": True, "require_token": True}).json()
    assert "auth_token" not in updated["server"]
    assert updated["server"]["has_token"] is True
    assert "<PASTE_MAYAKEEPS_MCP_TOKEN>" in updated["snippets"]["vscode_copilot"]

    # Explicit reveal endpoint returns the token
    tok = client.post("/api/mcp/server/token", headers=web_headers).json()["auth_token"]
    assert tok.startswith("mk_mcp_")
    assert tok not in mcp_cfg.read_text(encoding="utf-8")

    # Missing or wrong token returns 401
    r_unauth = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}})
    assert r_unauth.status_code == 401
    r_wrong = client.post(
        "/mcp",
        headers={"Authorization": "Bearer wrong-token"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
    )
    assert r_wrong.status_code == 401

    # Valid MCP bearer token works even when WEB_AUTH_TOKEN is active
    r_ok = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {tok}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["result"] == {}

    # Oversized payload (>512 KB) returns 413
    r_big = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
        content=b" " * (mcp_bridge.MAX_MCP_REQUEST_BYTES + 16),
    )
    assert r_big.status_code == 413

    # Rotating token invalidates old token
    client.patch("/api/mcp/server", headers=web_headers, json={"rotate_token": True})
    new_tok = client.post("/api/mcp/server/token", headers=web_headers).json()["auth_token"]
    assert new_tok != tok
    r_old = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {tok}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
    )
    assert r_old.status_code == 401
    r_new = client.post(
        "/mcp",
        headers={"Authorization": f"Bearer {new_tok}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "ping", "params": {}},
    )
    assert r_new.status_code == 200


def test_mcp_security_blocks_shell_interpreters_and_ssrf(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setenv("MAYAKEEPS_MCP_CONFIG", str(tmp_path / "mcp.json"))

    for shell in ("bash", "/bin/sh", "powershell.exe", "cmd.exe"):
        with pytest.raises(mcp_bridge.McpError):
            mcp_bridge.save_client(name="Bad Shell", transport="stdio", command=shell, args=["-c", "id"])

    for bad_url in ("http://169.254.169.254/latest/meta-data/", "http://metadata.google.internal/computeMetadata/v1/"):
        with pytest.raises(mcp_bridge.McpError):
            mcp_bridge.save_client(name="Bad SSRF", transport="http", url=bad_url)

    # Localhost HTTP MCP servers remain allowed
    ok = mcp_bridge.save_client(name="Local MCP", transport="http", url="http://127.0.0.1:9123/mcp")
    assert ok["url"] == "http://127.0.0.1:9123/mcp"
    mcp_bridge.delete_client(ok["id"])


def test_scoped_clients_and_revocation(tmp_path, monkeypatch):
    monkeypatch.setenv("MAYAKEEPS_MCP_CONFIG", str(tmp_path / "mcp.json"))
    monkeypatch.setattr(config, "WEB_AUTH_TOKEN", "")
    client = TestClient(web.app)
    assert not mcp_bridge.status()["server"]["enabled"]
    mcp_bridge.update_server_settings(enabled=True, require_token=False, allow_writes=True)
    assert not mcp_bridge.verify_http_auth("")
    grant = "/api/mcp/grants/cursor"
    token = client.post(grant, json={"scopes": ["tasks"]}).json()["token"]
    assert token not in client.get("/api/mcp/status").text
    assert token not in (tmp_path / "mcp_grants.json").read_text()

    def rpc(method, **params):
        return client.post("/mcp", headers={"Authorization": "Bearer " + token},
                           json={"id": 1, "method": method, "params": params})

    assert [t["name"] for t in rpc("tools/list").json()["result"]["tools"]] == ["mayakeeps_list_tasks"]
    for name in ("mayakeeps_search_memories", "mayakeeps_get_profile", "mayakeeps_recent_journal", "mayakeeps_add_todo"):
        assert rpc("tools/call", name=name).json()["result"]["isError"]
    assert "error" in rpc("resources/read", uri="mayakeeps://profile/friend").json()
    assert mcp_bridge.status()["audit_log"][0]["server"] == "cursor"
    other = mcp_bridge.grant_access("antigravity", ["memory", "journal"])
    client.post(grant, json={"scopes": []})
    assert rpc("tools/list").status_code == 401
    assert mcp_bridge.authenticate(other) == ("antigravity", {"memory", "journal"})


def test_mcp_hardening_empty_token_and_stdio_resolution(tmp_path, monkeypatch):
    import pytest

    monkeypatch.setenv("MAYAKEEPS_MCP_CONFIG", str(tmp_path / "mcp.json"))
    monkeypatch.delenv("MAYAKEEPS_MCP_TOKEN", raising=False)

    # Empty or whitespace tokens never authenticate even when no server token exists yet
    assert mcp_bridge.authenticate("") is None
    assert mcp_bridge.authenticate("   ") is None

    # Windows-style executable resolution via shutil.which (e.g. npx -> npx.cmd)
    monkeypatch.setattr(mcp_bridge.shutil, "which", lambda cmd: r"C:\Program Files\nodejs\npx.cmd" if cmd == "npx" else None)
    assert mcp_bridge._resolve_stdio_executable("npx") == r"C:\Program Files\nodejs\npx.cmd"

    # Symlink/shim resolving to a blocked shell binary is rejected on both Windows and POSIX
    for bad_target in (r"C:\Windows\System32\cmd.exe", "/bin/bash"):
        monkeypatch.setattr(mcp_bridge.shutil, "which", lambda _cmd, t=bad_target: t)
        with pytest.raises(mcp_bridge.McpError):
            mcp_bridge._resolve_stdio_executable("safe-alias")
