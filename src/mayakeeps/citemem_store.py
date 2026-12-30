"""CiteMem integration for MayaKeeps.

Replaces Maya's hand-rolled fact tables, peer cards, vector tables, and
incremental checkpointing with CiteMem (`citemem.Memory`):
- Quote-backed user facts (`subject="friend"`, `origin="user"`, `kind="fact"`, `status="asserted"`)
- Maya's durable & mutable inner-life state (`subject="maya"`, `origin="persona"`, `kind="hypothesis"`, `status="tentative"`)
- Automatic revision history (`history(subject, key)`) & explicit user verification (`verify(...)`)
- Dependency-tracked derived subject profiles (`summarize("friend")`, `summarize("maya")`) that
  auto-invalidate the instant an underlying memory is revised or refuted
- Zero-config lexical retrieval by default, upgrading automatically to hybrid retrieval when
  OpenAI (`text-embedding-3-small`) or Ollama embeddings are configured.
"""
from __future__ import annotations

import json
import math
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Callable, Optional

from citemem import (
    BudgetExceededError,
    CiteMemError,
    CompletionRequest,
    CompletionResponse,
    Memory,
    MemoryRecord,
    SnapshotConflictError,
    SummaryRequest,
    SummaryResponse,
    ValidationError,
    VerificationDecision,
    VerificationPolicyRequest,
    completion_response_schema,
    summary_response_schema,
)

from . import config, providers, temporal

# Canonical key aliases so extraction stays tidy without synonym sprawl.
CANONICAL_KEYS = {
    "name": "friend_name",
    "user_name": "friend_name",
    "their_name": "friend_name",
    "mom_name": "mother_name",
    "moms_name": "mother_name",
    "dad_name": "father_name",
    "dads_name": "father_name",
    "wife_name": "partner_name",
    "husband_name": "partner_name",
    "girlfriend_name": "partner_name",
    "boyfriend_name": "partner_name",
    "spouse_name": "partner_name",
    "partner": "partner_name",
    "kids": "children_names",
    "children": "children_names",
    "job": "works_at",
    "employer": "works_at",
    "occupation": "works_at",
    "company": "works_at",
    "city": "lives_in",
    "location": "lives_in",
    "home_city": "lives_in",
}

MUTABLE_SLOTS = frozenset(
    {
        "current_outfit",
        "current_hairstyle",
        "current_scent",
        "current_drink",
        "current_food",
        "current_activity",
        "current_location_in_home",
        "current_mood",
        "current_book",
    }
)

SELF_CANONICAL_KEYS = {
    "book_reading": "current_book",
    "currently_reading": "current_book",
    "reading": "current_book",
    "current_tea": "current_drink",
    "tea": "current_drink",
    "drink": "current_drink",
    "wearing": "current_outfit",
    "outfit": "current_outfit",
    "hairstyle": "current_hairstyle",
    "scent": "current_scent",
    "food": "current_food",
    "eating": "current_food",
    "activity": "current_activity",
    "mood": "current_mood",
    "city": "lives_in",
    "town": "lives_in",
}

_process_lock = threading.Lock()


def canonicalize_key(subject: str, key: str) -> str:
    clean = re.sub(r"[^a-z0-9_]+", "_", key.strip().lower()).strip("_")
    if not clean:
        return "note"
    if subject == "maya":
        return SELF_CANONICAL_KEYS.get(clean, clean)
    return CANONICAL_KEYS.get(clean, clean)


def approx_token_counter(text: str) -> int:
    """Explicit approximate token counter for CiteMem strict budgeting."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


def _verification_policy(request: VerificationPolicyRequest) -> VerificationDecision:
    """Explicit host verification policy: user confirmations promote asserted facts to verified."""
    if request["verifier"] != "user":
        return {"approved": False, "reason": "Only explicit user confirmation can verify personal memories."}
    if request["current"]["kind"] != "fact":
        return {"approved": False, "reason": "Only factual records can be verified."}
    if not any(e["origin"] in ("user", "tool") for e in request["evidence"]):
        return {"approved": False, "reason": "Verification requires user or tool evidence."}
    return {"approved": True, "reason": "Confirmed directly by the user in MayaKeeps."}


def _extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("Model response did not contain a JSON object")
    parsed = json.loads(text[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Expected top-level JSON object")
    return parsed


def _locate_exact_substring(source_text: str, candidate_quote: str) -> Optional[str]:
    """Return an exact verbatim substring of source_text matching candidate_quote, or None."""
    if not candidate_quote or not candidate_quote.strip():
        return None
    q = candidate_quote.strip()
    if q in source_text:
        return q
    # Try matching normalized curly quotes/whitespace back to exact original span.
    norm_src = temporal.norm_quote(source_text)
    norm_q = temporal.norm_quote(q)
    if not norm_q or norm_q not in norm_src:
        return None
    # Build regex allowing flexible whitespace and straight/curly quotes
    escaped = []
    for ch in q:
        if ch.isspace():
            escaped.append(r"\s+")
        elif ch in ("'", "\u2018", "\u2019"):
            escaped.append(r"['\u2018\u2019]")
        elif ch in ('"', "\u201c", "\u201d"):
            escaped.append(r'["\u201c\u201d]')
        else:
            escaped.append(re.escape(ch))
    match = re.search("".join(escaped), source_text, flags=re.IGNORECASE)
    return match.group(0) if match else None


def _build_extraction_messages(request: CompletionRequest) -> list[dict]:
    schema_hint = json.dumps(completion_response_schema(), indent=2)
    system = (
        "You are a precise quote-backed memory extractor for MayaKeeps (powered by CiteMem).\n"
        "Extract durable memories about the user (subject='friend') and Maya's own stated inner-life/state "
        "(subject='maya') from new_sources ONLY. Overlap sources are context-only.\n\n"
        "STRICT RULES:\n"
        "1. Return ONLY a valid JSON object matching the schema below — no markdown commentary.\n"
        "2. Set complete=true and processed_ids to the exact ordered list of source_id values from new_sources.\n"
        "3. Every change MUST cite at least one evidence item from new_sources whose subject matches the change.\n"
        "4. Every evidence quote MUST be an EXACT verbatim substring of that source's text.\n"
        "5. For subject='friend' (origin='user'):\n"
        "   - Extract durable facts: name, family, partner, pets, job, location, hobbies, health/routines, preferences, goals, projects.\n"
        "   - NEVER extract secrets, passwords, API keys, or one-off greetings.\n"
        "   - Use kind='fact', status='asserted' (or status='refuted' if the user explicitly retracts/cancels a prior fact).\n"
        "   - IMPORTANT: For kind='fact' and status='asserted', set `text` to the EXACT SAME verbatim quote as evidence[0].quote.\n"
        "   - Choose a clean snake_case key (e.g. friend_name, partner_name, works_at, lives_in, dog_name, favorite_coffee).\n"
        "6. For subject='maya' (origin='persona'):\n"
        "   - Extract Maya's durable traits (lives_in, favorite_tea) or mutable state (current_drink, current_book, current_mood, current_activity, current_outfit).\n"
        "   - ALWAYS use kind='hypothesis' and status='tentative' for origin='persona' sources.\n"
        "   - Still cite an exact verbatim quote from Maya's message.\n"
        "7. If updating an existing memory from `current`, set expected_revision to its current revision; otherwise 0.\n"
        "8. If nothing memorable was said in new_sources, return changes: [].\n\n"
        f"JSON Schema:\n{schema_hint}"
    )
    compact_req = {
        "namespace": request["namespace"],
        "new_sources": [
            {
                "source_id": s["source_id"],
                "subject": s["subject"],
                "origin": s["origin"],
                "text": s["text"],
            }
            for s in request["new_sources"]
        ],
        "overlap_context_only": [
            {"source_id": s["source_id"], "subject": s["subject"], "text": s["text"]}
            for s in request["overlap"]
        ],
        "current": [
            {
                "subject": r["subject"],
                "key": r["key"],
                "revision": r["revision"],
                "kind": r["kind"],
                "status": r["status"],
                "text": r["text"],
            }
            for r in request["current"]
        ],
    }
    return [
        {"role": "system", "content": system},
        {"role": "user", "content": json.dumps(compact_req, ensure_ascii=False)},
    ]


def _sanitize_changes(
    raw_changes: list[Any], request: CompletionRequest
) -> list[dict[str, Any]]:
    """Repair structural slips while strictly enforcing CiteMem's verbatim-evidence invariants."""
    new_by_id = {s["source_id"]: s for s in request["new_sources"]}
    all_by_id = {**{s["source_id"]: s for s in request["overlap"]}, **new_by_id}
    current_by_ident = {(r["subject"], r["key"]): r for r in request["current"]}

    valid: list[dict[str, Any]] = []
    seen_ident: set[tuple[str, str]] = set()

    for raw in raw_changes:
        if not isinstance(raw, dict):
            continue
        subject = str(raw.get("subject") or "").strip()
        raw_key = str(raw.get("key") or "").strip()
        if subject not in ("friend", "maya") or not raw_key:
            continue
        key = canonicalize_key(subject, raw_key)
        if (subject, key) in seen_ident:
            continue

        # Validate & repair evidence quotes against actual source text (never fabricate).
        ev_list = []
        seen_ev = set()
        for ev in raw.get("evidence") or []:
            if not isinstance(ev, dict):
                continue
            sid = str(ev.get("source_id") or "").strip()
            src = all_by_id.get(sid)
            if not src or src["subject"] != subject:
                continue
            exact = _locate_exact_substring(src["text"], str(ev.get("quote") or ""))
            if not exact:
                continue
            if (sid, exact) in seen_ev:
                continue
            seen_ev.add((sid, exact))
            ev_list.append({"source_id": sid, "quote": exact, "_src": src})

        # Must cite at least one new source
        fresh_ev = [e for e in ev_list if e["source_id"] in new_by_id]
        if not fresh_ev:
            continue

        existing = current_by_ident.get((subject, key))
        expected_rev = existing["revision"] if existing else 0

        # Respect CiteMem's epistemic & kind invariants
        all_user_or_tool = all(e["_src"]["origin"] in ("user", "tool") for e in ev_list)
        raw_status = str(raw.get("status") or "").strip()
        if existing:
            kind = existing["kind"]
        else:
            kind = "fact" if (subject == "friend" and all_user_or_tool) else "hypothesis"

        if kind == "fact":
            if not all_user_or_tool:
                continue
            status = "refuted" if raw_status == "refuted" else "asserted"
            if existing and existing["status"] == "verified" and status == "asserted":
                continue
            # CiteMem invariant: asserted facts must match a direct new evidence quote verbatim.
            if status == "asserted":
                text = fresh_ev[0]["quote"]
            else:
                text = str(raw.get("text") or fresh_ev[0]["quote"]).strip()
        else:
            status = "refuted" if (raw_status == "refuted" and all_user_or_tool) else "tentative"
            text = str(raw.get("text") or fresh_ev[0]["quote"]).strip()

        if not text:
            continue

        # Avoid stale timestamp rejections against existing revision
        if existing:
            if any(e["_src"]["observed_at"] <= existing["observed_at"] for e in ev_list):
                ev_list = [e for e in ev_list if e["_src"]["observed_at"] > existing["observed_at"]]
                fresh_ev = [e for e in ev_list if e["source_id"] in new_by_id]
                if not fresh_ev:
                    continue
                if kind == "fact" and status == "asserted":
                    text = fresh_ev[0]["quote"]
            if existing["text"] == text and existing["status"] == status:
                continue

        seen_ident.add((subject, key))
        valid.append(
            {
                "key": key,
                "subject": subject,
                "text": text,
                "kind": kind,
                "status": status,
                "expected_revision": expected_rev,
                "evidence": [{"source_id": e["source_id"], "quote": e["quote"]} for e in ev_list],
            }
        )
    return valid


def _completion_callback(
    chat_once_fn: Optional[Callable[[list[dict]], str]] = None,
) -> Callable[[CompletionRequest], CompletionResponse]:
    def _run(request: CompletionRequest) -> CompletionResponse:
        fn = chat_once_fn or providers.chat_once
        raw_text = fn(_build_extraction_messages(request))
        parsed = _extract_json_object(raw_text)
        # CiteMem validates the model's acknowledgement before advancing the checkpoint.
        if not isinstance(parsed.get("changes"), list):
            raise ValidationError("Expected a list of memory changes")
        parsed["changes"] = _sanitize_changes(parsed["changes"], request)
        return parsed

    return _run


def _summarizer_callback(
    chat_once_fn: Optional[Callable[[list[dict]], str]] = None,
) -> Callable[[SummaryRequest], SummaryResponse]:
    def _run(request: SummaryRequest) -> SummaryResponse:
        fn = chat_once_fn or providers.chat_once
        subject = request["subject"] or "user"
        active_records = [r for r in request["records"] if r["status"] != "refuted"]
        if not active_records:
            active_records = list(request["records"])
        schema_hint = json.dumps(summary_response_schema(), indent=2)
        if subject == "maya":
            role_hint = (
                "Distill Maya's durable inner-life profile (exclude momentary outfit/drink/mood changes) "
                "into 1-2 short, warm paragraphs written in second person ('You live...', 'You love...')."
            )
        else:
            role_hint = (
                "Distill what Maya knows about her friend into 1-3 concise, warm paragraphs written "
                "as natural memory notes (no bullet dumps, no invented details). Only include what is "
                "supported by the records."
            )
        system = (
            f"You are writing a CiteMem subject profile for subject='{subject}'.\n"
            f"{role_hint}\n"
            "Return ONLY a valid JSON object matching this schema:\n"
            f"{schema_hint}"
        )
        payload = [
            {
                "subject": r["subject"],
                "key": r["key"],
                "revision": r["revision"],
                "status": r["status"],
                "text": r["text"],
            }
            for r in active_records
        ]
        raw = fn(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ]
        )
        parsed = _extract_json_object(raw)
        text = str(parsed.get("text") or "").strip()
        if not text:
            # Graceful fallback if model returned prose directly
            text = raw.strip()
        based_on = [
            {"subject": r["subject"], "key": r["key"], "revision": r["revision"]}
            for r in request["records"]
        ]
        return {"complete": True, "text": text, "based_on": based_on}

    return _run


def open_memory(
    *,
    path: Optional[Path] = None,
    namespace: Optional[str] = None,
    completion: Optional[Callable[[CompletionRequest], CompletionResponse]] = None,
    summarizer: Optional[Callable[[SummaryRequest], SummaryResponse]] = None,
    embedder: Optional[Callable[[str], list[float]]] = None,
    embedder_name: Optional[str] = None,
) -> tuple[Memory, str]:
    """Open a configured CiteMem Memory handle plus its active retrieval mode."""
    db_path = Path(path) if path is not None else config.MEMORY_DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    ns = namespace or config.MEMORY_NAMESPACE

    if embedder is None:
        emb_fn, emb_name, retrieval_mode = providers.active_embedder()
    else:
        emb_fn = embedder
        emb_name = embedder_name or "custom-embedder"
        retrieval_mode = "hybrid"

    mem = Memory(
        db_path,
        ns,
        completion=completion or _completion_callback(),
        token_counter=approx_token_counter,
        counter_name="approx-chars-div-4",
        verification_policy=_verification_policy,
        summarizer=summarizer or _summarizer_callback(),
        embedder=emb_fn,
        embedder_name=emb_name,
        wal=True,
    )
    return mem, retrieval_mode


def ingest_message(
    msg_id: int,
    role: str,
    content: str,
    created_at: str,
    *,
    path: Optional[Path] = None,
) -> bool:
    """Ingest a chat turn into CiteMem with exact provenance metadata."""
    text = (content or "").strip()
    if not text:
        return False
    subject = "friend" if role == "user" else "maya"
    origin = "user" if role == "user" else "persona"
    observed_at = temporal.to_unix_ts(created_at)
    mem, _ = open_memory(path=path)
    try:
        return mem.ingest(
            f"msg:{msg_id}",
            text,
            subject=subject,
            origin=origin,
            observed_at=observed_at,
        )
    finally:
        mem.close()


def ingest_document(
    filename: str,
    text: str,
    *,
    subject: str = "friend",
    chunk_size: int = 3500,
    path: Optional[Path] = None,
) -> dict[str, Any]:
    """Ingest a user-uploaded document (PDF, DOCX, TXT, MD, etc.) into CiteMem as chunked sources."""
    cleaned = (text or "").strip()
    if not cleaned:
        raise ValueError("Document contained no extractable text.")
    subj = "maya" if subject == "maya" else "friend"
    safe_name = re.sub(r"[^a-zA-Z0-9._-]+", "_", Path(filename or "document").name)[:48] or "document"
    doc_id = f"{int(time.time())}-{safe_name}"

    # Split cleanly on paragraph boundaries into chunks suitable for verbatim-quote extraction
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    chunks: list[str] = []
    buf: list[str] = []
    buf_len = 0
    for para in paragraphs:
        if len(para) > chunk_size:
            if buf:
                chunks.append("\n\n".join(buf))
                buf, buf_len = [], 0
            for i in range(0, len(para), chunk_size):
                chunks.append(para[i : i + chunk_size])
            continue
        if buf_len + len(para) + 2 > chunk_size and buf:
            chunks.append("\n\n".join(buf))
            buf, buf_len = [para], len(para)
        else:
            buf.append(para)
            buf_len += len(para) + 2
    if buf:
        chunks.append("\n\n".join(buf))

    now_ts = time.time()
    mem, _ = open_memory(path=path)
    ingested = 0
    try:
        for idx, chunk in enumerate(chunks, start=1):
            source_id = f"doc:{doc_id}:p{idx}"
            if mem.ingest(
                source_id,
                f"[Uploaded file: {safe_name} (part {idx}/{len(chunks)})]\n{chunk}",
                subject=subj,
                origin="user",
                observed_at=now_ts,
            ):
                ingested += 1
    finally:
        mem.close()

    return {
        "filename": safe_name,
        "chunks_ingested": ingested,
        "total_chunks": len(chunks),
        "chars": len(cleaned),
        "subject": subj,
    }


def process_pending_once(*, path: Optional[Path] = None, max_sources: int = 24) -> dict[str, Any]:
    """Process one incremental CiteMem batch, refresh stale profiles, and index embeddings."""
    with _process_lock:
        mem, retrieval_mode = open_memory(path=path)
        try:
            processed = 0
            try:
                processed = mem.process_pending(max_sources=max_sources, overlap=4, max_current=40)
            except SnapshotConflictError:
                processed = mem.process_pending(max_sources=max_sources, overlap=4, max_current=40)

            profiles_refreshed = 0
            all_current = mem.retrieve("")
            existing_arts = {
                (a["kind"], a["subject"]): a for a in mem.artifacts(include_stale=True)
            }
            for subj in ("friend", "maya"):
                subj_recs = [
                    r
                    for r in all_current
                    if r["subject"] == subj
                    and r["status"] != "refuted"
                    and (subj != "maya" or r["key"] not in MUTABLE_SLOTS)
                ]
                if not subj_recs:
                    continue
                art = existing_arts.get(("subject_profile", subj))
                if art is None or art["stale"]:
                    try:
                        mem.summarize(subject=subj, key=subj, kind="subject_profile", max_records=64)
                        profiles_refreshed += 1
                    except (CiteMemError, ValueError) as exc:
                        print(f"(citemem: {subj} profile refresh skipped: {exc})", file=sys.stderr)

            indexed = 0
            if retrieval_mode == "hybrid" and mem.embedder is not None:
                try:
                    indexed = mem.index_embeddings(max_records=64)
                except Exception as exc:
                    print(f"(citemem: embedding index deferred: {exc})", file=sys.stderr)

            return {
                "processed_sources": processed,
                "profiles_refreshed": profiles_refreshed,
                "embeddings_indexed": indexed,
                "retrieval_mode": retrieval_mode,
            }
        finally:
            mem.close()


def drain_pending(*, path: Optional[Path] = None, max_rounds: int = 12) -> int:
    """Drain pending CiteMem sources up to a bounded cap (used at session close)."""
    total = 0
    for _ in range(max_rounds):
        res = process_pending_once(path=path)
        if res["processed_sources"] == 0:
            break
        total += res["processed_sources"]
    return total


def gather_memory(query: str, *, path: Optional[Path] = None) -> dict[str, Any]:
    """Retrieve CiteMem profiles, records, query-relevant hits, and freshness metadata."""
    mem, retrieval_mode = open_memory(path=path)
    try:
        all_records = mem.retrieve("", mode="lexical")
        # Attempt hybrid retrieval if embedder is configured & indexed; fall back cleanly to lexical.
        effective_mode = retrieval_mode
        relevant: list[MemoryRecord] = []
        if query.strip():
            try:
                relevant = mem.retrieve(query, mode=retrieval_mode)  # type: ignore[arg-type]
            except Exception:
                effective_mode = "lexical"
                relevant = mem.retrieve(query, mode="lexical")

        # Also query CiteMem's strict budgeted context metadata for observability.
        try:
            ctx_meta = mem.context(
                query,
                budget=config.MEMORY_CONTEXT_BUDGET,
                include_artifacts=True,
                mode=effective_mode,  # type: ignore[arg-type]
            )
        except Exception:
            ctx_meta = mem.context(
                query,
                budget=config.MEMORY_CONTEXT_BUDGET,
                include_artifacts=True,
                mode="lexical",
            )
            effective_mode = "lexical"

        artifacts = mem.artifacts(include_stale=True)
        friend_profile = next(
            (a for a in artifacts if a["kind"] == "subject_profile" and a["subject"] == "friend" and not a["stale"]),
            None,
        )
        maya_profile = next(
            (a for a in artifacts if a["kind"] == "subject_profile" and a["subject"] == "maya" and not a["stale"]),
            None,
        )

        friend_records = [
            r for r in all_records if r["subject"] == "friend" and r["status"] != "refuted"
        ]
        maya_records = [
            r for r in all_records if r["subject"] == "maya" and r["status"] != "refuted"
        ]
        maya_durable = [r for r in maya_records if r["key"] not in MUTABLE_SLOTS]
        maya_mutable = [r for r in maya_records if r["key"] in MUTABLE_SLOTS]

        relevant_friend = [
            r for r in relevant if r["subject"] == "friend" and r["status"] != "refuted"
        ][: config.TOP_K_RELEVANT_FACTS]

        return {
            "latest_refutation": max(
                (r["observed_at"] for r in all_records if r["status"] == "refuted"),
                default=None,
            ),
            "friend_profile": friend_profile,
            "maya_profile": maya_profile,
            "friend_records": friend_records,
            "maya_durable": maya_durable,
            "maya_mutable": maya_mutable,
            "relevant_facts": relevant_friend,
            "retrieval_mode": effective_mode,
            "citemem_meta": {
                "namespace": ctx_meta["namespace"],
                "checkpoint": ctx_meta["checkpoint"],
                "pending": ctx_meta["pending"],
                "stale_artifacts": ctx_meta["stale_artifacts"],
                "unindexed_records": ctx_meta["unindexed_records"],
                "degraded": ctx_meta["degraded"],
            },
        }
    finally:
        mem.close()


def list_memories(*, subject: Optional[str] = None, include_refuted: bool = False, path: Optional[Path] = None) -> list[dict]:
    mem, _ = open_memory(path=path)
    try:
        records = mem.retrieve("", mode="lexical")
        out = []
        for r in records:
            if subject and r["subject"] != subject:
                continue
            if not include_refuted and r["status"] == "refuted":
                continue
            out.append(dict(r))
        return out
    finally:
        mem.close()


def memory_history(subject: str, key: str, *, path: Optional[Path] = None) -> list[dict]:
    mem, _ = open_memory(path=path)
    try:
        return [dict(r) for r in mem.history(subject, key)]
    finally:
        mem.close()


def save_profile_note(text: str, revision: int) -> dict:
    """Store the user's own profile separately from generated summaries."""
    text = text.strip()
    if not text or len(text) > 1000:
        raise ValueError("Enter a profile of 1 to 1000 characters.")
    mem, _ = open_memory()
    try:
        history = mem.history("friend", "personal_profile")
        current = history[-1] if history else {}
        if current.get("revision", 0) != revision:
            raise ValueError("Your profile changed. Reopen Memories before editing.")
        now = max(time.time(), current.get("observed_at", 0) + 1)
        source = f"profile:{time.time_ns()}"
        mem.ingest(source, text, subject="friend", origin="user", observed_at=now)
        return dict(mem.revise({
            "subject": "friend", "key": "personal_profile", "text": text,
            "kind": "fact", "status": "asserted", "expected_revision": revision,
            "evidence": [{"source_id": source, "quote": text}],
        }))
    finally:
        mem.close()


def verify_memory(subject: str, key: str, *, reason: str = "Confirmed by user", path: Optional[Path] = None) -> dict:
    mem, _ = open_memory(path=path)
    try:
        hist = mem.history(subject, key)
        if not hist:
            raise ValidationError(f"Memory '{subject}:{key}' not found.")
        current = hist[-1]
        evidence = [{"source_id": e["source_id"], "quote": e["quote"]} for e in current["evidence"]]
        verified = mem.verify(
            subject,
            key,
            expected_revision=current["revision"],
            evidence=evidence,
            verifier="user",
            reason=reason or "Confirmed by user",
        )
        return dict(verified)
    finally:
        mem.close()


def refute_memory(
    subject: str,
    key: str,
    *,
    expected_revision: int | None = None,
    reason: str = "User marked this memory as no longer accurate.",
    path: Optional[Path] = None,
) -> dict:
    """Refute a memory with a fresh user-origin correction source (preserves CiteMem provenance)."""
    mem, _ = open_memory(path=path)
    try:
        hist = mem.history(subject, key)
        if not hist:
            raise ValidationError(f"Memory '{subject}:{key}' not found.")
        current = hist[-1]
        if expected_revision is not None and current["revision"] != expected_revision:
            raise ValueError("Memory has changed. Review its latest revision first.")
        now_ts = max(time.time(), current["observed_at"] + 1.0)
        corr_id = f"user-correction:{subject}:{key}:{int(now_ts * 1000)}"
        corr_text = f"Correction: forget/refute {key} — {reason.strip()}"
        mem.ingest(
            corr_id,
            corr_text,
            subject=subject,
            origin="user",
            observed_at=now_ts,
        )
        revised = mem.revise(
            {
                "subject": subject,
                "key": key,
                "text": corr_text,
                "kind": current["kind"],
                "status": "refuted",
                "expected_revision": current["revision"],
                "evidence": [{"source_id": corr_id, "quote": corr_text}],
            }
        )
        return dict(revised)
    finally:
        mem.close()


def memory_status(*, path: Optional[Path] = None) -> dict[str, Any]:
    mem, retrieval_mode = open_memory(path=path)
    try:
        all_recs = mem.retrieve("", mode="lexical")
        sources = mem.sources()
        pending = sum(1 for s in sources if s["seq"] > mem.checkpoint)
        artifacts = mem.artifacts(include_stale=True)
        emb_status = mem.embedding_status()
        active_friend = [r for r in all_recs if r["subject"] == "friend" and r["status"] != "refuted"]
        active_maya = [r for r in all_recs if r["subject"] == "maya" and r["status"] != "refuted"]
        verified_count = sum(1 for r in active_friend if r["status"] == "verified")
        refuted_count = sum(1 for r in all_recs if r["status"] == "refuted")
        return {
            "engine": "citemem",
            "schema_version": mem.schema_version,
            "namespace": mem.namespace,
            "checkpoint": mem.checkpoint,
            "total_sources": len(sources),
            "pending_sources": pending,
            "friend_facts": len(active_friend),
            "maya_notes": len(active_maya),
            "verified_facts": verified_count,
            "refuted_memories": refuted_count,
            "retrieval_mode": retrieval_mode,
            "embedding": providers.active_embedding_info(),
            "embedding_status": dict(emb_status),
            "profiles": [
                {
                    "kind": a["kind"],
                    "subject": a["subject"],
                    "version": a["version"],
                    "stale": a["stale"],
                    "invalidated_reason": a["invalidated_reason"],
                    "dependency_count": len(a["dependencies"]),
                    "text": a["text"],
                }
                for a in artifacts
            ],
        }
    finally:
        mem.close()
