"""Local-first SQLite store for Keepsake scrapbook pages, stickers, and photos."""

from __future__ import annotations

from contextlib import closing
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


from ... import config as _mayakeeps_config

DATA_DIR = _mayakeeps_config.DATA_DIR / "scrapbook_data"
DB_PATH = DATA_DIR / "scrapbook.db"
STICKERS_DIR = DATA_DIR / "stickers"
PHOTOS_DIR = DATA_DIR / "photos"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def get_conn() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    STICKERS_DIR.mkdir(parents=True, exist_ok=True)
    PHOTOS_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS days (
                date TEXT PRIMARY KEY,
                title TEXT,
                mood TEXT,
                mood_emoji TEXT,
                mood_color TEXT,
                palette_json TEXT,
                paper_style TEXT NOT NULL DEFAULT 'dotgrid',
                custom_text TEXT,
                paragraph_overrides_json TEXT,
                hero_item_id TEXT,
                illustrated_at TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS items (
                id TEXT PRIMARY KEY,
                date TEXT NOT NULL,
                asset_id TEXT,
                kind TEXT NOT NULL CHECK (kind IN ('sticker', 'photo', 'tape', 'note')),
                label TEXT NOT NULL DEFAULT '',
                prompt TEXT NOT NULL DEFAULT '',
                vibe TEXT NOT NULL DEFAULT 'gouache',
                image_url TEXT NOT NULL DEFAULT '',
                source_paragraph_id TEXT,
                source_quote TEXT,
                x REAL NOT NULL DEFAULT 60,
                y REAL NOT NULL DEFAULT 60,
                width REAL NOT NULL DEFAULT 170,
                height REAL NOT NULL DEFAULT 170,
                rotation REAL NOT NULL DEFAULT 0,
                z_index INTEGER NOT NULL DEFAULT 1,
                frame_style TEXT NOT NULL DEFAULT 'diecut',
                caption TEXT NOT NULL DEFAULT '',
                tape_color TEXT NOT NULL DEFAULT '#e6c79c',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_items_date ON items(date);

            CREATE TABLE IF NOT EXISTS sticker_assets (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL CHECK (kind IN ('sticker', 'photo')) DEFAULT 'sticker',
                label TEXT NOT NULL DEFAULT '',
                prompt TEXT NOT NULL DEFAULT '',
                vibe TEXT NOT NULL DEFAULT 'gouache',
                image_url TEXT NOT NULL UNIQUE,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_sticker_assets_created_at
                ON sticker_assets(created_at DESC);

            CREATE TABLE IF NOT EXISTS ai_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                action TEXT NOT NULL,
                model TEXT NOT NULL,
                input_tokens INTEGER NOT NULL DEFAULT 0,
                output_tokens INTEGER NOT NULL DEFAULT 0,
                images_generated INTEGER NOT NULL DEFAULT 0,
                estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )
        # Safe non-destructive migrations for existing scrapbook.db
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(days)").fetchall()}
        if "paragraph_overrides_json" not in cols:
            conn.execute("ALTER TABLE days ADD COLUMN paragraph_overrides_json TEXT")

        item_cols = {r["name"] for r in conn.execute("PRAGMA table_info(items)").fetchall()}
        if "auto_placed" not in item_cols:
            conn.execute("ALTER TABLE items ADD COLUMN auto_placed INTEGER NOT NULL DEFAULT 0")
            # Old pages did not distinguish illustrations from manually reused assets.
            # Preserve ambiguous placements, including unlinked gallery stickers.
            conn.execute(
                """UPDATE items SET auto_placed = 1 WHERE kind = 'sticker'
                   AND image_url LIKE '/data/stickers/' || date || '/ai-%.png'
                   AND source_paragraph_id IS NOT NULL AND source_paragraph_id != ''"""
            )
        if "asset_id" not in item_cols:
            conn.execute("ALTER TABLE items ADD COLUMN asset_id TEXT")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_items_asset_id ON items(asset_id)")

        # Non-destructive backfill: register existing sticker/photo placements in reusable asset library
        existing_media = conn.execute(
            """
            SELECT id, kind, label, prompt, vibe, image_url, created_at
            FROM items
            WHERE kind IN ('sticker', 'photo') AND image_url != ''
            ORDER BY created_at ASC, id ASC
            """
        ).fetchall()
        for row in existing_media:
            asset = _ensure_sticker_asset_conn(
                conn,
                row["image_url"],
                kind=row["kind"],
                label=row["label"],
                prompt=row["prompt"],
                vibe=row["vibe"],
                created_at=row["created_at"],
            )
            conn.execute(
                "UPDATE items SET asset_id = ? WHERE id = ? AND asset_id IS NULL",
                (asset["id"], row["id"]),
            )
        conn.commit()
    finally:
        conn.close()


def _day_row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    d = dict(row)
    try:
        d["palette"] = json.loads(d["palette_json"]) if d.get("palette_json") else []
    except json.JSONDecodeError:
        d["palette"] = []
    d.pop("palette_json", None)
    try:
        d["paragraph_overrides"] = (
            json.loads(d["paragraph_overrides_json"])
            if d.get("paragraph_overrides_json")
            else {}
        )
    except json.JSONDecodeError:
        d["paragraph_overrides"] = {}
    d.pop("paragraph_overrides_json", None)
    return d


def list_scrapbook_days() -> dict[str, dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM days").fetchall()
        result: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = _day_row_to_dict(r)
            if d:
                result[d["date"]] = d

        # Attach item counts and hero image URLs
        items = conn.execute(
            "SELECT id, date, kind, label, image_url, z_index FROM items ORDER BY z_index ASC, created_at ASC"
        ).fetchall()
        by_date: dict[str, list[dict[str, Any]]] = {}
        for it in items:
            by_date.setdefault(it["date"], []).append(dict(it))

        for date_str, item_list in by_date.items():
            entry = result.setdefault(
                date_str,
                {
                    "date": date_str,
                    "title": None,
                    "mood": None,
                    "mood_emoji": None,
                    "mood_color": None,
                    "palette": [],
                    "paper_style": "dotgrid",
                    "custom_text": None,
                    "hero_item_id": None,
                    "illustrated_at": None,
                    "updated_at": _now_iso(),
                },
            )
            entry["item_count"] = len(item_list)
            hero = None
            if entry.get("hero_item_id"):
                hero = next((i for i in item_list if i["id"] == entry["hero_item_id"]), None)
            if hero is None:
                hero = next((i for i in item_list if i["kind"] in ("sticker", "photo") and i["image_url"]), None)
            entry["hero_image_url"] = hero["image_url"] if hero else None
            entry["hero_label"] = hero["label"] if hero else None

        return result
    finally:
        conn.close()


def get_day_record(date_str: str) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM days WHERE date = ?", (date_str,)).fetchone()
        return _day_row_to_dict(row)
    finally:
        conn.close()


def upsert_day_record(date_str: str, *, conn: sqlite3.Connection | None = None, **fields: Any) -> dict[str, Any]:
    standalone = conn is None
    if standalone:
        conn = get_conn()
    try:
        existing = conn.execute("SELECT * FROM days WHERE date = ?", (date_str,)).fetchone()
        now = _now_iso()
        if "palette" in fields:
            fields["palette_json"] = json.dumps(fields.pop("palette"))
        if "paragraph_overrides" in fields:
            fields["paragraph_overrides_json"] = json.dumps(fields.pop("paragraph_overrides"))

        allowed = {
            "title",
            "mood",
            "mood_emoji",
            "mood_color",
            "palette_json",
            "paper_style",
            "custom_text",
            "paragraph_overrides_json",
            "hero_item_id",
            "illustrated_at",
        }
        clean = {k: v for k, v in fields.items() if k in allowed}
        clean["updated_at"] = now

        if existing is None:
            cols = ["date"] + list(clean.keys())
            placeholders = ",".join("?" for _ in cols)
            conn.execute(
                f"INSERT INTO days ({','.join(cols)}) VALUES ({placeholders})",
                [date_str] + list(clean.values()),
            )
        else:
            sets = ",".join(f"{k} = ?" for k in clean.keys())
            conn.execute(
                f"UPDATE days SET {sets} WHERE date = ?",
                list(clean.values()) + [date_str],
            )
        if standalone:
            conn.commit()
        row = conn.execute("SELECT * FROM days WHERE date = ?", (date_str,)).fetchone()
        return _day_row_to_dict(row) or {"date": date_str}
    finally:
        if standalone:
            conn.close()


def list_items_for_day(date_str: str) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM items WHERE date = ? ORDER BY z_index ASC, created_at ASC",
            (date_str,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def _ensure_sticker_asset_conn(
    conn: sqlite3.Connection,
    image_url: str,
    *,
    kind: str = "sticker",
    label: str = "",
    prompt: str = "",
    vibe: str = "gouache",
    asset_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    existing = conn.execute(
        "SELECT * FROM sticker_assets WHERE image_url = ?",
        (image_url,),
    ).fetchone()
    if existing:
        return dict(existing)

    aid = asset_id or uuid.uuid4().hex[:12]
    asset_kind = kind if kind in ("sticker", "photo") else "sticker"
    ts = created_at or _now_iso()
    record = {
        "id": aid,
        "kind": asset_kind,
        "label": label or "",
        "prompt": prompt or "",
        "vibe": vibe or "gouache",
        "image_url": image_url,
        "created_at": ts,
    }
    conn.execute(
        """
        INSERT INTO sticker_assets (id, kind, label, prompt, vibe, image_url, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            record["id"],
            record["kind"],
            record["label"],
            record["prompt"],
            record["vibe"],
            record["image_url"],
            record["created_at"],
        ),
    )
    return record


def ensure_sticker_asset(
    image_url: str,
    *,
    kind: str = "sticker",
    label: str = "",
    prompt: str = "",
    vibe: str = "gouache",
    asset_id: str | None = None,
    created_at: str | None = None,
) -> dict[str, Any]:
    conn = get_conn()
    try:
        asset = _ensure_sticker_asset_conn(
            conn,
            image_url,
            kind=kind,
            label=label,
            prompt=prompt,
            vibe=vibe,
            asset_id=asset_id,
            created_at=created_at,
        )
        conn.commit()
        return asset
    finally:
        conn.close()


def get_sticker_asset(asset_id: str) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM sticker_assets WHERE id = ?",
            (asset_id,),
        ).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def list_sticker_assets(limit: int = 200) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT id, kind, label, prompt, vibe, image_url, created_at
            FROM sticker_assets
            WHERE image_url != ''
            ORDER BY created_at DESC, id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_all_stickers(limit: int = 200) -> list[dict[str, Any]]:
    """Return reusable sticker & snapshot assets (independent of page placements)."""
    return list_sticker_assets(limit=limit)


def create_item(date_str: str, *, conn: sqlite3.Connection | None = None, **fields: Any) -> dict[str, Any]:
    standalone = conn is None
    if standalone:
        conn = get_conn()
    try:
        item_id = fields.get("id") or uuid.uuid4().hex[:12]
        now = _now_iso()
        max_z_row = conn.execute(
            "SELECT COALESCE(MAX(z_index), 0) AS mz FROM items WHERE date = ?", (date_str,)
        ).fetchone()
        next_z = (max_z_row["mz"] if max_z_row else 0) + 1

        asset_id = fields.get("asset_id")
        kind = fields.get("kind", "sticker")
        label = fields.get("label", "")
        prompt = fields.get("prompt", "")
        vibe = fields.get("vibe", "gouache")
        image_url = fields.get("image_url", "")

        if asset_id:
            asset_row = conn.execute(
                "SELECT * FROM sticker_assets WHERE id = ?",
                (asset_id,),
            ).fetchone()
            if asset_row:
                asset = dict(asset_row)
                kind = fields.get("kind") or asset["kind"]
                image_url = image_url or asset["image_url"]
                label = label or asset["label"]
                prompt = prompt or asset["prompt"]
                vibe = vibe or asset["vibe"]
        elif kind in ("sticker", "photo") and image_url:
            asset = _ensure_sticker_asset_conn(
                conn,
                image_url,
                kind=kind,
                label=label,
                prompt=prompt,
                vibe=vibe,
                created_at=now,
            )
            asset_id = asset["id"]

        source_paragraph_id = fields.get("source_paragraph_id")
        if source_paragraph_id == "":
            source_paragraph_id = None
        source_quote = fields.get("source_quote")
        if source_paragraph_id is None and source_quote == "":
            source_quote = None

        record = {
            "id": item_id,
            "date": date_str,
            "auto_placed": int(fields.get("auto_placed", False)),
            "asset_id": asset_id,
            "kind": kind,
            "label": label,
            "prompt": prompt,
            "vibe": vibe,
            "image_url": image_url,
            "source_paragraph_id": source_paragraph_id,
            "source_quote": source_quote,
            "x": float(fields.get("x", 60)),
            "y": float(fields.get("y", 60)),
            "width": float(fields.get("width", 170)),
            "height": float(fields.get("height", 170)),
            "rotation": float(fields.get("rotation", 0)),
            "z_index": int(fields.get("z_index", next_z)),
            "frame_style": fields.get("frame_style", "diecut"),
            "caption": fields.get("caption", ""),
            "tape_color": fields.get("tape_color", "#e6c79c"),
            "created_at": now,
        }
        cols = list(record.keys())
        conn.execute(
            f"INSERT INTO items ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
            list(record.values()),
        )
        if standalone:
            conn.commit()
        return record
    finally:
        if standalone:
            conn.close()


def get_item(item_id: str) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def update_item(item_id: str, **fields: Any) -> dict[str, Any] | None:
    conn = get_conn()
    try:
        allowed = {
            "asset_id",
            "label",
            "prompt",
            "vibe",
            "image_url",
            "source_paragraph_id",
            "source_quote",
            "x",
            "y",
            "width",
            "height",
            "rotation",
            "z_index",
            "frame_style",
            "caption",
            "tape_color",
        }
        clean = {k: v for k, v in fields.items() if k in allowed}
        if not clean:
            return get_item(item_id)

        existing_row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        if not existing_row:
            return None
        existing = dict(existing_row)

        if "source_paragraph_id" in clean:
            if clean["source_paragraph_id"] == "":
                clean["source_paragraph_id"] = None
            if clean["source_paragraph_id"] is None and "source_quote" not in clean:
                clean["source_quote"] = None

        if (
            "image_url" in clean
            and clean["image_url"]
            and "asset_id" not in clean
            and existing.get("kind") in ("sticker", "photo")
        ):
            asset = _ensure_sticker_asset_conn(
                conn,
                clean["image_url"],
                kind=existing["kind"],
                label=clean.get("label", existing.get("label", "")),
                prompt=clean.get("prompt", existing.get("prompt", "")),
                vibe=clean.get("vibe", existing.get("vibe", "gouache")),
            )
            clean["asset_id"] = asset["id"]

        sets = ",".join(f"{k} = ?" for k in clean.keys())
        conn.execute(
            f"UPDATE items SET {sets} WHERE id = ?",
            list(clean.values()) + [item_id],
        )
        conn.commit()
        row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def delete_item(item_id: str) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def save_illustration(
    date_str: str, stickers: list[dict], patch: dict, *, replace_existing: bool
) -> None:
    """Commit a complete page in one transaction, after generation finishes."""
    with closing(get_conn()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        if replace_existing and stickers:
            conn.execute("DELETE FROM items WHERE date = ? AND auto_placed = 1", (date_str,))
        for item in stickers:
            create_item(date_str, conn=conn, auto_placed=True, **item)
        upsert_day_record(date_str, conn=conn, **patch)


def record_ai_usage(
    date_str: str,
    action: str,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    images_generated: int = 0,
    estimated_cost_usd: float = 0.0,
) -> None:
    conn = get_conn()
    try:
        conn.execute(
            """
            INSERT INTO ai_usage
              (date, action, model, input_tokens, output_tokens, images_generated, estimated_cost_usd, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                date_str,
                action,
                model,
                int(input_tokens or 0),
                int(output_tokens or 0),
                int(images_generated or 0),
                float(estimated_cost_usd or 0.0),
                _now_iso(),
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_usage_summary() -> dict[str, Any]:
    conn = get_conn()
    try:
        total = conn.execute(
            """
            SELECT
                COUNT(*) AS calls,
                COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(images_generated), 0) AS images_generated,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
            FROM ai_usage
            """
        ).fetchone()
        today_prefix = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        today = conn.execute(
            """
            SELECT
                COUNT(*) AS calls,
                COALESCE(SUM(images_generated), 0) AS images_generated,
                COALESCE(SUM(estimated_cost_usd), 0.0) AS estimated_cost_usd
            FROM ai_usage
            WHERE substr(created_at, 1, 10) = ?
            """,
            (today_prefix,),
        ).fetchone()
        return {
            "total": dict(total) if total else {},
            "today": dict(today) if today else {},
        }
    finally:
        conn.close()


def get_settings() -> dict[str, str]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()


def save_settings(updates: dict[str, str]) -> dict[str, str]:
    conn = get_conn()
    try:
        for k, v in updates.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, str(v)),
            )
        conn.commit()
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        return {r["key"]: r["value"] for r in rows}
    finally:
        conn.close()
