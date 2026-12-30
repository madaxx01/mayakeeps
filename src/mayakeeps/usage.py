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

# Estimated API pricing in USD per 1,000,000 tokens:
# (input_per_m, cached_input_per_m, output_per_m)
# Subscriptions (ChatGPT plan) and local models (Ollama / OpenAI-compatible) are $0.00 API cost.
MODEL_PRICING_PER_M: dict[str, tuple[float, float, float]] = {
    # OpenAI chat & reasoning
    "gpt-5": (1.25, 0.125, 10.00),
    "gpt-5-mini": (0.25, 0.025, 2.00),
    "gpt-5-nano": (0.05, 0.005, 0.40),
    "gpt-4.1": (2.00, 0.50, 8.00),
    "gpt-4.1-mini": (0.40, 0.10, 1.60),
    "gpt-4.1-nano": (0.10, 0.025, 0.40),
    "gpt-4o": (2.50, 1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "o3": (2.00, 0.50, 8.00),
    "o4-mini": (1.10, 0.275, 4.40),
    # OpenAI Realtime & Embeddings
    "gpt-realtime": (4.00, 0.40, 16.00),
    "gpt-realtime-mini": (0.60, 0.06, 2.40),
    "text-embedding-3-small": (0.02, 0.02, 0.00),
    "text-embedding-3-large": (0.13, 0.13, 0.00),
    # Google Gemini
    "gemini-2.5-pro": (1.25, 0.3125, 10.00),
    "gemini-2.5-flash": (0.30, 0.075, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.025, 0.40),
    "gemini-2.0-flash": (0.10, 0.025, 0.40),
}

_ZERO_COST_PROVIDERS = {"chatgpt", "ollama", "openai-compatible", "local"}


def lookup_pricing(provider: str, model: str) -> tuple[tuple[float, float, float] | None, str]:
    """Return ((input_per_m, cached_per_m, output_per_m) | None, billing_mode)."""
    prov = (provider or "").strip().lower()
    if prov == "chatgpt":
        return (0.0, 0.0, 0.0), "subscription"
    if prov in ("ollama", "openai-compatible", "local"):
        return (0.0, 0.0, 0.0), "local"
    mid = (model or "").strip().lower()
    if mid in MODEL_PRICING_PER_M:
        return MODEL_PRICING_PER_M[mid], "api"
    # Longest prefix match (e.g. "gpt-4.1-mini-2025-04-14" -> "gpt-4.1-mini")
    for prefix in sorted(MODEL_PRICING_PER_M, key=len, reverse=True):
        if mid.startswith(prefix):
            return MODEL_PRICING_PER_M[prefix], "api"
    return None, "api"


def estimate_row_cost(row: dict) -> tuple[float | None, float | None, float | None, str]:
    """Return (total_usd, input_usd, output_usd, billing_mode) for a single usage row."""
    rates, billing_mode = lookup_pricing(row.get("provider", ""), row.get("model", ""))
    if rates is None:
        return None, None, None, billing_mode
    if billing_mode in ("subscription", "local"):
        return 0.0, 0.0, 0.0, billing_mode
    inp = row.get("input_tokens")
    out = row.get("output_tokens")
    if inp is None and out is None:
        return None, None, None, billing_mode
    inp = inp or 0
    out = out or 0
    cached = min(inp, row.get("cached_input_tokens") or 0)
    uncached = max(0, inp - cached)
    in_rate, cached_rate, out_rate = rates
    in_cost = (uncached * in_rate + cached * cached_rate) / 1_000_000.0
    out_cost = (out * out_rate) / 1_000_000.0
    return in_cost + out_cost, in_cost, out_cost, billing_mode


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
    total_cost = 0.0
    in_cost_sum = 0.0
    out_cost_sum = 0.0
    priced_calls = 0
    unpriced_calls = 0
    modes = set()
    for r in rows:
        c_tot, c_in, c_out, mode = estimate_row_cost(r)
        modes.add(mode)
        if c_tot is None:
            unpriced_calls += 1
        else:
            priced_calls += 1
            total_cost += c_tot
            in_cost_sum += c_in or 0.0
            out_cost_sum += c_out or 0.0
    result["estimated_cost_usd"] = round(total_cost, 6) if (rows and priced_calls > 0) else (0.0 if not rows else None)
    result["input_cost_usd"] = round(in_cost_sum, 6) if (rows and priced_calls > 0) else (0.0 if not rows else None)
    result["output_cost_usd"] = round(out_cost_sum, 6) if (rows and priced_calls > 0) else (0.0 if not rows else None)
    result["unpriced_calls"] = unpriced_calls
    result["billing_mode"] = (
        next(iter(modes)) if len(modes) == 1 else ("mixed" if len(modes) > 1 else "none")
    )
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
