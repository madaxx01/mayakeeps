"""Clean SQLite application store for MayaKeeps.

Holds sessions, messages, todos, habits, habit check-ins, reminders, attachments,
and provider usage telemetry. Long-term quote-backed memories, profiles, revision
history, and embeddings live in CiteMem (see citemem_store.py).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sqlite3
from typing import Optional

from . import config, temporal

SCHEMA_VERSION = 1

DDL = [
    """CREATE TABLE IF NOT EXISTS schema_version (
        version INTEGER PRIMARY KEY
    )""",
    """CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_at TEXT NOT NULL,
        ended_at TEXT,
        summary TEXT,
        is_test INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        content TEXT NOT NULL,
        created_at TEXT NOT NULL,
        in_reply_to_message_id INTEGER REFERENCES messages(id)
    )""",
    "CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id)",
    "CREATE INDEX IF NOT EXISTS idx_messages_created_at ON messages(created_at)",
    """CREATE TABLE IF NOT EXISTS attachment_conversation (
        singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
        session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE
    )""",
    """CREATE TABLE IF NOT EXISTS attachments (
        id TEXT PRIMARY KEY,
        session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
        client TEXT NOT NULL,
        message_id INTEGER REFERENCES messages(id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        media_type TEXT NOT NULL,
        size INTEGER NOT NULL,
        data BLOB NOT NULL,
        text TEXT NOT NULL,
        created_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS attachment_session ON attachments(session_id, client)",
    """CREATE TABLE IF NOT EXISTS usage_events (
        request_id TEXT PRIMARY KEY,
        response_id TEXT,
        session_id INTEGER,
        timestamp TEXT NOT NULL,
        purpose TEXT NOT NULL,
        provider TEXT NOT NULL,
        model TEXT NOT NULL,
        status TEXT NOT NULL,
        input_tokens INTEGER,
        output_tokens INTEGER,
        total_tokens INTEGER,
        cached_input_tokens INTEGER,
        reasoning_tokens INTEGER
    )""",
    "CREATE INDEX IF NOT EXISTS usage_time ON usage_events(timestamp)",
    "CREATE INDEX IF NOT EXISTS usage_session ON usage_events(session_id)",
    """CREATE TABLE IF NOT EXISTS todos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content TEXT NOT NULL,
        owner TEXT NOT NULL DEFAULT 'user' CHECK (owner IN ('user', 'maya')),
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done', 'cancelled')),
        importance TEXT NOT NULL DEFAULT 'normal' CHECK (importance IN ('low', 'normal', 'high')),
        due_at TEXT,
        source_session_id INTEGER REFERENCES sessions(id),
        source_quote TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        completed_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS habits (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT UNIQUE NOT NULL,
        kind TEXT NOT NULL DEFAULT 'boolean' CHECK (kind IN ('boolean', 'numeric')),
        unit TEXT,
        category TEXT,
        priority TEXT NOT NULL DEFAULT 'normal' CHECK (priority IN ('normal', 'critical')),
        schedule_kind TEXT NOT NULL DEFAULT 'daily'
            CHECK (schedule_kind IN ('daily', 'weekly', 'monthly', 'every_n_days')),
        schedule_spec TEXT,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS habit_checkins (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        habit_id INTEGER NOT NULL REFERENCES habits(id) ON DELETE CASCADE,
        checked_at TEXT NOT NULL,
        checked_date TEXT NOT NULL,
        value_number REAL,
        value_note TEXT,
        source_quote TEXT,
        UNIQUE(habit_id, checked_date)
    )""",
    """CREATE TABLE IF NOT EXISTS reminders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        occurs_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'attended', 'missed', 'cancelled')),
        source_session_id INTEGER REFERENCES sessions(id),
        source_quote TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        resolved_at TEXT
    )""",
]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


_initialized_dbs: set[Path] = set()


def get_conn(path: Optional[Path] = None) -> sqlite3.Connection:
    db_path = Path(path) if path is not None else config.DB_PATH
    resolved = db_path.resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-8000")
    if resolved not in _initialized_dbs or not db_path.exists():
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        for stmt in DDL:
            conn.execute(stmt)
        conn.execute("INSERT OR IGNORE INTO schema_version(version) VALUES (?)", (SCHEMA_VERSION,))
        conn.commit()
        _initialized_dbs.add(resolved)
    return conn


# --- Sessions & Messages -----------------------------------------------------

def start_session(conn: sqlite3.Connection, *, is_test: bool = False) -> int:
    cur = conn.execute(
        "INSERT INTO sessions(started_at, is_test) VALUES (?, ?)",
        (_now(), 1 if is_test else 0),
    )
    conn.commit()
    return int(cur.lastrowid)


def get_session(conn: sqlite3.Connection, session_id: int) -> Optional[sqlite3.Row]:
    return conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()


def session_is_test(conn: sqlite3.Connection, session_id: int) -> bool:
    row = conn.execute("SELECT is_test FROM sessions WHERE id = ?", (session_id,)).fetchone()
    return bool(row and row["is_test"])


def end_session(conn: sqlite3.Connection, session_id: int, summary: Optional[str] = None) -> None:
    if summary is not None:
        conn.execute(
            "UPDATE sessions SET ended_at = ?, summary = ? WHERE id = ?",
            (_now(), summary, session_id),
        )
    else:
        conn.execute("UPDATE sessions SET ended_at = ? WHERE id = ?", (_now(), session_id))
    conn.commit()


def reopen_session(conn: sqlite3.Connection, session_id: int) -> None:
    conn.execute("UPDATE sessions SET ended_at = NULL WHERE id = ?", (session_id,))
    conn.commit()


def get_open_sessions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(
        conn.execute("SELECT * FROM sessions WHERE ended_at IS NULL ORDER BY id ASC").fetchall()
    )


def add_message(
    conn: sqlite3.Connection,
    session_id: int,
    role: str,
    content: str,
    *,
    in_reply_to: Optional[int] = None,
    created_at: Optional[str] = None,
) -> tuple[int, str]:
    ts = created_at or _now()
    cur = conn.execute(
        "INSERT INTO messages(session_id, role, content, created_at, in_reply_to_message_id) "
        "VALUES (?, ?, ?, ?, ?)",
        (session_id, role, content, ts, in_reply_to),
    )
    conn.commit()
    return int(cur.lastrowid), ts


def delete_message(conn: sqlite3.Connection, message_id: int) -> None:
    conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))
    conn.commit()


def get_session_messages(conn: sqlite3.Connection, session_id: int) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY id ASC", (session_id,)
        ).fetchall()
    )


def get_recent_messages(
    conn: sqlite3.Connection, session_id: int, limit: int = 20
) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
        (session_id, limit),
    ).fetchall()
    return list(reversed(rows))


def get_last_message_time(conn: sqlite3.Connection, session_id: int) -> Optional[str]:
    row = conn.execute(
        "SELECT created_at FROM messages WHERE session_id = ? ORDER BY id DESC LIMIT 1",
        (session_id,),
    ).fetchone()
    return row["created_at"] if row else None


def get_recent_session_summaries(
    conn: sqlite3.Connection, *, before_session_id: int, limit: int = 3
) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM sessions WHERE id < ? AND is_test = 0 AND summary IS NOT NULL "
        "AND TRIM(summary) != '' ORDER BY id DESC LIMIT ?",
        (before_session_id, limit),
    ).fetchall()
    out = []
    for s in rows:
        msgs = get_session_messages(conn, s["id"])
        bounds = temporal.conversation_bounds(msgs, started_at=s["started_at"])
        out.append({**dict(s), **bounds})
    return out


# --- Todos -------------------------------------------------------------------

def add_todo(
    conn: sqlite3.Connection,
    content: str,
    *,
    owner: str = "user",
    importance: str = "normal",
    due_at: Optional[str] = None,
    source_session_id: Optional[int] = None,
    source_quote: Optional[str] = None,
) -> int:
    content = content.strip()
    if not content:
        raise ValueError("Todo content cannot be empty")
    owner = "maya" if owner == "maya" else "user"
    importance = importance if importance in ("low", "normal", "high") else "normal"
    existing = conn.execute(
        "SELECT id FROM todos WHERE status = 'open' AND owner = ? AND LOWER(TRIM(content)) = LOWER(?)",
        (owner, content),
    ).fetchone()
    if existing:
        return int(existing["id"])
    now = _now()
    cur = conn.execute(
        "INSERT INTO todos(content, owner, status, importance, due_at, source_session_id, source_quote, created_at, updated_at) "
        "VALUES (?, ?, 'open', ?, ?, ?, ?, ?, ?)",
        (content, owner, importance, due_at, source_session_id, source_quote, now, now),
    )
    conn.commit()
    return int(cur.lastrowid)


def get_open_todos(conn: sqlite3.Connection, owner: str = "user") -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM todos WHERE status = 'open' AND owner = ? "
            "ORDER BY CASE importance WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, "
            "CASE WHEN due_at IS NULL THEN 1 ELSE 0 END, due_at ASC, id DESC",
            (owner,),
        ).fetchall()
    )


def get_recent_closed_todos(conn: sqlite3.Connection, limit: int = 10) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM todos WHERE status != 'open' ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
    )


def update_todo_status(conn: sqlite3.Connection, todo_id: int, status: str) -> bool:
    if status not in ("open", "done", "cancelled"):
        raise ValueError("Invalid todo status")
    now = _now()
    completed = now if status == "done" else None
    cur = conn.execute(
        "UPDATE todos SET status = ?, updated_at = ?, completed_at = ? WHERE id = ?",
        (status, now, completed, todo_id),
    )
    conn.commit()
    return cur.rowcount > 0


def edit_todo(
    conn: sqlite3.Connection,
    todo_id: int,
    *,
    content: Optional[str] = None,
    importance: Optional[str] = None,
    due_at: Optional[str] = None,
) -> bool:
    row = conn.execute("SELECT * FROM todos WHERE id = ?", (todo_id,)).fetchone()
    if not row:
        return False
    new_content = content.strip() if content is not None and content.strip() else row["content"]
    new_imp = importance if importance in ("low", "normal", "high") else row["importance"]
    new_due = due_at if due_at is not None else row["due_at"]
    conn.execute(
        "UPDATE todos SET content = ?, importance = ?, due_at = ?, updated_at = ? WHERE id = ?",
        (new_content, new_imp, new_due, _now(), todo_id),
    )
    conn.commit()
    return True


# --- Habits & Check-ins ------------------------------------------------------

def add_habit(
    conn: sqlite3.Connection,
    name: str,
    *,
    kind: str = "boolean",
    unit: Optional[str] = None,
    category: Optional[str] = None,
    priority: Optional[str] = None,
    schedule_kind: str = "daily",
    schedule_spec: Optional[dict] = None,
) -> int:
    name = name.strip()
    if not name:
        raise ValueError("Habit name cannot be empty")
    kind = kind if kind in ("boolean", "numeric") else "boolean"
    schedule_kind = (
        schedule_kind
        if schedule_kind in ("daily", "weekly", "monthly", "every_n_days")
        else "daily"
    )
    if priority not in ("normal", "critical"):
        priority = "critical" if (category or "").lower() in config.HABIT_CRITICAL_CATEGORIES else "normal"
    existing = conn.execute(
        "SELECT id FROM habits WHERE LOWER(TRIM(name)) = LOWER(?)", (name,)
    ).fetchone()
    if existing:
        conn.execute(
            "UPDATE habits SET active = 1, updated_at = ? WHERE id = ?", (_now(), existing["id"])
        )
        conn.commit()
        return int(existing["id"])
    now = _now()
    cur = conn.execute(
        "INSERT INTO habits(name, kind, unit, category, priority, schedule_kind, schedule_spec, active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)",
        (
            name,
            kind,
            unit,
            category,
            priority,
            schedule_kind,
            json.dumps(schedule_spec or {}),
            now,
            now,
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


def get_active_habits(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM habits WHERE active = 1 "
            "ORDER BY CASE priority WHEN 'critical' THEN 0 ELSE 1 END, id ASC"
        ).fetchall()
    )


def deactivate_habit(conn: sqlite3.Connection, habit_id: int) -> bool:
    cur = conn.execute(
        "UPDATE habits SET active = 0, updated_at = ? WHERE id = ?", (_now(), habit_id)
    )
    conn.commit()
    return cur.rowcount > 0


def record_habit_checkin(
    conn: sqlite3.Connection,
    habit_id: int,
    *,
    value_number: Optional[float] = None,
    value_note: Optional[str] = None,
    source_quote: Optional[str] = None,
    checked_date: Optional[str] = None,
) -> int:
    day = checked_date or temporal.now().date().isoformat()
    now = _now()
    cur = conn.execute(
        "INSERT INTO habit_checkins(habit_id, checked_at, checked_date, value_number, value_note, source_quote) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(habit_id, checked_date) DO UPDATE SET "
        "checked_at = excluded.checked_at, value_number = excluded.value_number, "
        "value_note = excluded.value_note, source_quote = COALESCE(excluded.source_quote, habit_checkins.source_quote)",
        (habit_id, now, day, value_number, value_note, source_quote),
    )
    conn.commit()
    return int(cur.lastrowid)


def get_recent_checkins(
    conn: sqlite3.Connection, habit_id: int, limit: int = 5
) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM habit_checkins WHERE habit_id = ? ORDER BY checked_date DESC LIMIT ?",
            (habit_id, limit),
        ).fetchall()
    )


def _habit_due_today(conn: sqlite3.Connection, habit: sqlite3.Row, today) -> bool:
    done = conn.execute(
        "SELECT 1 FROM habit_checkins WHERE habit_id = ? AND checked_date = ?",
        (habit["id"], today.isoformat()),
    ).fetchone()
    if done:
        return False
    kind = habit["schedule_kind"]
    spec = json.loads(habit["schedule_spec"]) if habit["schedule_spec"] else {}
    if kind == "daily":
        return True
    if kind == "weekly":
        weekdays = spec.get("weekdays")
        if weekdays is not None:
            return today.weekday() in [int(w) for w in weekdays]
        return today.weekday() == int(spec.get("weekday", 0))
    if kind == "monthly":
        return today.day == int(spec.get("day_of_month", 1))
    if kind == "every_n_days":
        n = max(1, int(spec.get("n", 1)))
        last = conn.execute(
            "SELECT checked_date FROM habit_checkins WHERE habit_id = ? ORDER BY checked_date DESC LIMIT 1",
            (habit["id"],),
        ).fetchone()
        if not last:
            return True
        last_day = datetime.strptime(last["checked_date"], "%Y-%m-%d").date()
        return (today - last_day).days >= n
    return True


def get_due_habits(conn: sqlite3.Connection, *, priority: str = "normal") -> list[sqlite3.Row]:
    today = temporal.now().date()
    rows = conn.execute(
        "SELECT * FROM habits WHERE active = 1 AND priority = ? ORDER BY id ASC", (priority,)
    ).fetchall()
    return [h for h in rows if _habit_due_today(conn, h, today)]


# --- Reminders ---------------------------------------------------------------

def add_reminder(
    conn: sqlite3.Connection,
    title: str,
    occurs_at: str,
    *,
    source_session_id: Optional[int] = None,
    source_quote: Optional[str] = None,
) -> int:
    title = title.strip()
    if not title:
        raise ValueError("Reminder title cannot be empty")
    now = _now()
    cur = conn.execute(
        "INSERT INTO reminders(title, occurs_at, status, source_session_id, source_quote, created_at, updated_at) "
        "VALUES (?, ?, 'pending', ?, ?, ?, ?)",
        (title, occurs_at, source_session_id, source_quote, now, now),
    )
    conn.commit()
    return int(cur.lastrowid)


def auto_miss_stale_reminders(conn: sqlite3.Connection) -> int:
    cutoff = temporal.now() - timedelta(days=config.REMINDER_AUTO_MISS_DAYS)
    rows = conn.execute("SELECT id, occurs_at FROM reminders WHERE status = 'pending'").fetchall()
    count = 0
    now = _now()
    for r in rows:
        dt = temporal.local(r["occurs_at"])
        if dt is None:
            try:
                dt = datetime.fromisoformat(r["occurs_at"]).replace(tzinfo=temporal.ZONE)
            except ValueError:
                continue
        if dt < cutoff:
            conn.execute(
                "UPDATE reminders SET status = 'missed', updated_at = ?, resolved_at = ? WHERE id = ?",
                (now, now, r["id"]),
            )
            count += 1
    if count:
        conn.commit()
    return count


def get_past_due_reminders(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    auto_miss_stale_reminders(conn)
    now_local = temporal.now()
    rows = conn.execute(
        "SELECT * FROM reminders WHERE status = 'pending' ORDER BY occurs_at ASC"
    ).fetchall()
    out = []
    for r in rows:
        dt = temporal.local(r["occurs_at"])
        if dt is None:
            try:
                dt = datetime.fromisoformat(r["occurs_at"]).replace(tzinfo=temporal.ZONE)
            except ValueError:
                continue
        if dt <= now_local:
            out.append(r)
    return out


def get_upcoming_reminders(
    conn: sqlite3.Connection, *, within_hours: int = 48
) -> list[sqlite3.Row]:
    now_local = temporal.now()
    horizon = now_local + timedelta(hours=within_hours)
    rows = conn.execute(
        "SELECT * FROM reminders WHERE status = 'pending' ORDER BY occurs_at ASC"
    ).fetchall()
    out = []
    for r in rows:
        dt = temporal.local(r["occurs_at"])
        if dt is None:
            try:
                dt = datetime.fromisoformat(r["occurs_at"]).replace(tzinfo=temporal.ZONE)
            except ValueError:
                continue
        if now_local < dt <= horizon:
            out.append(r)
    return out


def list_reminders(conn: sqlite3.Connection) -> dict:
    auto_miss_stale_reminders(conn)
    pending = list(
        conn.execute(
            "SELECT * FROM reminders WHERE status = 'pending' ORDER BY occurs_at ASC"
        ).fetchall()
    )
    recent = list(
        conn.execute(
            "SELECT * FROM reminders WHERE status != 'pending' ORDER BY updated_at DESC LIMIT 12"
        ).fetchall()
    )
    return {"pending": [dict(r) for r in pending], "recent": [dict(r) for r in recent]}


def update_reminder_status(conn: sqlite3.Connection, reminder_id: int, status: str) -> bool:
    if status not in ("pending", "attended", "missed", "cancelled"):
        raise ValueError("Invalid reminder status")
    now = _now()
    resolved = None if status == "pending" else now
    cur = conn.execute(
        "UPDATE reminders SET status = ?, updated_at = ?, resolved_at = ? WHERE id = ?",
        (status, now, resolved, reminder_id),
    )
    conn.commit()
    return cur.rowcount > 0


def reschedule_reminder(conn: sqlite3.Connection, reminder_id: int, occurs_at: str) -> bool:
    now = _now()
    cur = conn.execute(
        "UPDATE reminders SET occurs_at = ?, status = 'pending', updated_at = ?, resolved_at = NULL WHERE id = ?",
        (occurs_at, now, reminder_id),
    )
    conn.commit()
    return cur.rowcount > 0
