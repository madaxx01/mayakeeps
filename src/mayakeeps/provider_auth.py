"""Persistent, explicit credential selection for providers offering account and key access."""
from __future__ import annotations

import time
from pathlib import Path

from . import secret_store


def select(root: Path, mode: str) -> None:
    if mode not in ("oauth", "api_key"):
        raise ValueError("Choose account or API key.")
    with secret_store.locked(root):
        secret_store.write_json(root, "selection.json", {"mode": mode})


def forget_selection(root: Path) -> None:
    with secret_store.locked(root):
        (root / "selection.json").unlink(missing_ok=True)


def usable(account: dict, adc: bool = False) -> bool:
    if account.get("source") == "gcloud_adc":
        return adc
    try:
        valid = account.get("access_token") and float(account.get("expires_at") or 0) > time.time() + 60
    except (TypeError, ValueError):
        valid = False
    return bool(valid or (account.get("refresh_token") and account.get("client_id")))


def describe(root: Path, account: dict, env_name: str, *, client_id: str, login: dict,
             default_model: str, manage_url: str, **features) -> dict:
    saved = False
    with secret_store.locked(root):
        mode = secret_store.read_json(root, "selection.json").get("mode")
        if (root / "credentials.bin").exists():
            try:
                saved = bool(secret_store.read_json(root, "credentials.bin", protected=True).get("api_key"))
            except (secret_store.SecretStoreError, OSError):
                pass
    key = bool(env_name or saved)
    available = usable(account, features.get("adc_available", False))
    # Preserve existing single credentials. Never silently switch on expiry.
    if not mode:
        mode = "api_key" if key else "oauth" if account else ""
    active = mode == "oauth"
    connected = available if active else key
    source = account.get("source", "oauth") if active else ("env" if env_name else "saved")
    return {
        "connected": connected, "auth_mode": mode, "source": source if connected else "",
        "env_var": env_name, "key_available": key, "key_saved": saved,
        "email": account.get("email", "") if active else "",
        "oauth_email": account.get("email", ""), "oauth_connected": available,
        "oauth_expired": bool(account and not available), "oauth_configured": bool(client_id),
        "login": dict(login), "default_model": default_model, "manage_url": manage_url,
        "billing": "unverified", **features,
    }
