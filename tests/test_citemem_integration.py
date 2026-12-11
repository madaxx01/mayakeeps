"""End-to-end tests for MayaKeeps' CiteMem memory integration."""
from __future__ import annotations

import json
import time

import pytest

from mayakeeps import citemem_store, config, db, memory


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "mayakeeps.db")
    monkeypatch.setattr(config, "MEMORY_DB_PATH", tmp_path / "mayakeeps_memory.db")
    monkeypatch.setattr(config, "EMBEDDING_PROVIDER", "lexical")
    return tmp_path


def test_citemem_full_lifecycle_quotes_verify_refute_and_invalidation(isolated_env, monkeypatch):
    """Ingest -> extract -> profile -> verify -> revise/refute -> profile auto-invalidates."""
    def fake_chat_once(messages):
        system = messages[0]["content"]
        payload = json.loads(messages[1]["content"])
        if "CiteMem subject profile" in system:
            subj = "maya" if "subject='maya'" in system else "friend"
            return json.dumps({
                "complete": True,
                "text": f"Distilled profile for {subj} based on {len(payload)} memories.",
                "based_on": [
                    {"subject": r["subject"], "key": r["key"], "revision": r["revision"]}
                    for r in payload
                ],
            })

        # Extraction pass
        changes = []
        for src in payload["new_sources"]:
            if src["subject"] == "friend" and "Portland" in src["text"]:
                changes.append({
                    "key": "city",  # should canonicalize -> lives_in
                    "subject": "friend",
                    "text": "I just moved to Portland",
                    "kind": "fact",
                    "status": "asserted",
                    "expected_revision": 0,
                    "evidence": [{"source_id": src["source_id"], "quote": "I just moved to Portland"}],
                })
                # Hallucinated quote — MUST be rejected by sanitizer!
                changes.append({
                    "key": "fake_pet",
                    "subject": "friend",
                    "text": "I own a purple giraffe",
                    "kind": "fact",
                    "status": "asserted",
                    "expected_revision": 0,
                    "evidence": [{"source_id": src["source_id"], "quote": "I own a purple giraffe"}],
                })
            if src["subject"] == "maya" and "earl grey" in src["text"]:
                changes.append({
                    "key": "tea",  # should canonicalize -> current_drink
                    "subject": "maya",
                    "text": "Sipping hot earl grey tea",
                    "kind": "hypothesis",
                    "status": "tentative",
                    "expected_revision": 0,
                    "evidence": [{"source_id": src["source_id"], "quote": "sipping hot earl grey"}],
                })
        return json.dumps({
            "complete": True,
            "processed_ids": [s["source_id"] for s in payload["new_sources"]],
            "changes": changes,
        })

    monkeypatch.setattr(citemem_store.providers, "chat_once", fake_chat_once)

    conn = db.get_conn()
    try:
        sid = db.start_session(conn)
        m1, ts1 = db.add_message(conn, sid, "user", "Hey Maya, I just moved to Portland last month!")
        m2, ts2 = db.add_message(conn, sid, "assistant", "Congrats on Portland! I'm sipping hot earl grey right now.")

        assert citemem_store.ingest_message(m1, "user", "Hey Maya, I just moved to Portland last month!", ts1)
        assert citemem_store.ingest_message(m2, "assistant", "Congrats on Portland! I'm sipping hot earl grey right now.", ts2)

        res = citemem_store.process_pending_once()
        assert res["processed_sources"] == 2
        assert res["profiles_refreshed"] >= 1

        # Friend fact canonicalized + exact quote preserved + hallucinated quote dropped
        friend_recs = citemem_store.list_memories(subject="friend")
        keys = {r["key"]: r for r in friend_recs}
        assert "lives_in" in keys
        assert "fake_pet" not in keys
        assert keys["lives_in"]["status"] == "asserted"
        assert keys["lives_in"]["text"] == "I just moved to Portland"
        assert keys["lives_in"]["evidence"][0]["quote"] == "I just moved to Portland"

        # Maya persona mutable slot captured as hypothesis/tentative
        maya_recs = citemem_store.list_memories(subject="maya")
        mkeys = {r["key"]: r for r in maya_recs}
        assert "current_drink" in mkeys
        assert mkeys["current_drink"]["kind"] == "hypothesis"
        assert mkeys["current_drink"]["status"] == "tentative"

        # Fresh profile exists
        st = citemem_store.memory_status()
        friend_prof = next(p for p in st["profiles"] if p["subject"] == "friend")
        assert friend_prof["stale"] is False

        # Verify promotes asserted -> verified (rev 2) and marks profile stale
        verified = citemem_store.verify_memory("friend", "lives_in", reason="Confirmed by user")
        assert verified["status"] == "verified"
        assert verified["revision"] == 2

        st_after_verify = citemem_store.memory_status()
        friend_prof2 = next(p for p in st_after_verify["profiles"] if p["subject"] == "friend")
        assert friend_prof2["stale"] is True

        db.end_session(conn, sid, summary="The user lives in Portland.")
        # Refute records provenance & creates rev 3
        refuted = citemem_store.refute_memory("friend", "lives_in", reason="Moved again")
        assert refuted["status"] == "refuted"
        assert refuted["revision"] == 3

        # Full revision history has all 3 revisions
        hist = citemem_store.memory_history("friend", "lives_in")
        assert [h["revision"] for h in hist] == [1, 2, 3]
        assert [h["status"] for h in hist] == ["asserted", "verified", "refuted"]

        # Prompt assembly works cleanly and excludes refuted records
        ctx = memory.gather(conn, db.start_session(conn), "Portland")
        prompt = memory.build_system_prompt(ctx)
        assert "You are Maya." in prompt
        assert "current_drink" in prompt
        assert "lives_in" not in prompt
        assert "Portland" not in prompt
    finally:
        conn.close()


def test_citemem_hybrid_embeddings_roundtrip(isolated_env, monkeypatch):
    """When an embedder is configured, CiteMem indexes vectors and retrieves in hybrid mode."""
    def fake_embed(text: str) -> list[float]:
        low = text.lower()
        return [
            1.0 if "coffee" in low or "espresso" in low else 0.1,
            1.0 if "dog" in low or "puppy" in low else 0.1,
            0.5,
        ]

    monkeypatch.setattr(
        citemem_store.providers,
        "active_embedder",
        lambda: (fake_embed, "test-embedder:3", "hybrid"),
    )

    mem, mode = citemem_store.open_memory(
        completion=lambda req: {
            "complete": True,
            "processed_ids": [s["source_id"] for s in req["new_sources"]],
            "changes": [
                {
                    "key": "favorite_drink",
                    "subject": "friend",
                    "text": "I love dark roast espresso every morning",
                    "kind": "fact",
                    "status": "asserted",
                    "expected_revision": 0,
                    "evidence": [
                        {
                            "source_id": req["new_sources"][0]["source_id"],
                            "quote": "I love dark roast espresso every morning",
                        }
                    ],
                }
            ],
        }
    )
    try:
        assert mode == "hybrid"
        mem.ingest("msg:1", "I love dark roast espresso every morning", subject="friend", origin="user", observed_at=time.time())
        mem.process_pending()
        indexed = mem.index_embeddings()
        assert indexed == 1
        hits = mem.retrieve("coffee", mode="hybrid")
        assert len(hits) == 1
        assert hits[0]["key"] == "favorite_drink"
    finally:
        mem.close()

@pytest.mark.parametrize("reply", [
    {"complete": False, "processed_ids": ["msg:1"], "changes": []},
    {"complete": True, "processed_ids": [], "changes": []},
    {"complete": True, "processed_ids": ["msg:1"]},
])
def test_incomplete_batch_stays_pending_for_retry(isolated_env, monkeypatch, reply):
    citemem_store.ingest_message(1, "user", "I love music", "2026-05-01T00:00:00Z")
    monkeypatch.setattr(citemem_store.providers, "chat_once", lambda _: json.dumps(reply))
    with pytest.raises(citemem_store.ValidationError):
        citemem_store.process_pending_once()
    assert citemem_store.memory_status()["pending_sources"] == 1
    reply.update(complete=True, processed_ids=["msg:1"], changes=[])
    assert citemem_store.process_pending_once()["processed_sources"] == 1
