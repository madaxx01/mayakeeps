"""Session-close pipeline shared by CLI and Web UI.

1. Drains pending CiteMem extraction & profile refresh.
2. Summarizes the closed session for continuity.
3. Extracts todos, habits, habit check-ins, and dated reminders with quote verification.
"""
from __future__ import annotations

import json
import re
import sys
from typing import Optional

from . import chatgpt, citemem_store, db, providers, temporal, timeparse, usage


def _extract_json_array(raw: str) -> list[dict]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("[")
    end = text.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return []
    try:
        data = json.loads(text[start : end + 1])
        return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []
    except ValueError:
        return []


def _quote_in_user_transcript(quote: Optional[str], messages: list[dict]) -> bool:
    if not quote or not temporal.norm_quote(quote):
        return False
    nq = temporal.norm_quote(quote)
    return any(m["role"] == "user" and nq in temporal.norm_quote(m["content"]) for m in messages)


def _summarize_session(messages: list[dict]) -> Optional[str]:
    if not messages:
        return None
    transcript = temporal.format_transcript(messages)
    prompt = (
        "Write a warm, factual 2-4 sentence summary of this journal conversation for future continuity. "
        "Include concrete topics, feelings, decisions, and dates (anchored to message timestamps). "
        "Do not invent details not present in the transcript."
    )
    return providers.chat_once(
        [
            {"role": "system", "content": prompt},
            {"role": "user", "content": transcript},
        ]
    ).strip()


def _extract_action_items(conn, session_id: int, messages: list[dict]) -> None:
    user_messages = [m for m in messages if m["role"] == "user"]
    if not user_messages:
        return
    transcript = temporal.format_transcript(messages)
    open_todos = [dict(r) for r in db.get_open_todos(conn, "user")]
    habits = [dict(r) for r in db.get_active_habits(conn)]
    system = (
        "Extract personal-assistant items from the user's messages ONLY.\n"
        "Return ONLY a JSON array of objects (or [] if none). Supported item types:\n"
        '1. {"type": "todo_add", "content": "...", "importance": "low|normal|high", "due_at": "YYYY-MM-DD or null", "source_quote": "exact user quote"}\n'
        '2. {"type": "todo_done", "id": 123, "source_quote": "exact user quote"}\n'
        '3. {"type": "reminder_add", "title": "...", "when": "ISO-8601 datetime or clear date+time phrase", "source_quote": "exact user quote"}\n'
        '4. {"type": "habit_checkin", "habit_id": 123, "value_number": null, "value_note": "optional note", "source_quote": "exact user quote"}\n'
        "Rules: Only extract explicit user commitments, completed items, dated appointments/reminders, or habit check-ins. "
        "Every item MUST include an exact verbatim `source_quote` from a user message."
    )
    user_payload = (
        f"Existing open todos: {json.dumps([{'id': t['id'], 'content': t['content']} for t in open_todos])}\n"
        f"Active habits: {json.dumps([{'id': h['id'], 'name': h['name'], 'kind': h['kind']} for h in habits])}\n\n"
        f"Transcript:\n{transcript}"
    )
    raw = providers.chat_once(
        [{"role": "system", "content": system}, {"role": "user", "content": user_payload}]
    )
    for item in _extract_json_array(raw):
        quote = item.get("source_quote")
        if not _quote_in_user_transcript(quote, messages):
            continue
        kind = item.get("type")
        try:
            if kind == "todo_add" and item.get("content"):
                db.add_todo(
                    conn,
                    str(item["content"]),
                    owner="user",
                    importance=str(item.get("importance") or "normal"),
                    due_at=item.get("due_at"),
                    source_session_id=session_id,
                    source_quote=quote,
                )
            elif kind == "todo_done" and isinstance(item.get("id"), int):
                db.update_todo_status(conn, item["id"], "done")
            elif kind == "reminder_add" and item.get("title") and item.get("when"):
                when_str = str(item["when"])
                parsed = timeparse.parse(when_str)
                if parsed is None:
                    raise ValueError("Invalid or ambiguous reminder time")
                occurs_at = parsed.isoformat()
                db.add_reminder(
                    conn,
                    str(item["title"]),
                    occurs_at,
                    source_session_id=session_id,
                    source_quote=quote,
                )
            elif kind == "habit_checkin" and isinstance(item.get("habit_id"), int):
                val_num = item.get("value_number")
                db.record_habit_checkin(
                    conn,
                    item["habit_id"],
                    value_number=float(val_num) if isinstance(val_num, (int, float)) else None,
                    value_note=item.get("value_note"),
                    source_quote=quote,
                )
        except Exception as exc:
            print(f"(mayakeeps: action-item '{kind}' skipped: {exc})", file=sys.stderr)


def close_session(conn, session_id: int) -> dict:
    """Close a session, drain CiteMem, summarize, and extract action items."""
    rows = db.get_session_messages(conn, session_id)
    messages = [dict(r) for r in rows]
    if not messages or db.session_is_test(conn, session_id):
        db.end_session(conn, session_id, summary="(empty session)")
        return {"session_id": session_id, "summary": None, "citemem_drained": 0}

    if not chatgpt.settings().get("configured"):
        db.end_session(conn, session_id, summary="(closed before model setup)")
        return {"session_id": session_id, "summary": None, "citemem_drained": 0}

    drained = 0
    summary = None
    try:
        with usage.scope(conn, session_id, "citemem_drain"):
            drained = citemem_store.drain_pending()
    except Exception as exc:
        print(f"(mayakeeps: CiteMem drain deferred on close: {exc})", file=sys.stderr)

    try:
        with usage.scope(conn, session_id, "session_summary"):
            summary = _summarize_session(messages)
    except Exception as exc:
        print(f"(mayakeeps: session summary skipped: {exc})", file=sys.stderr)

    try:
        with usage.scope(conn, session_id, "action_items"):
            _extract_action_items(conn, session_id, messages)
    except Exception as exc:
        print(f"(mayakeeps: action items extraction skipped: {exc})", file=sys.stderr)

    db.end_session(conn, session_id, summary=summary or "(session closed)")
    return {"session_id": session_id, "summary": summary, "citemem_drained": drained}
