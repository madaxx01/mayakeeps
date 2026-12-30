"""Cross-platform verification tests for macOS, Windows, and Linux."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from mayakeeps import companion, config, gemini, memory, web, widget


@pytest.mark.parametrize(
    ("os_name", "expected_label", "expected_hotkey", "expected_cmd_token"),
    [
        ("macos", "macOS", "Cmd+Shift+M", "lsof -iTCP:8765"),
        ("windows", "Windows", "Ctrl+Shift+M", "Get-NetTCPConnection"),
        ("linux", "Linux", "Ctrl+Shift+M", "ss -tulpn"),
    ],
)
def test_os_command_suggestions_for_all_platforms(
    tmp_path, monkeypatch, os_name, expected_label, expected_hotkey, expected_cmd_token
):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "mayakeeps.db")
    monkeypatch.setattr(config, "MEMORY_DB_PATH", tmp_path / "mayakeeps_memory.db")
    monkeypatch.setattr(config, "WEB_AUTH_TOKEN", "")
    monkeypatch.setattr(config, "state_root", lambda: tmp_path / "state")
    monkeypatch.setattr(web, "_active_session_id", None)
    monkeypatch.setattr(
        web.background_worker.citemem_store,
        "process_pending_once",
        lambda: {"processed_sources": 0, "profiles_refreshed": 0, "embeddings_indexed": 0},
    )

    with TestClient(web.app) as client:
        r = client.get(f"/system/commands?os_name={os_name}")
        assert r.status_code == 200
        data = r.json()
        assert data["profile"]["os_id"] == os_name
        assert data["profile"]["os_label"] == expected_label
        assert data["profile"]["hotkey"] == expected_hotkey
        all_cmds = [item["command"] for cat in data["categories"] for item in cat["items"]]
        assert any(expected_cmd_token in c for c in all_cmds)


@pytest.mark.parametrize(
    ("platform_str", "expected_phrase"),
    [
        ("darwin", "running macOS"),
        ("win32", "running Windows (PowerShell)"),
        ("linux", "running Linux"),
    ],
)
def test_system_prompt_injects_os_context(monkeypatch, platform_str, expected_phrase):
    monkeypatch.setattr(companion.sys, "platform", platform_str)
    ctx = memory.Context(
        persona="You are Maya.",
        friend_profile=None,
        maya_profile=None,
        friend_records=[],
        maya_durable=[],
        maya_mutable=[],
        relevant_facts=[],
        past_summaries=[],
        recent=[],
        open_todos=[],
        maya_todos=[],
        due_habits=[],
        critical_due_habits=[],
        past_due_reminders=[],
        upcoming_reminders=[],
    )
    prompt = memory.build_system_prompt(ctx)
    assert "## Host Operating System" in prompt
    assert expected_phrase in prompt


def test_widget_cli_electron_resolution_windows_and_posix(tmp_path):
    desktop_dir = tmp_path / "desktop"
    bin_dir = desktop_dir / "node_modules" / ".bin"
    bin_dir.mkdir(parents=True)

    # Windows resolution -> electron.cmd
    win_bin = bin_dir / "electron.cmd"
    win_bin.write_text("@echo off\n", encoding="utf-8")
    cmd_win = widget._find_electron_binary(desktop_dir, is_win=True)
    assert cmd_win == [str(win_bin), str(desktop_dir)]

    # macOS / Linux resolution -> electron
    posix_bin = bin_dir / "electron"
    posix_bin.write_text("#!/bin/sh\n", encoding="utf-8")
    cmd_posix = widget._find_electron_binary(desktop_dir, is_win=False)
    assert cmd_posix == [str(posix_bin), str(desktop_dir)]


def test_gemini_adc_path_windows_and_posix(tmp_path, monkeypatch):
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    adc_payload = json.dumps(
        {"type": "authorized_user", "client_id": "cid", "refresh_token": "rtok"}
    )

    # Windows %APPDATA%\gcloud\application_default_credentials.json
    win_appdata = tmp_path / "win_appdata"
    win_adc = win_appdata / "gcloud" / "application_default_credentials.json"
    win_adc.parent.mkdir(parents=True)
    win_adc.write_text(adc_payload, encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(win_appdata))
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "empty_home")
    assert gemini._adc_path() == win_adc

    # macOS / Linux ~/.config/gcloud/application_default_credentials.json
    posix_home = tmp_path / "posix_home"
    posix_adc = posix_home / ".config" / "gcloud" / "application_default_credentials.json"
    posix_adc.parent.mkdir(parents=True)
    posix_adc.write_text(adc_payload, encoding="utf-8")
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.setattr(Path, "home", lambda: posix_home)
    assert gemini._adc_path() == posix_adc


def test_electron_shell_cross_platform_guards():
    repo_root = Path(__file__).resolve().parents[1]
    main_js = (repo_root / "desktop" / "main.js").read_text(encoding="utf-8")
    preload_js = (repo_root / "desktop" / "preload.js").read_text(encoding="utf-8")

    # macOS guards
    assert "process.platform === 'darwin'" in main_js
    assert "setVisibleOnAllWorkspaces" in main_js
    assert "setTemplateImage(true)" in main_js
    assert "⌘⇧M" in preload_js

    # Windows guards
    assert "process.platform === 'win32'" in main_js
    assert "mayakeeps-web.exe" in main_js
    assert "Ctrl+Shift+M" in preload_js

    # Linux guards
    assert "process.platform === 'linux'" in main_js
    assert "enable-transparent-visuals" in main_js
    assert "isLaunchAtLoginSupported" in main_js
