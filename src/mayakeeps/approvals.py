"""Server-side store for mutating tool calls awaiting explicit user approval."""
from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import dataclass

from . import config


class ApprovalError(Exception):
    """Unknown, expired, already-used, or foreign approval ID."""


@dataclass(frozen=True)
class Pending:
    id: str
    owner: str
    tool: str
    arguments_json: str
    state_json: str
    expires_at: float

    @property
    def arguments(self) -> dict:
        return json.loads(self.arguments_json)

    @property
    def state(self) -> dict:
        return json.loads(self.state_json)


_lock = threading.Lock()
_pending: dict[str, Pending] = {}


def create(owner: str, tool: str, arguments: dict, state: dict) -> str:
    approval_id = secrets.token_urlsafe(32)
    with _lock:
        now = time.time()
        for key in [k for k, p in _pending.items() if p.expires_at <= now]:
            del _pending[key]
        _pending[approval_id] = Pending(
            approval_id,
            owner,
            tool,
            json.dumps(arguments, sort_keys=True),
            json.dumps(state),
            now + config.TOOL_APPROVAL_TTL_S,
        )
    return approval_id


def take(approval_id: str, owner: str) -> Pending:
    """Consume a pending call. A foreign owner does not consume it."""
    with _lock:
        pending = _pending.get(approval_id)
        if pending is None:
            raise ApprovalError("That approval is unknown or was already used.")
        if not secrets.compare_digest(pending.owner, owner):
            raise ApprovalError("That approval belongs to a different chat session.")
        del _pending[approval_id]
    if time.time() >= pending.expires_at:
        raise ApprovalError("That approval expired. Ask Maya again.")
    return pending
