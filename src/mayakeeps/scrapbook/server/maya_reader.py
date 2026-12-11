"""Read-only connector for Maya's SQLite journal database."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, asdict
from datetime import datetime
from pathlib import Path
from typing import Any


from ... import config as _mayakeeps_config

MAYA_DB_PATH = _mayakeeps_config.DB_PATH


def _to_local_dt(iso_str: str) -> datetime:
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is not None:
        return dt.astimezone()
    return dt


def _local_date(iso_str: str) -> str:
    return _to_local_dt(iso_str).strftime("%Y-%m-%d")


def _local_time(iso_str: str) -> str:
    return _to_local_dt(iso_str).strftime("%I:%M %p").lstrip("0")


def _connect_ro(db_path: Path = MAYA_DB_PATH) -> sqlite3.Connection | None:
    if not db_path.exists():
        return None
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


@dataclass
class JournalParagraph:
    id: str
    role: str
    text: str
    time_label: str
    created_at: str
    session_id: int | None = None
    source: str = "maya"


def list_maya_days(db_path: Path = MAYA_DB_PATH) -> dict[str, dict[str, Any]]:
    """Return summary metadata per local date (YYYY-MM-DD) from maya.db."""
    conn = _connect_ro(db_path)
    if conn is None:
        return {}
    try:
        rows = conn.execute(
            """
            SELECT m.id, m.session_id, m.role, m.content, m.created_at, s.summary
            FROM messages m
            JOIN sessions s ON s.id = m.session_id
            WHERE s.is_test = 0
            ORDER BY m.created_at ASC
            """
        ).fetchall()

        days: dict[str, dict[str, Any]] = {}
        session_summaries: dict[str, list[str]] = defaultdict(list)
        seen_sessions: dict[str, set[int]] = defaultdict(set)

        for r in rows:
            d = _local_date(r["created_at"])
            entry = days.setdefault(
                d,
                {
                    "date": d,
                    "message_count": 0,
                    "user_message_count": 0,
                    "session_ids": [],
                    "preview": "",
                    "summaries": [],
                },
            )
            entry["message_count"] += 1
            if r["role"] == "user":
                entry["user_message_count"] += 1
                text = (r["content"] or "").strip()
                if len(text) > 25 and not entry["preview"]:
                    entry["preview"] = text[:180]
            sid = r["session_id"]
            if sid not in seen_sessions[d]:
                seen_sessions[d].add(sid)
                entry["session_ids"].append(sid)
                if r["summary"]:
                    session_summaries[d].append(r["summary"].strip())

        for d, entry in days.items():
            entry["summaries"] = session_summaries[d]
            if not entry["preview"] and entry["summaries"]:
                entry["preview"] = entry["summaries"][0][:180]

        # Count image attachments per day
        att_rows = conn.execute(
            """
            SELECT a.id, a.session_id, a.name, a.media_type, s.started_at
            FROM attachments a
            JOIN sessions s ON s.id = a.session_id
            WHERE s.is_test = 0 AND a.media_type LIKE 'image/%'
            """
        ).fetchall()
        for a in att_rows:
            d = _local_date(a["started_at"])
            if d in days:
                days[d].setdefault("maya_images", []).append(
                    {"id": a["id"], "name": a["name"], "media_type": a["media_type"]}
                )

        return days
    finally:
        conn.close()


def get_maya_day_detail(date_str: str, db_path: Path = MAYA_DB_PATH) -> dict[str, Any]:
    """Fetch all messages, summaries, and image attachments for a local YYYY-MM-DD."""
    conn = _connect_ro(db_path)
    if conn is None:
        return {"paragraphs": [], "all_messages": [], "summaries": [], "attachments": []}
    try:
        # Query a +/- 1 day window in UTC so timezone offsets are always covered.
        rows = conn.execute(
            """
            SELECT m.id, m.session_id, m.role, m.content, m.created_at, s.summary
            FROM messages m
            JOIN sessions s ON s.id = m.session_id
            WHERE s.is_test = 0
              AND substr(m.created_at, 1, 10) BETWEEN date(?, '-1 day') AND date(?, '+1 day')
            ORDER BY m.created_at ASC, m.id ASC
            """,
            (date_str, date_str),
        ).fetchall()

        user_paragraphs: list[dict[str, Any]] = []
        all_messages: list[dict[str, Any]] = []
        summaries: list[str] = []
        session_ids: set[int] = set()

        for r in rows:
            if _local_date(r["created_at"]) != date_str:
                continue
            sid = r["session_id"]
            if sid not in session_ids:
                session_ids.add(sid)
                if r["summary"]:
                    summaries.append(r["summary"].strip())

            p = JournalParagraph(
                id=f"maya-msg-{r['id']}",
                role=r["role"],
                text=(r["content"] or "").strip(),
                time_label=_local_time(r["created_at"]),
                created_at=r["created_at"],
                session_id=sid,
                source="maya",
            )
            p_dict = asdict(p)
            all_messages.append(p_dict)
            if r["role"] == "user" and p.text:
                user_paragraphs.append(p_dict)

        attachments: list[dict[str, Any]] = []
        if session_ids:
            placeholders = ",".join("?" for _ in session_ids)
            att_rows = conn.execute(
                f"""
                SELECT id, name, media_type, size, session_id
                FROM attachments
                WHERE session_id IN ({placeholders}) AND media_type LIKE 'image/%'
                """,
                tuple(session_ids),
            ).fetchall()
            for a in att_rows:
                attachments.append(
                    {
                        "id": a["id"],
                        "name": a["name"],
                        "media_type": a["media_type"],
                        "size": a["size"],
                    }
                )

        return {
            "paragraphs": user_paragraphs,
            "all_messages": all_messages,
            "summaries": summaries,
            "attachments": attachments,
        }
    finally:
        conn.close()


def get_maya_attachment_bytes(
    attachment_id: str, db_path: Path = MAYA_DB_PATH
) -> tuple[bytes, str, str] | None:
    """Return (data, media_type, name) for a Maya attachment."""
    conn = _connect_ro(db_path)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT data, media_type, name FROM attachments WHERE id = ?",
            (attachment_id,),
        ).fetchone()
        if row is None:
            return None
        return bytes(row["data"]), row["media_type"], row["name"]
    finally:
        conn.close()
