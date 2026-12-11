"""Read-time temporal grounding. Never alter stored text or infer a naive zone."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo


def _detect_zone_name() -> str:
    env_tz = (os.environ.get("MAYAKEEPS_TIMEZONE") or "").strip()
    if env_tz:
        return env_tz
    try:
        import tzlocal
        name = tzlocal.get_localzone_name()
        if name:
            ZoneInfo(name)
            return name
    except Exception:
        pass
    return "UTC"


ZONE_NAME = _detect_zone_name()
ZONE = ZoneInfo(ZONE_NAME)


def policy_text() -> str:
    return (
        f"Temporal grounding: {ZONE_NAME} (DST-aware). Each message timestamp is its "
        "discussion time, not necessarily the event time. Resolve today/yesterday/tomorrow "
        "against the owning message only, never processing time or another turn. Use absolute "
        "dates for events in summaries where supported. Bare weekdays and 'next' weekdays "
        "are ambiguous: do not guess an occurrence. Missing/naive timestamps have unknown "
        "timezone; retain uncertainty. Distinguish event time, discussion time, and when "
        "a fact was learned; learning/summary generation does not date an event. "
        "Keep source quotes verbatim, without timestamp annotations."
    )


POLICY = policy_text()


def norm_quote(text: str) -> str:
    """Normalize curly quotes/apostrophes and whitespace for quote matching."""
    text = (
        text.replace("\u2018", "'")
        .replace("\u2019", "'")
        .replace("\u201c", '"')
        .replace("\u201d", '"')
    )
    return " ".join(text.lower().split())


def now() -> datetime:
    return datetime.now(ZONE)


def clock_context() -> str:
    return (
        "<current-time>\nCurrent request time: "
        + label(now())
        + ". This clock is refreshed for each request. Historical relative words "
        "remain anchored to their owning messages, not this clock.\n</current-time>"
    )


def refresh_clock(messages: list[dict]) -> list[dict]:
    """Copy request messages; refresh only clock blocks, never conversation text."""
    result, found = [], False
    clock = clock_context()
    for message in messages:
        m = dict(message)
        if m.get("role") == "system" and isinstance(m.get("content"), str):
            if "<current-time>" in m["content"]:
                m["content"] = re.sub(
                    r"<current-time>.*?</current-time>", lambda _: clock, m["content"], flags=re.S
                )
                found = True
        result.append(m)
    if not found:
        system = next(
            (m for m in result if m.get("role") == "system" and isinstance(m.get("content"), str)),
            None,
        )
        if system is not None:
            system["content"] += "\n\n" + clock
        else:
            result.insert(0, {"role": "system", "content": clock})
    return result


def aware(value):
    try:
        dt = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return dt if dt.tzinfo is not None and dt.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def local(value):
    dt = aware(value)
    return dt.astimezone(ZONE) if dt is not None else None


def label(value) -> str:
    dt = local(value)
    return (
        f"{dt.isoformat(timespec='seconds')} ({dt.strftime('%A')}, {ZONE_NAME})"
        if dt is not None
        else f"date/time unknown (missing, invalid or naive timestamp: {value!r})"
    )


def to_unix_ts(value) -> float:
    dt = aware(value)
    if dt is None:
        return datetime.now(timezone.utc).timestamp()
    return dt.astimezone(timezone.utc).timestamp()


def relative_dates(text: str, timestamp) -> dict[str, str]:
    dt = local(timestamp)
    if dt is None or re.search(r"\b(?:said|told|quoted|wrote)\b", text, re.I):
        return {}
    hints = {
        word: (dt.date() + timedelta(days=offset)).isoformat()
        for word, offset in (("yesterday", -1), ("today", 0), ("tomorrow", 1))
        if re.search(r"\b" + word + r"\b", text, re.I)
    }
    for weekday, name in enumerate(
        ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    ):
        if re.search(r"\blast\s+" + name + r"\b", text, re.I):
            days = (dt.weekday() - weekday) % 7 or 7
            hints["last " + name] = (dt.date() - timedelta(days=days)).isoformat()
    numbers = {
        word: n
        for n, word in enumerate(
            "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
        )
    }
    for match in re.finditer(r"\bin (\d+|" + "|".join(numbers) + r") (days?|weeks?)\b", text, re.I):
        count, unit = match.groups()
        days = int(count) if count.isdigit() else numbers[count.lower()]
        if unit.lower().startswith("week"):
            days *= 7
        if days <= 3660:
            hints[match.group(0)] = (dt.date() + timedelta(days=days)).isoformat()
    return hints


def source_message(quote: str, transcript: list[dict]):
    if not quote or not norm_quote(quote):
        return None
    nq = norm_quote(quote)
    matches = [
        dict(m)
        for m in transcript
        if m["role"] == "user" and nq in norm_quote(m["content"])
    ]
    return matches[0] if len(matches) == 1 else None


def grounded_date(candidate, quote, transcript):
    source = source_message(quote, transcript)
    if source is None:
        return None
    text = quote
    if len([s for s in re.split(r"[.!?;]+", text) if s.strip()]) > 1:
        return None
    explicit = set(re.findall(r"\b\d{4}-\d{2}-\d{2}\b", text))
    if explicit:
        return explicit.pop() if len(explicit) == 1 else None
    named = re.findall(
        r"\b(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?\b",
        text,
        re.I,
    )
    if named:
        from . import timeparse

        anchor = local(source.get("created_at"))
        if not anchor or len(named) != 1:
            return None
        phrase = named[0]
        has_year = bool(re.search(r"\b\d{4}\b", phrase))
        if not has_year:
            phrase += f" {anchor.year}"
        parsed = timeparse.parse(phrase, reference=anchor)
        if parsed and not has_year and parsed.date() < anchor.date():
            if not re.search(r"\b(?:is|will|upcoming|next)\b", text, re.I):
                return None
            try:
                parsed = parsed.replace(year=anchor.year + 1)
            except ValueError:
                return None
        return parsed.date().isoformat() if parsed else None
    if re.search(r"\b(?:booked|scheduled|discussed|mentioned|said|told|wrote)\b", text, re.I):
        return None
    hints = relative_dates(text, source.get("created_at"))
    dates = set(hints.values())
    if len(dates) == 1:
        return dates.pop()
    return None


def grounded_reminder(candidate, quote, transcript):
    try:
        dt = datetime.fromisoformat(candidate)
    except (ValueError, TypeError):
        return None
    wall = dt.astimezone(ZONE) if dt.tzinfo is not None else dt
    day = grounded_date(wall.date().isoformat(), quote, transcript)
    if day is None:
        return None
    try:
        date = datetime.strptime(day, "%Y-%m-%d")
        wall = wall.replace(year=date.year, month=date.month, day=date.day, tzinfo=ZONE)
    except ValueError:
        return None
    if not unambiguous_wall(wall):
        return None
    return wall.isoformat()


def unambiguous_wall(dt: datetime) -> bool:
    wall = dt.replace(tzinfo=ZONE, fold=0)
    return (
        wall.utcoffset() == wall.replace(fold=1).utcoffset()
        and wall.astimezone(timezone.utc).astimezone(ZONE).replace(tzinfo=None)
        == wall.replace(tzinfo=None)
    )


def annotation(message) -> str:
    m = dict(message)
    hints = relative_dates(m.get("content", ""), m.get("created_at"))
    hint = "; " + ", ".join(f"{k}={v}" for k, v in hints.items()) if hints else ""
    return f"[discussion: {label(m.get('created_at'))}{hint}]"


def conversation_bounds(messages, started_at=None) -> dict:
    rows = [dict(m) for m in messages]
    instants = [aware(m.get("created_at")) for m in rows]
    known = sorted(dt.astimezone(timezone.utc) for dt in instants if dt is not None)
    source = (
        "messages"
        if known and len(known) == len(rows)
        else "partial messages"
        if known
        else "unknown"
    )
    if not rows and aware(started_at) is not None:
        known = [aware(started_at).astimezone(timezone.utc)]
        source = "session start metadata"
    return {
        "conversation_started_at": known[0].isoformat() if known else None,
        "conversation_ended_at": known[-1].isoformat() if known else None,
        "bounds_source": source,
    }


def bounds_label(session) -> str:
    s = dict(session)
    start, end = s.get("conversation_started_at"), s.get("conversation_ended_at")
    source = s.get("bounds_source", "unknown")
    if not start and not end:
        return "conversation date unknown"
    return f"{label(start)} through {label(end)}; bounds: {source}"


def format_transcript(messages) -> str:
    roles = {"user": "User", "assistant": "Maya"}
    return POLICY + "\n\n" + "\n".join(
        f"{annotation(m)}\n{roles.get(m['role'], m['role'])}: {m['content']}" for m in messages
    )
