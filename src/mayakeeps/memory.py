"""Assemble Maya's system prompt and chat history from CiteMem + local app state."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Optional

from . import citemem_store, config, db, temporal


@dataclass
class Context:
    persona: str
    friend_profile: Optional[dict]
    maya_profile: Optional[dict]
    friend_records: list[dict]
    maya_durable: list[dict]
    maya_mutable: list[dict]
    relevant_facts: list[dict]
    past_summaries: list[dict]
    recent: list[sqlite3.Row]
    open_todos: list[sqlite3.Row]
    maya_todos: list[sqlite3.Row]
    due_habits: list[tuple]
    critical_due_habits: list[tuple]
    past_due_reminders: list[sqlite3.Row]
    upcoming_reminders: list[sqlite3.Row]
    retrieval_mode: str = "lexical"
    citemem_meta: dict[str, Any] = field(default_factory=dict)


def load_persona() -> str:
    try:
        from . import companion
        p = companion.active_persona_path()
    except Exception:
        p = Path(config.PERSONA_PATH)
    if not p.exists():
        p = Path(config.PERSONA_PATH)
    if not p.exists():
        raise FileNotFoundError(
            f"Persona file not found at {p}. Make sure persona/maya.md exists."
        )
    return p.read_text(encoding="utf-8").strip()


def gather(
    conn: sqlite3.Connection,
    session_id: int,
    user_message: str,
) -> Context:
    recent = db.get_recent_messages(conn, session_id, config.RECENT_WINDOW)
    past_summaries = db.get_recent_session_summaries(
        conn, before_session_id=session_id, limit=config.PAST_SUMMARIES
    )
    persona = load_persona()
    cm = citemem_store.gather_memory(user_message)
    # Free-text summaries have no per-fact dependencies. Keep the originals in
    # the journal, but only trust sessions started after the last correction.
    cutoff = cm["latest_refutation"]
    if cutoff is not None:
        past_summaries = [
            s for s in past_summaries
            if (start := temporal.aware(s["started_at"])) and start.timestamp() > cutoff
        ]

    open_todos = db.get_open_todos(conn, "user")
    maya_todos = db.get_open_todos(conn, "maya")
    due_habits = [
        (h, db.get_recent_checkins(conn, h["id"], limit=4))
        for h in db.get_due_habits(conn, priority="normal")
    ]
    critical_due_habits = [
        (h, db.get_recent_checkins(conn, h["id"], limit=4))
        for h in db.get_due_habits(conn, priority="critical")
    ]
    past_due_reminders = db.get_past_due_reminders(conn)
    upcoming_reminders = db.get_upcoming_reminders(
        conn, within_hours=config.REMINDER_UPCOMING_WINDOW_HOURS
    )

    return Context(
        persona=persona,
        friend_profile=cm["friend_profile"],
        maya_profile=cm["maya_profile"],
        friend_records=cm["friend_records"],
        maya_durable=cm["maya_durable"],
        maya_mutable=cm["maya_mutable"],
        relevant_facts=cm["relevant_facts"],
        past_summaries=past_summaries,
        recent=recent,
        open_todos=open_todos,
        maya_todos=maya_todos,
        due_habits=due_habits,
        critical_due_habits=critical_due_habits,
        past_due_reminders=past_due_reminders,
        upcoming_reminders=upcoming_reminders,
        retrieval_mode=cm["retrieval_mode"],
        citemem_meta=cm["citemem_meta"],
    )


def _clock(dt: datetime) -> str:
    h12 = dt.hour % 12 or 12
    suffix = "AM" if dt.hour < 12 else "PM"
    return f"{h12}:{dt.minute:02d} {suffix}"


def _format_reminder_time(iso_ts: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_ts)
    except ValueError:
        return iso_ts
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=temporal.ZONE)
    else:
        dt = dt.astimezone(temporal.ZONE)
    now = temporal.now()
    delta_days = (dt.date() - now.date()).days
    clock = _clock(dt)
    if delta_days == 0:
        return f"today at {clock}"
    if delta_days == -1:
        return f"yesterday at {clock}"
    if delta_days == 1:
        return f"tomorrow at {clock}"
    if -7 < delta_days < 0:
        return f"{abs(delta_days)} days ago at {clock}"
    if 0 < delta_days < 7:
        weekday = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"][
            dt.weekday()
        ]
        return f"{weekday} at {clock}"
    return f"on {dt.date().isoformat()} at {clock}"


def _schedule_description(habit) -> str:
    spec = json.loads(habit["schedule_spec"]) if habit["schedule_spec"] else {}
    kind = habit["schedule_kind"]
    if kind == "daily":
        return "daily"
    if kind == "weekly":
        names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        weekdays = spec.get("weekdays")
        if weekdays is not None:
            return "every " + ", ".join(names[int(w)] for w in weekdays)
        return f"every {names[int(spec.get('weekday', 0))]}"
    if kind == "monthly":
        return f"day {spec.get('day_of_month', 1)} of each month"
    if kind == "every_n_days":
        return f"every {spec.get('n', 1)} days"
    return kind


def _habit_line(habit, checkins) -> str:
    history = ", ".join(
        str(c["value_number"]) if c["value_number"] is not None else (c["value_note"] or "✓")
        for c in checkins
    )
    tail = f" — recent: {history}" if history else ""
    return f"- {habit['name']} ({_schedule_description(habit)}){tail}"


def _render_action_items(ctx: Context) -> str:
    has_any = (
        ctx.open_todos
        or ctx.maya_todos
        or ctx.due_habits
        or ctx.critical_due_habits
        or ctx.past_due_reminders
        or ctx.upcoming_reminders
    )
    if not has_any:
        return ""
    lines = ["## Action items — follow the user's lead", ""]
    if ctx.critical_due_habits:
        lines.append("### Critical habits not done yet today")
        for h, c in ctx.critical_due_habits:
            lines.append(_habit_line(h, c))
        lines.append("")
    if ctx.past_due_reminders:
        lines.append("### Past-due reminders awaiting an answer")
        for r in ctx.past_due_reminders:
            lines.append(f"- [{r['id']}] {r['title']} was {_format_reminder_time(r['occurs_at'])}.")
        lines.append("")
    if ctx.open_todos:
        lines.append("### Open todos")
        for t in ctx.open_todos[:15]:
            note = []
            if t["due_at"]:
                note.append(f"due {t['due_at']}")
            if t["importance"] == "high":
                note.append("high priority")
            prefix = f"({', '.join(note)}) " if note else ""
            lines.append(f"- {prefix}{t['content']}")
        lines.append("")
    if ctx.due_habits:
        lines.append("### Today's habit check-ins")
        for h, c in ctx.due_habits:
            lines.append(_habit_line(h, c))
        lines.append("")
    if ctx.upcoming_reminders:
        lines.append("### Coming up")
        for r in ctx.upcoming_reminders:
            lines.append(f"- {r['title']} ({_format_reminder_time(r['occurs_at'])})")
        lines.append("")
    lines.append(
        "Respond to what the user is saying now. Do not turn a greeting into a bulleted agenda. "
        "Surface critical habits and past-due reminders warmly when appropriate."
    )
    return "\n".join(lines)


def _format_record_line(rec: dict) -> str:
    obs_iso = datetime.fromtimestamp(rec["observed_at"], tz=timezone.utc).isoformat()
    badge = f"{rec['status']}, rev {rec['revision']}"
    return f"- {rec['key']}: {rec['text']} ({badge}; observed {temporal.label(obs_iso)})"


def build_system_prompt(ctx: Context) -> str:
    parts: list[str] = []
    action_items = _render_action_items(ctx)
    if action_items:
        parts.append(action_items)
    parts.append(ctx.persona)
    parts.append(temporal.clock_context())
    parts.append(temporal.policy_text())
    try:
        from . import companion
        os_prof = companion.get_os_profile()
        parts.append("## Host Operating System\n\n" + os_prof["prompt_hint"])
    except Exception:
        pass
    parts.append(
        "## Grounding\n\n"
        "Anchor yourself to the current request clock above. Match your tone to the time of day "
        "without announcing the clock unless asked.\n\n"
        "Your entire memory of the user is what appears in this prompt (sourced from CiteMem). "
        "When the user asks 'did I tell you about X' or 'do you remember Y', only confirm if it is "
        "actually in this prompt. Otherwise say honestly that you don't recall and invite them to share."
    )

    if ctx.maya_profile:
        parts.append("## About yourself (CiteMem profile)\n\n" + ctx.maya_profile["text"])
    elif ctx.maya_durable:
        parts.append(
            "## About yourself\n\n" + "\n".join(_format_record_line(r) for r in ctx.maya_durable)
        )

    if ctx.maya_mutable:
        parts.append(
            "## Currently\n\n" + "\n".join(_format_record_line(r) for r in ctx.maya_mutable)
        )

    if ctx.friend_profile:
        parts.append(
            "## What you know about your friend (CiteMem profile)\n\n" + ctx.friend_profile["text"]
        )
        # Also include any facts observed more recently than the profile snapshot
        prof_obs = ctx.friend_profile["observed_at"]
        newer = [r for r in ctx.friend_records if r["observed_at"] > prof_obs][:20]
        if newer:
            parts.append(
                "## Learned since that profile was written\n\n"
                + "\n".join(_format_record_line(r) for r in newer)
            )
    elif ctx.friend_records:
        parts.append(
            "## What you know about your friend (CiteMem quote-backed facts)\n\n"
            + "\n".join(_format_record_line(r) for r in ctx.friend_records[:50])
        )

    if ctx.relevant_facts and ctx.friend_profile:
        parts.append(
            "## Especially relevant right now (CiteMem retrieval)\n\n"
            + "\n".join(_format_record_line(r) for r in ctx.relevant_facts)
        )

    if ctx.past_summaries:
        lines = ["## Recent conversations together"]
        for s in reversed(ctx.past_summaries):
            lines.append(f"- (discussion: {temporal.bounds_label(s)}) {s['summary']}")
        parts.append("\n".join(lines))

    return "\n\n".join(parts)


def build_chat_messages(ctx: Context, new_user_message: str) -> list[dict]:
    messages: list[dict] = [{"role": "system", "content": build_system_prompt(ctx)}]
    for r in ctx.recent:
        messages.append(
            {"role": r["role"], "content": temporal.annotation(r) + "\n" + r["content"]}
        )
    messages.append({"role": "user", "content": new_user_message})
    return messages
