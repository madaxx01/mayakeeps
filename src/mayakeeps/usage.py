"""Provider-reported token usage telemetry."""
from collections import defaultdict
from contextlib import closing, contextmanager
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from functools import wraps
import sqlite3
import uuid

from . import temporal

_context = ContextVar("mayakeeps_usage", default=None)


@contextmanager
def scope(conn, session_id, purpose):
    try:
        path = conn.execute("PRAGMA database_list").fetchone()[2]
        value = (path, session_id, purpose) if path else None
    except Exception:
        value = None
    token = _context.set(value)
    try:
        yield
    finally:
        _context.reset(token)


def for_session(purpose):
    def decorate(fn):
        @wraps(fn)
        def wrapped(conn, session_id, *args, **kwargs):
            with scope(conn, session_id, purpose):
                return fn(conn, session_id, *args, **kwargs)

        return wrapped

    return decorate


class _BoundStream:
    def __init__(self, source, context):
        self.source, self.context = iter(source), context

    def __iter__(self):
        return self

    def __next__(self):
        token = _context.set(self.context)
        try:
            return next(self.source)
        finally:
            _context.reset(token)

    def close(self):
        token = _context.set(self.context)
        try:
            if hasattr(self.source, "close"):
                self.source.close()
        finally:
            _context.reset(token)


def bind_stream(source, conn, session_id, purpose):
    with scope(conn, session_id, purpose):
        return _BoundStream(source, _context.get())


def _count(value):
    return value if type(value) is int and value >= 0 else None


class Request:
    def __init__(self, provider, model):
        self.context = _context.get()
        self.request_id = uuid.uuid4().hex
        self.timestamp = datetime.now(timezone.utc).isoformat()
        self.provider, self.model = provider, model
        self.response_id = None
        self.counts = {}
        self.status = "success"

    def observe(self, data, response_id=None):
        try:
            if response_id:
                self.response_id = response_id
            for name in ("input_tokens", "output_tokens", "total_tokens"):
                value = _count(data.get(name))
                if value is not None:
                    self.counts[name] = value
            for name, detail, key in (
                ("cached_input_tokens", "input_tokens_details", "cached_tokens"),
                ("reasoning_tokens", "output_tokens_details", "reasoning_tokens"),
            ):
                value = _count((data.get(detail) or {}).get(key))
                if value is not None:
                    self.counts[name] = value
            if all(k in self.counts for k in ("input_tokens", "output_tokens")):
                self.counts["total_tokens"] = (
                    self.counts["input_tokens"] + self.counts["output_tokens"]
                )
        except Exception:
            pass

    def save(self):
        if self.context is None:
            return
        path, sid, purpose = self.context
        names = (
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "cached_input_tokens",
            "reasoning_tokens",
        )
        try:
            with closing(sqlite3.connect(path, timeout=0.1)) as conn, conn:
                conn.execute(
                    "INSERT OR IGNORE INTO usage_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        self.request_id,
                        self.response_id,
                        sid,
                        self.timestamp,
                        purpose,
                        self.provider,
                        self.model,
                        self.status,
                        *(self.counts.get(k) for k in names),
                    ),
                )
        except Exception:
            pass


def totals(rows):
    result = {"requests": len(rows)}
    for key in (
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "cached_input_tokens",
        "reasoning_tokens",
    ):
        known = [r[key] for r in rows if r[key] is not None]
        result[key] = sum(known) if known else None
    result["unknown_calls"] = sum(
        any(r[k] is None for k in ("input_tokens", "output_tokens", "total_tokens")) for r in rows
    )
    result["coverage"] = (
        "empty"
        if not rows
        else "unavailable"
        if all(result[k] is None for k in ("input_tokens", "output_tokens", "total_tokens"))
        else "incomplete"
        if result["unknown_calls"]
        else "complete"
    )
    result["statuses"] = {
        s: sum(r["status"] == s for r in rows) for s in ("success", "error", "aborted")
    }
    return result


def _breakdown(rows):
    purposes, models, kinds = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in rows:
        purposes[row["purpose"]].append(row)
        models[(row["provider"], row["model"])].append(row)
        kind = (
            "embeddings"
            if row["purpose"].startswith("embedding")
            else "conversation"
            if row["purpose"] == "conversation"
            else "background"
        )
        kinds[kind].append(row)
    return {
        "totals": totals(rows),
        "by_purpose": {k: totals(v) for k, v in purposes.items()},
        "by_kind": {k: totals(kinds[k]) for k in ("conversation", "background", "embeddings")},
        "by_model": [{"provider": k[0], "model": k[1], **totals(v)} for k, v in models.items()],
    }


def report(conn, session_id, now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(temporal.ZONE)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=now.weekday())
    end = start + timedelta(days=7)
    rows = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM usage_events WHERE timestamp >= ? AND timestamp < ?",
            (start.astimezone(timezone.utc).isoformat(), end.astimezone(timezone.utc).isoformat()),
        )
    ]
    session = (
        [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM usage_events WHERE session_id = ?", (session_id,)
            )
        ]
        if session_id is not None
        else []
    )
    week = _breakdown(rows)
    week.update(start=start.isoformat(), end=end.isoformat())
    daily = defaultdict(list)
    for row in rows:
        daily[
            datetime.fromisoformat(row["timestamp"]).astimezone(temporal.ZONE).date().isoformat()
        ].append(row)
    week["daily"] = [
        {
            "date": (start + timedelta(days=i)).date().isoformat(),
            **totals(daily[(start + timedelta(days=i)).date().isoformat()]),
        }
        for i in range(7)
    ]
    first = conn.execute("SELECT MIN(timestamp) FROM usage_events").fetchone()[0]
    return {
        "timezone": temporal.ZONE_NAME,
        "tracking_since": first,
        "session": {"id": session_id, **_breakdown(session)},
        "week": week,
    }


@contextmanager
def request(provider, model):
    call = Request(provider, model)
    try:
        yield call
    except BaseException as exc:
        call.status = "error" if isinstance(exc, Exception) else "aborted"
        raise
    finally:
        call.save()
