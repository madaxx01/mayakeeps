"""Companion features: budget & check-in preferences, Best Value presets, unified search, backup export, and widget ambient state."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import io
import json
import os
from pathlib import Path
import platform
import sys
from typing import Any
import zipfile

from . import chatgpt, citemem_store, config, db, gemini, openai_api, secret_store, temporal, usage

DEFAULT_PREFERENCES: dict[str, Any] = {
    "allow_extraction_fallback": False,
    "lexical_only": False,
    "weekly_budget_usd": None,
    "checkin_enabled": True,
    "morning_checkin_hour": 9,
    "evening_checkin_hour": 20,
    "active_persona": "maya",
}

BEST_VALUE_PRESETS: dict[str, dict[str, Any]] = {
    "openai": {
        "label": "OpenAI Best Value",
        "chat_provider": "openai",
        "chat_model": "gpt-4.1",
        "extraction_provider": "openai",
        "extraction_model": "gpt-4.1-mini",
        "scrapbook_text_provider": "openai",
        "scrapbook_text_model": "gpt-4.1-mini",
        "scrapbook_image_provider": "openai",
        "scrapbook_image_model": "gpt-image-1-mini",
    },
    "gemini": {
        "label": "Gemini Best Value",
        "chat_provider": "gemini",
        "chat_model": "gemini-2.5-pro",
        "extraction_provider": "gemini",
        "extraction_model": "gemini-2.5-flash-lite",
        "scrapbook_text_provider": "gemini",
        "scrapbook_text_model": "gemini-2.5-flash-lite",
        "scrapbook_image_provider": "gemini",
        "scrapbook_image_model": "gemini-3.1-flash-lite-image",
    },
    "chatgpt": {
        "label": "ChatGPT Plan ($0 API)",
        "chat_provider": "chatgpt",
        "chat_model": chatgpt.MODEL,
        "extraction_provider": "chatgpt",
        "extraction_model": chatgpt.MODEL,
        "scrapbook_text_provider": "chatgpt",
        "scrapbook_text_model": "chatgpt-plan",
        "scrapbook_image_provider": "chatgpt",
        "scrapbook_image_model": "chatgpt-image",
    },
}


def _prefs_dir() -> Path:
    return config.state_root()


_prefs_cache: tuple[str, int, dict[str, Any]] | None = None


def get_preferences() -> dict[str, Any]:
    global _prefs_cache
    out = dict(DEFAULT_PREFERENCES)
    root = _prefs_dir()
    pfile = root / "preferences.json"
    try:
        if pfile.exists():
            key = str(pfile.resolve())
            mtime_ns = pfile.stat().st_mtime_ns
            if _prefs_cache and _prefs_cache[0] == key and _prefs_cache[1] == mtime_ns:
                return dict(_prefs_cache[2])
            with secret_store.locked(root):
                saved = secret_store.read_json(root, "preferences.json")
            if isinstance(saved, dict):
                for k in DEFAULT_PREFERENCES:
                    if k in saved:
                        out[k] = saved[k]
            _prefs_cache = (key, mtime_ns, dict(out))
    except Exception:
        pass
    return out


def save_preferences(updates: dict[str, Any]) -> dict[str, Any]:
    cur = get_preferences()
    for flag in ("allow_extraction_fallback", "lexical_only"):
        if updates.get(flag) is not None:
            cur[flag] = bool(updates[flag])
    if "weekly_budget_usd" in updates:
        val = updates["weekly_budget_usd"]
        if val is None or val == "":
            cur["weekly_budget_usd"] = None
        else:
            fval = float(val)
            if fval < 0:
                raise ValueError("Weekly budget must be zero or positive.")
            cur["weekly_budget_usd"] = round(fval, 4)
    if "checkin_enabled" in updates:
        cur["checkin_enabled"] = bool(updates["checkin_enabled"])
    for key in ("morning_checkin_hour", "evening_checkin_hour"):
        if key in updates and updates[key] is not None:
            h = int(updates[key])
            if not (0 <= h <= 23):
                raise ValueError(f"{key} must be between 0 and 23.")
            cur[key] = h
    if "active_persona" in updates and updates["active_persona"]:
        pid = str(updates["active_persona"]).strip()
        valid_ids = {p["id"] for p in list_personas()["personas"]}
        if pid not in valid_ids:
            raise ValueError(f"Unknown persona '{pid}'.")
        cur["active_persona"] = pid
    root = _prefs_dir()
    with secret_store.locked(root):
        secret_store.write_json(root, "preferences.json", cur)
    return cur


def _persona_entries() -> list[dict[str, Any]]:
    base_dir = Path(config.PERSONA_PATH).parent
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(pid: str, name: str, path: Path, desc: str = "") -> None:
        if pid in seen or not path.is_file():
            return
        seen.add(pid)
        if not desc:
            try:
                first_lines = [
                    ln.strip("# ").strip()
                    for ln in path.read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                desc = first_lines[1][:90] if len(first_lines) > 1 else (first_lines[0][:90] if first_lines else "")
            except Exception:
                desc = ""
        entries.append({"id": pid, "name": name, "path": str(path), "description": desc})

    _add("maya", "Maya (Companion)", Path(config.PERSONA_PATH))
    examples_dir = base_dir / "examples"
    if not examples_dir.is_dir():
        examples_dir = config.PROJECT_ROOT / "persona" / "examples"
    nice_names = {
        "coach": "Accountability Coach",
        "thinking-partner": "Thinking Partner",
        "journal-minimal": "Minimal Journal",
    }
    if examples_dir.is_dir():
        for md in sorted(examples_dir.glob("*.md")):
            pid = md.stem
            _add(pid, nice_names.get(pid, pid.replace("-", " ").title()), md)
    return entries


def list_personas() -> dict[str, Any]:
    entries = _persona_entries()
    prefs = get_preferences()
    active = prefs.get("active_persona") or "maya"
    if active not in {e["id"] for e in entries} and entries:
        active = entries[0]["id"]
    return {
        "active": active,
        "personas": [
            {"id": e["id"], "name": e["name"], "description": e["description"]}
            for e in entries
        ],
    }


def active_persona_path() -> Path:
    entries = _persona_entries()
    active = get_preferences().get("active_persona") or "maya"
    for e in entries:
        if e["id"] == active:
            return Path(e["path"])
    return Path(config.PERSONA_PATH)


def select_persona(persona_id: str) -> dict[str, Any]:
    save_preferences({"active_persona": persona_id})
    return list_personas()


def habit_streak(conn, habit_id: int) -> int:
    """Compute consecutive local-day check-in streak ending today or yesterday."""
    rows = db.get_recent_checkins(conn, habit_id, limit=60)
    if not rows:
        return 0
    dates: set[date] = set()
    for r in rows:
        keys = set(r.keys())
        raw = (
            r["checked_date"]
            if "checked_date" in keys
            else (r["occurred_at"] if "occurred_at" in keys else (r["created_at"] if "created_at" in keys else ""))
        )
        if raw and len(raw) == 10:
            try:
                dates.add(date.fromisoformat(raw))
                continue
            except ValueError:
                pass
        dt = temporal.aware(raw) if raw else None
        if dt:
            dates.add(dt.astimezone(temporal.ZONE).date())
        elif raw and len(raw) >= 10:
            try:
                dates.add(date.fromisoformat(raw[:10]))
            except ValueError:
                pass
    if not dates:
        return 0
    today = datetime.now(temporal.ZONE).date()
    cursor = today if today in dates else (today - timedelta(days=1) if (today - timedelta(days=1)) in dates else None)
    if cursor is None:
        return 0
    streak = 0
    while cursor in dates:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


def weekly_digest(conn) -> dict[str, Any]:
    """Build a 7-day reflection digest: journal stats, habit streaks, completed todos, memories & mood timeline."""
    now_local = datetime.now(temporal.ZONE)
    end_date = now_local.date()
    start_date = end_date - timedelta(days=6)
    start_utc = datetime.combine(start_date, datetime.min.time(), tzinfo=temporal.ZONE).astimezone(timezone.utc)
    start_iso = start_utc.isoformat()

    msg_rows = conn.execute(
        "SELECT id, role, content, created_at FROM messages WHERE created_at >= ? ORDER BY id ASC",
        (start_iso,),
    ).fetchall()
    user_msgs = [r for r in msg_rows if r["role"] == "user"]
    active_days = sorted({(r["created_at"] or "")[:10] for r in msg_rows if r["created_at"]})
    highlights = [
        {"date": (r["created_at"] or "")[:10], "snippet": (r["content"] or "").strip()[:160]}
        for r in user_msgs[-5:]
        if (r["content"] or "").strip()
    ]

    open_todos = len(db.get_open_todos(conn))
    closed_rows = db.get_recent_closed_todos(conn, limit=50)
    completed_this_week = [
        {"content": r["content"], "status": r["status"]}
        for r in closed_rows
        if r["status"] == "done" and (r["updated_at"] or "") >= start_iso
    ]

    start_date_str = start_date.isoformat()
    habits_summary = []
    for h in db.get_active_habits(conn):
        recent = db.get_recent_checkins(conn, h["id"], limit=30)
        week_hits = sum(
            1
            for r in recent
            if (
                r["checked_date"]
                if "checked_date" in r.keys()
                else ""
            ) >= start_date_str
        )
        habits_summary.append(
            {
                "id": h["id"],
                "name": h["name"],
                "checkins_this_week": week_hits,
                "streak": habit_streak(conn, h["id"]),
            }
        )

    recent_facts = []
    total_active_facts = 0
    try:
        recs = citemem_store.list_memories(subject="friend", include_refuted=False)
        total_active_facts = len(recs)
        cutoff_ts = start_utc.timestamp()
        for rec in recs:
            if (rec.get("observed_at") or 0) >= cutoff_ts:
                ev = (rec.get("evidence") or [{}])[0]
                recent_facts.append(
                    {
                        "key": rec.get("key", ""),
                        "text": rec.get("text", ""),
                        "quote": ev.get("quote", ""),
                        "status": rec.get("status", ""),
                    }
                )
    except Exception:
        pass

    moods = []
    try:
        from .scrapbook.server import db as sb_db

        if sb_db.DB_PATH.exists():
            days_map = sb_db.list_scrapbook_days()
            for i in range(7):
                d_str = (start_date + timedelta(days=i)).isoformat()
                rec = days_map.get(d_str)
                if rec and (rec.get("mood") or rec.get("title") or rec.get("hero_image_url")):
                    url = rec.get("hero_image_url")
                    moods.append(
                        {
                            "date": d_str,
                            "title": rec.get("title") or d_str,
                            "mood": rec.get("mood") or "",
                            "mood_emoji": rec.get("mood_emoji") or "",
                            "mood_color": rec.get("mood_color") or "",
                            "palette": rec.get("palette") or [],
                            "hero_image_url": (url if url.startswith("/scrapbook/") else f"/scrapbook{url}") if url else None,
                        }
                    )
    except Exception:
        pass

    lines = [
        f"Weekly Digest ({start_date.isoformat()} → {end_date.isoformat()})",
        f"• Journal: {len(active_days)} active day(s), {len(user_msgs)} entries",
        f"• Tasks: {len(completed_this_week)} todo(s) completed, {open_todos} open",
        f"• Memories: {len(recent_facts)} new this week ({total_active_facts} total active)",
    ]
    if habits_summary:
        top_h = ", ".join(f"{h['name']} ({h['streak']}d streak)" for h in habits_summary[:4])
        lines.append(f"• Habits: {top_h}")
    if moods:
        mood_str = " · ".join(f"{m['date'][5:]} {m['mood_emoji']} {m['mood']}".strip() for m in moods)
        lines.append(f"• Moods: {mood_str}")

    return {
        "period": {"start": start_date.isoformat(), "end": end_date.isoformat()},
        "journal": {
            "days_active": len(active_days),
            "message_count": len(msg_rows),
            "user_messages": len(user_msgs),
            "highlights": highlights,
        },
        "tasks": {
            "open_todos": open_todos,
            "completed_this_week": completed_this_week,
            "habits": habits_summary,
        },
        "memories": {
            "total_active": total_active_facts,
            "recent_facts": recent_facts[:10],
        },
        "moods": moods,
        "summary_markdown": "\n".join(lines),
    }


def _pick_available(preferred: str, available: list[dict]) -> str:
    ids = [m["id"] for m in available if isinstance(m, dict) and m.get("id")]
    if not ids:
        return preferred
    if preferred in ids:
        return preferred
    for mid in ids:
        if mid.startswith(preferred):
            return mid
    return ids[0]


def apply_best_value_preset(provider: str) -> dict[str, Any]:
    prov = (provider or "").strip().lower()
    if prov not in BEST_VALUE_PRESETS:
        raise ValueError(f"Unknown preset '{prov}'. Choose openai, gemini, or chatgpt.")
    preset = BEST_VALUE_PRESETS[prov]
    if prov == "openai":
        avail = openai_api.available_models()
    elif prov == "gemini":
        avail = gemini.available_models()
    else:
        avail = chatgpt.available_models()

    chat_model = _pick_available(preset["chat_model"], avail)
    ext_model = _pick_available(preset["extraction_model"], avail)
    chatgpt.save_settings(
        {
            "chat_provider": prov,
            "chat_model": chat_model,
            "extraction_provider": prov,
            "extraction_model": ext_model,
        }
    )

    # Also update Keepsake Scrapbook defaults when scrapbook db is available
    try:
        from .scrapbook.server import db as sb_db

        sb_db.init_db()
        sb_db.save_settings(
            {
                "text_provider": preset["scrapbook_text_provider"],
                "text_model": preset["scrapbook_text_model"] if prov == "chatgpt" else ext_model,
                "image_provider": preset["scrapbook_image_provider"],
                "image_model": preset["scrapbook_image_model"],
            }
        )
    except Exception:
        pass

    return {
        "preset": prov,
        "label": preset["label"],
        "chat_provider": prov,
        "chat_model": chat_model,
        "extraction_provider": prov,
        "extraction_model": ext_model,
        "status": chatgpt.status(),
    }


def search_all(conn, query: str, limit: int = 20) -> dict[str, Any]:
    q = (query or "").strip()
    if not q:
        return {"query": "", "messages": [], "memories": [], "scrapbook": []}
    like = f"%{q}%"
    q_low = q.lower()

    # 1. Journal messages
    msg_rows = conn.execute(
        """
        SELECT id, session_id, role, content, created_at
        FROM messages
        WHERE content LIKE ?
        ORDER BY id DESC
        LIMIT ?
        """,
        (like, limit),
    ).fetchall()
    messages = [
        {
            "id": r["id"],
            "session_id": r["session_id"],
            "role": r["role"],
            "content": r["content"][:280],
            "created_at": r["created_at"],
            "date": (r["created_at"] or "")[:10],
        }
        for r in msg_rows
    ]

    # 2. CiteMem memories (friend & maya)
    memories: list[dict[str, Any]] = []
    try:
        for subj in ("friend", "maya"):
            for rec in citemem_store.list_memories(subject=subj, include_refuted=False):
                ev_quote = ((rec.get("evidence") or [{}])[0]).get("quote", "")
                hay = f"{rec.get('key', '')} {rec.get('text', '')} {ev_quote}".lower()
                if q_low in hay:
                    memories.append(
                        {
                            "subject": rec.get("subject", subj),
                            "key": rec.get("key", ""),
                            "text": rec.get("text", ""),
                            "quote": ev_quote,
                            "status": rec.get("status", ""),
                        }
                    )
    except Exception:
        pass
    memories = memories[:limit]

    # 3. Keepsake scrapbook days & items
    scrapbook_hits: list[dict[str, Any]] = []
    try:
        from .scrapbook.server import db as sb_db

        if sb_db.DB_PATH.exists():
            for d in sb_db.list_scrapbook_days().values():
                hay = f"{d.get('date', '')} {d.get('title') or ''} {d.get('mood') or ''} {d.get('custom_text') or ''} {d.get('hero_label') or ''}".lower()
                if q_low in hay:
                    scrapbook_hits.append(
                        {
                            "date": d.get("date"),
                            "title": d.get("title") or d.get("date"),
                            "mood": d.get("mood") or "",
                            "hero_image_url": d.get("hero_image_url"),
                            "hero_label": d.get("hero_label") or "",
                        }
                    )
    except Exception:
        pass
    scrapbook_hits = scrapbook_hits[:limit]

    return {
        "query": q,
        "messages": messages,
        "memories": memories,
        "scrapbook": scrapbook_hits,
    }


def build_backup_zip(conn) -> tuple[bytes, str]:
    """Create a portable ZIP backup of Markdown journals, CiteMem memories, tasks, and Keepsake data."""
    buf = io.BytesIO()
    today_str = datetime.now(temporal.ZONE).date().isoformat()
    filename = f"mayakeeps-backup-{today_str}.zip"

    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. Markdown journal grouped by date
        rows = conn.execute(
            "SELECT id, session_id, role, content, created_at FROM messages ORDER BY id ASC"
        ).fetchall()
        by_day: dict[str, list[dict]] = {}
        for r in rows:
            day = (r["created_at"] or "unknown")[:10]
            by_day.setdefault(day, []).append(dict(r))
        for day, msgs in sorted(by_day.items()):
            lines = [f"# Journal — {day}", ""]
            for m in msgs:
                who = "You" if m["role"] == "user" else "Maya"
                ts = (m["created_at"] or "")[11:16]
                lines.append(f"### {who} ({ts})")
                lines.append(m["content"] or "")
                lines.append("")
            zf.writestr(f"journal/{day}.md", "\n".join(lines))

        # 2. CiteMem memories & profiles
        mem_export: dict[str, Any] = {"friend": [], "maya": [], "status": {}}
        try:
            mem_export["status"] = citemem_store.memory_status()
            mem_export["friend"] = citemem_store.list_memories(subject="friend", include_refuted=True)
            mem_export["maya"] = citemem_store.list_memories(subject="maya", include_refuted=True)
        except Exception as exc:
            mem_export["error"] = str(exc)
        zf.writestr("memory/citemem_memories.json", json.dumps(mem_export, indent=2, ensure_ascii=False, default=str))

        # 3. Todos, Habits, Reminders
        rems = db.list_reminders(conn)
        tasks_export = {
            "todos": [dict(r) for r in db.get_open_todos(conn)],
            "habits": [dict(r) for r in db.get_active_habits(conn)],
            "reminders": [dict(r) for r in (rems.get("pending") or [])],
        }
        zf.writestr("tasks/todos_habits_reminders.json", json.dumps(tasks_export, indent=2, ensure_ascii=False, default=str))

        # 4. Keepsake Scrapbook metadata
        sb_export: dict[str, Any] = {"days": [], "stickers": []}
        try:
            from .scrapbook.server import db as sb_db

            if sb_db.DB_PATH.exists():
                sb_export["days"] = list(sb_db.list_scrapbook_days().values())
                sb_export["stickers"] = sb_db.list_all_stickers()
        except Exception as exc:
            sb_export["error"] = str(exc)
        zf.writestr("scrapbook/days_and_stickers.json", json.dumps(sb_export, indent=2, ensure_ascii=False, default=str))

        # 5. Summary README
        readme = (
            f"MayaKeeps Local Backup\n"
            f"Exported: {datetime.now(timezone.utc).isoformat()}\n"
            f"Journal days: {len(by_day)}\n"
            f"Journal messages: {len(rows)}\n"
            f"CiteMem friend records: {len(mem_export.get('friend', []))}\n"
            f"Keepsake days: {len(sb_export.get('days', []))}\n"
        )
        zf.writestr("README.txt", readme)

    return buf.getvalue(), filename


def widget_ambient_state(conn, session_id: int | None) -> dict[str, Any]:
    """Return today's hero sticker, check-in nudge, task counts, and weekly budget status for the widget."""
    now_local = datetime.now(temporal.ZONE)
    today_str = now_local.date().isoformat()
    prefs = get_preferences()

    open_todos = len(db.get_open_todos(conn))
    active_habits = len(db.get_active_habits(conn))
    pending_reminders = len(db.list_reminders(conn).get("pending") or [])

    # Today's Keepsake hero sticker preview (if illustrated)
    hero_sticker = None
    try:
        from .scrapbook.server import db as sb_db

        if sb_db.DB_PATH.exists():
            days_map = sb_db.list_scrapbook_days()
            today_sb = days_map.get(today_str)
            if today_sb and today_sb.get("hero_image_url"):
                url = today_sb["hero_image_url"]
                hero_sticker = {
                    "date": today_str,
                    "title": today_sb.get("title") or today_str,
                    "mood": today_sb.get("mood") or "",
                    "label": today_sb.get("hero_label") or "Today's Sticker",
                    "image_url": url if url.startswith("/scrapbook/") else f"/scrapbook{url}",
                }
    except Exception:
        pass

    # Budget alert status
    u = usage.report(conn, session_id)
    week_cost = u["week"]["totals"].get("estimated_cost_usd") or 0.0
    budget = prefs.get("weekly_budget_usd")
    budget_status = {
        "weekly_budget_usd": budget,
        "week_cost_usd": week_cost,
        "ratio": round(week_cost / budget, 3) if (budget and budget > 0) else 0.0,
        "near_budget": bool(budget and budget > 0 and week_cost >= 0.8 * budget),
        "over_budget": bool(budget and budget > 0 and week_cost >= budget),
    }

    # Morning / Evening check-in window
    checkin = None
    if prefs.get("checkin_enabled"):
        hr = now_local.hour
        m_hr = int(prefs.get("morning_checkin_hour", 9))
        e_hr = int(prefs.get("evening_checkin_hour", 20))
        if m_hr <= hr < min(m_hr + 3, 24):
            checkin = {
                "slot": f"{today_str}-morning",
                "title": "Morning Check-In",
                "message": f"Good morning! You have {open_todos} open todo(s) and {active_habits} habit(s) today. Want to set an intention?",
            }
        elif e_hr <= hr < min(e_hr + 3, 24):
            checkin = {
                "slot": f"{today_str}-evening",
                "title": "Evening Reflection",
                "message": "Ready for a quick 2-minute evening reflection? You can also run /illustrate to create today's Keepsake sticker!",
            }

    return {
        "date": today_str,
        "open_todos": open_todos,
        "active_habits": active_habits,
        "pending_reminders": pending_reminders,
        "hero_sticker": hero_sticker,
        "budget": budget_status,
        "checkin": checkin,
        "preferences": prefs,
        "os": get_os_profile(),
    }


def _normalize_os(os_override: str | None = None) -> str:
    raw = (os_override or sys.platform or "").strip().lower()
    if raw in ("darwin", "mac", "macos", "osx"):
        return "macos"
    if raw in ("win32", "win", "windows", "nt", "cygwin", "msys"):
        return "windows"
    return "linux"


def get_os_profile(os_override: str | None = None) -> dict[str, Any]:
    """Describe the host operating system, default shell, and command conventions."""
    os_id = _normalize_os(os_override)
    detected_id = _normalize_os(None)
    if os_id == "macos":
        shell = Path(os.environ.get("SHELL", "/bin/zsh")).name if os_id == detected_id else "zsh"
        return {
            "os_id": "macos",
            "os_label": "macOS",
            "shell": shell or "zsh",
            "hotkey": "Cmd+Shift+M",
            "arch": platform.machine() if os_id == detected_id else "arm64/x86_64",
            "path_sep": "/",
            "prompt_hint": (
                f"The user is running macOS ({shell or 'zsh'}). Always suggest macOS-native commands "
                "(e.g., zsh/POSIX paths, `open`, `pbcopy`/`pbpaste`, `lsof`, `brew`) and macOS shortcuts (`Cmd+...`)."
            ),
        }
    if os_id == "windows":
        return {
            "os_id": "windows",
            "os_label": "Windows",
            "shell": "PowerShell",
            "hotkey": "Ctrl+Shift+M",
            "arch": platform.machine() if os_id == detected_id else "AMD64",
            "path_sep": "\\",
            "prompt_hint": (
                "The user is running Windows (PowerShell). Always suggest Windows PowerShell commands "
                "(e.g., `.venv\\Scripts\\...`, `Start-Process`, `Get-Clipboard`/`Set-Clipboard`, `winget`, `Get-NetTCPConnection`) "
                "and Windows shortcuts (`Ctrl+...`), never macOS-only or Unix-only syntax."
            ),
        }
    shell = Path(os.environ.get("SHELL", "/bin/bash")).name if os_id == detected_id else "bash"
    return {
        "os_id": "linux",
        "os_label": "Linux",
        "shell": shell or "bash",
        "hotkey": "Ctrl+Shift+M",
        "arch": platform.machine() if os_id == detected_id else "x86_64/arm64",
        "path_sep": "/",
        "prompt_hint": (
            f"The user is running Linux ({shell or 'bash'}). Always suggest Linux-native commands "
            "(e.g., POSIX paths, `xdg-open`, `wl-copy`/`xclip`, `ss -tulpn`, `systemctl`, `apt`/`dnf`/`pacman`) "
            "and Linux shortcuts (`Ctrl+...`)."
        ),
    }


_OS_COMMANDS: dict[str, list[dict[str, Any]]] = {
    "macos": [
        {
            "category": "MayaKeeps & Widget",
            "items": [
                {"title": "Start MayaKeeps Web UI", "command": ".venv/bin/mayakeeps-web", "desc": "Launch local server at http://127.0.0.1:8765"},
                {"title": "Start Floating Desktop Widget", "command": ".venv/bin/mayakeeps-widget", "desc": "Launch always-on-top orb, menu bar icon & Cmd+Shift+M"},
                {"title": "Check Port 8765", "command": "lsof -iTCP:8765 -sTCP:LISTEN -n -P", "desc": "See which process is listening on MayaKeeps' port"},
                {"title": "Run Test Suite", "command": ".venv/bin/pytest -v", "desc": "Verify backend, CiteMem, and Keepsake endpoints"},
            ],
        },
        {
            "category": "Files & Clipboard",
            "items": [
                {"title": "Open Project in Finder", "command": "open .", "desc": "Reveal current folder in macOS Finder"},
                {"title": "Copy Output to Clipboard", "command": "pbcopy < file.txt", "desc": "Copy file contents to macOS clipboard"},
                {"title": "Find Files by Name", "command": "mdfind -onlyin . 'kMDItemFSName == \"*maya*\"c'", "desc": "Fast Spotlight search in current folder"},
            ],
        },
        {
            "category": "System & Dev",
            "items": [
                {"title": "Open MayaKeeps in Default Browser", "command": "open http://127.0.0.1:8765", "desc": "Open web UI directly from terminal"},
                {"title": "Check Disk Usage", "command": "du -sh ./*", "desc": "Inspect folder sizes in current directory"},
                {"title": "Install Homebrew Package", "command": "brew install <package>", "desc": "Install CLI tools via Homebrew"},
            ],
        },
    ],
    "windows": [
        {
            "category": "MayaKeeps & Widget",
            "items": [
                {"title": "Start MayaKeeps Web UI", "command": ".venv\\Scripts\\mayakeeps-web.exe", "desc": "Launch local server at http://127.0.0.1:8765"},
                {"title": "Start Floating Desktop Widget", "command": ".venv\\Scripts\\mayakeeps-widget.exe", "desc": "Launch always-on-top orb, tray icon & Ctrl+Shift+M"},
                {"title": "Check Port 8765", "command": "Get-NetTCPConnection -LocalPort 8765 -State Listen", "desc": "See which process is listening on MayaKeeps' port"},
                {"title": "Run Test Suite", "command": ".venv\\Scripts\\pytest.exe -v", "desc": "Verify backend, CiteMem, and Keepsake endpoints"},
            ],
        },
        {
            "category": "Files & Clipboard",
            "items": [
                {"title": "Open Project in Explorer", "command": "explorer .", "desc": "Reveal current folder in Windows File Explorer"},
                {"title": "Copy File to Clipboard", "command": "Get-Content file.txt | Set-Clipboard", "desc": "Copy file contents to Windows clipboard"},
                {"title": "Find Files by Name", "command": "Get-ChildItem -Recurse -Filter *maya*", "desc": "Search recursively for matching files in PowerShell"},
            ],
        },
        {
            "category": "System & Dev",
            "items": [
                {"title": "Open MayaKeeps in Default Browser", "command": "Start-Process http://127.0.0.1:8765", "desc": "Open web UI directly from PowerShell"},
                {"title": "Check Running Python Processes", "command": "Get-Process python* | Format-Table Id,ProcessName,CPU", "desc": "Inspect running Python processes"},
                {"title": "Install Package with winget", "command": "winget install <package>", "desc": "Install CLI tools via Windows Package Manager"},
            ],
        },
    ],
    "linux": [
        {
            "category": "MayaKeeps & Widget",
            "items": [
                {"title": "Start MayaKeeps Web UI", "command": ".venv/bin/mayakeeps-web", "desc": "Launch local server at http://127.0.0.1:8765"},
                {"title": "Start Floating Desktop Widget", "command": ".venv/bin/mayakeeps-widget", "desc": "Launch always-on-top orb, tray icon & Ctrl+Shift+M"},
                {"title": "Check Port 8765", "command": "ss -tulpn | grep 8765", "desc": "See which process is listening on MayaKeeps' port"},
                {"title": "Run Test Suite", "command": ".venv/bin/pytest -v", "desc": "Verify backend, CiteMem, and Keepsake endpoints"},
            ],
        },
        {
            "category": "Files & Clipboard",
            "items": [
                {"title": "Open Project in File Manager", "command": "xdg-open .", "desc": "Reveal current folder in desktop file manager"},
                {"title": "Copy File to Clipboard", "command": "xclip -selection clipboard < file.txt", "desc": "Copy file contents (or use `wl-copy` on Wayland)"},
                {"title": "Find Files by Name", "command": "find . -iname '*maya*' -maxdepth 4", "desc": "Search for matching files in current folder"},
            ],
        },
        {
            "category": "System & Dev",
            "items": [
                {"title": "Open MayaKeeps in Default Browser", "command": "xdg-open http://127.0.0.1:8765", "desc": "Open web UI directly from terminal"},
                {"title": "Check Disk Usage", "command": "du -sh ./*", "desc": "Inspect folder sizes in current directory"},
                {"title": "Check Service Status", "command": "systemctl --user status <service>", "desc": "Inspect user background services via systemd"},
            ],
        },
    ],
}


def os_command_suggestions(os_override: str | None = None) -> dict[str, Any]:
    """Return OS-tailored command suggestions for the running OS (or requested OS preview)."""
    profile = get_os_profile(os_override)
    detected = get_os_profile(None)
    return {
        "detected_os": detected["os_id"],
        "profile": profile,
        "categories": _OS_COMMANDS[profile["os_id"]],
    }
