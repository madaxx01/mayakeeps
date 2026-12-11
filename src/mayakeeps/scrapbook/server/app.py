"""FastAPI local server for Keepsake — AI-Illustrated Living Scrapbook Journal."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import re
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel

from . import db, maya_reader
from .ai_illustrator import (
    PROVIDER_CATALOG,
    STYLE_VIBES,
    analyze_journal_day,
    estimate_cost_usd,
    generate_sticker_png,
    get_active_pricing,
    has_chatgpt_plan,
    has_gemini_key,
    has_openai_key,
    resolve_ai_settings,
)


SCRAPBOOK_ROOT = Path(__file__).resolve().parents[1]
WEB_DIST_DIR = SCRAPBOOK_ROOT / "web" / "dist"

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(title="Keepsake Scrapbook Journal API", version="1.0.0", lifespan=_lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- Helper functions ----------

# Organic editorial scrapbook collage slots for the 540x680 right page canvas
COLLAGE_SLOTS = [
    {"x": 44, "y": 42, "width": 220, "height": 220, "rotation": -4.5},
    {"x": 286, "y": 74, "width": 195, "height": 195, "rotation": 5.0},
    {"x": 72, "y": 310, "width": 198, "height": 198, "rotation": 3.5},
    {"x": 292, "y": 334, "width": 192, "height": 192, "rotation": -5.5},
    {"x": 182, "y": 485, "width": 175, "height": 175, "rotation": 2.0},
]


def _split_custom_paragraphs(date_str: str, text: str | None) -> list[dict[str, Any]]:
    if not text or not text.strip():
        return []
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text.strip()) if b.strip()]
    return [
        {
            "id": f"local-{date_str}-p-{idx}",
            "role": "user",
            "text": block,
            "time_label": "Journal Note",
            "created_at": f"{date_str}T12:00:00",
            "session_id": None,
            "source": "local",
        }
        for idx, block in enumerate(blocks)
    ]


def _apply_paragraph_overrides(
    paragraphs: list[dict[str, Any]], overrides: dict[str, Any]
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for p in paragraphs:
        pid = p["id"]
        if pid in overrides:
            val = overrides[pid]
            if val is None:
                continue  # hidden in scrapbook view
            updated = dict(p)
            updated["original_text"] = p["text"]
            updated["text"] = str(val)
            updated["is_edited"] = True
            result.append(updated)
        else:
            result.append(p)
    return result


def _build_day_payload(date_str: str) -> dict[str, Any]:
    maya_data = maya_reader.get_maya_day_detail(date_str)
    day_rec = db.get_day_record(date_str) or {
        "date": date_str,
        "title": None,
        "mood": None,
        "mood_emoji": None,
        "mood_color": None,
        "palette": [],
        "paper_style": "dotgrid",
        "custom_text": None,
        "paragraph_overrides": {},
        "hero_item_id": None,
        "illustrated_at": None,
        "updated_at": None,
    }
    overrides = day_rec.get("paragraph_overrides") or {}
    items = db.list_items_for_day(date_str)
    custom_paragraphs = _split_custom_paragraphs(date_str, day_rec.get("custom_text"))
    maya_paragraphs = _apply_paragraph_overrides(maya_data["paragraphs"], overrides)
    all_messages = _apply_paragraph_overrides(maya_data["all_messages"], overrides)
    combined_paragraphs = custom_paragraphs + maya_paragraphs

    return {
        "date": date_str,
        "meta": day_rec,
        "paragraphs": combined_paragraphs,
        "maya_paragraphs": maya_paragraphs,
        "custom_paragraphs": custom_paragraphs,
        "all_messages": all_messages,
        "summaries": maya_data["summaries"],
        "maya_attachments": maya_data["attachments"],
        "items": items,
        "has_maya_source": len(maya_data["all_messages"]) > 0,
    }


def _save_sticker_file(date_str: str, png_bytes: bytes, prefix: str = "stk") -> str:
    day_dir = db.STICKERS_DIR / date_str
    day_dir.mkdir(parents=True, exist_ok=True)
    fname = f"{prefix}-{uuid.uuid4().hex[:8]}.png"
    target = day_dir / fname
    target.write_bytes(png_bytes)
    return f"/data/stickers/{date_str}/{fname}"


def _save_photo_file(date_str: str, raw_bytes: bytes) -> tuple[str, int, int]:
    """Normalize EXIF orientation, resize cleanly for local portability, save JPEG."""
    day_dir = db.PHOTOS_DIR / date_str
    day_dir.mkdir(parents=True, exist_ok=True)
    img = Image.open(io.BytesIO(raw_bytes))
    img = ImageOps.exif_transpose(img)
    if img.mode not in ("RGB", "RGBA"):
        img = img.convert("RGB")
    elif img.mode == "RGBA":
        bg = Image.new("RGB", img.size, (255, 255, 255))
        bg.paste(img, mask=img.split()[3])
        img = bg
    img.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
    fname = f"photo-{uuid.uuid4().hex[:8]}.jpg"
    target = day_dir / fname
    img.save(target, format="JPEG", quality=88, optimize=True)
    w, h = img.size
    return f"/data/photos/{date_str}/{fname}", w, h


# ---------- Request models ----------


class UpdateDayRequest(BaseModel):
    title: str | None = None
    mood: str | None = None
    mood_emoji: str | None = None
    mood_color: str | None = None
    palette: list[str] | None = None
    paper_style: str | None = None
    custom_text: str | None = None
    paragraph_overrides: dict[str, str | None] | None = None
    hero_item_id: str | None = None


class IllustrateDayRequest(BaseModel):
    vibe: str = "gouache"
    sticker_count: int | str = "auto"
    replace_existing: bool = True


class CreateItemRequest(BaseModel):
    asset_id: str | None = None
    kind: str = "sticker"
    label: str = ""
    prompt: str = ""
    vibe: str = "gouache"
    image_url: str = ""
    source_paragraph_id: str | None = None
    source_quote: str | None = None
    x: float = 80
    y: float = 80
    width: float = 180
    height: float = 180
    rotation: float = 0
    z_index: int | None = None
    frame_style: str = "diecut"
    caption: str = ""
    tape_color: str = "#e6c79c"


class UpdateItemRequest(BaseModel):
    label: str | None = None
    prompt: str | None = None
    vibe: str | None = None
    x: float | None = None
    y: float | None = None
    width: float | None = None
    height: float | None = None
    rotation: float | None = None
    z_index: int | None = None
    frame_style: str | None = None
    caption: str | None = None
    tape_color: str | None = None
    source_paragraph_id: str | None = None
    source_quote: str | None = None


class RegenerateStickerRequest(BaseModel):
    prompt: str | None = None
    vibe: str | None = None
    label: str | None = None


class GenerateSingleStickerRequest(BaseModel):
    prompt: str
    label: str = "Custom Sticker"
    vibe: str = "gouache"
    source_paragraph_id: str | None = None
    source_quote: str | None = None


class ImportTextRequest(BaseModel):
    date: str
    title: str | None = None
    text: str
    auto_illustrate: bool = False
    vibe: str = "gouache"


# ---------- Routes ----------


class UpdateSettingsRequest(BaseModel):
    text_provider: str | None = None
    text_model: str | None = None
    image_provider: str | None = None
    image_model: str | None = None


@app.get("/api/health")
def health() -> dict[str, Any]:
    db.init_db()
    settings = resolve_ai_settings(db.get_settings())
    return {
        "ok": True,
        "maya_db_connected": maya_reader.MAYA_DB_PATH.exists(),
        "gemini_configured": has_gemini_key(),
        "openai_configured": has_openai_key(),
        "chatgpt_configured": has_chatgpt_plan(),
        "vibes": STYLE_VIBES,
        "providers": PROVIDER_CATALOG,
        "settings": settings,
        "pricing": get_active_pricing(settings),
        "usage": db.get_usage_summary(),
    }


@app.get("/api/settings")
def get_ai_settings() -> dict[str, Any]:
    settings = resolve_ai_settings(db.get_settings())
    return {
        "settings": settings,
        "pricing": get_active_pricing(settings),
        "providers": PROVIDER_CATALOG,
        "gemini_configured": has_gemini_key(),
        "openai_configured": has_openai_key(),
        "chatgpt_configured": has_chatgpt_plan(),
    }


@app.patch("/api/settings")
def patch_ai_settings(req: UpdateSettingsRequest) -> dict[str, Any]:
    updates = {k: v for k, v in req.model_dump(exclude_unset=True).items() if v}
    # Auto-sync provider from chosen model ID if present in catalog
    if "text_model" in updates and "text_provider" not in updates:
        m = next((x for x in PROVIDER_CATALOG["text_models"] if x["id"] == updates["text_model"]), None)
        if m:
            updates["text_provider"] = m["provider"]
    if "image_model" in updates and "image_provider" not in updates:
        m = next((x for x in PROVIDER_CATALOG["image_models"] if x["id"] == updates["image_model"]), None)
        if m:
            updates["image_provider"] = m["provider"]
    saved = db.save_settings(updates)
    settings = resolve_ai_settings(saved)
    return {
        "settings": settings,
        "pricing": get_active_pricing(settings),
    }


@app.get("/api/usage")
def usage_summary() -> dict[str, Any]:
    settings = resolve_ai_settings(db.get_settings())
    return {
        "pricing": get_active_pricing(settings),
        "usage": db.get_usage_summary(),
    }


@app.get("/api/days")
def list_days() -> dict[str, Any]:
    """Return merged index of all days from Maya (read-only) and local Keepsake entries."""
    maya_days = maya_reader.list_maya_days()
    local_days = db.list_scrapbook_days()
    all_dates = sorted(set(maya_days.keys()) | set(local_days.keys()), reverse=True)

    result: list[dict[str, Any]] = []
    for d in all_dates:
        m = maya_days.get(d, {})
        l = local_days.get(d, {})
        custom_preview = (l.get("custom_text") or "").strip()[:180]
        result.append(
            {
                "date": d,
                "title": l.get("title"),
                "mood": l.get("mood"),
                "mood_emoji": l.get("mood_emoji"),
                "mood_color": l.get("mood_color"),
                "palette": l.get("palette") or [],
                "paper_style": l.get("paper_style") or "dotgrid",
                "preview": custom_preview or m.get("preview") or "",
                "has_maya": bool(m),
                "has_local_entry": bool((l.get("custom_text") or "").strip()),
                "message_count": m.get("message_count", 0),
                "user_message_count": m.get("user_message_count", 0),
                "item_count": l.get("item_count", 0),
                "hero_item_id": l.get("hero_item_id"),
                "hero_image_url": l.get("hero_image_url"),
                "hero_label": l.get("hero_label"),
                "illustrated": bool(l.get("illustrated_at") or l.get("hero_image_url")),
                "maya_image_count": len(m.get("maya_images") or []),
            }
        )

    return {"days": result, "total": len(result)}


@app.get("/api/days/{date_str}")
def get_day(date_str: str) -> dict[str, Any]:
    return _build_day_payload(date_str)


@app.patch("/api/days/{date_str}")
def patch_day(date_str: str, req: UpdateDayRequest) -> dict[str, Any]:
    fields = req.model_dump(exclude_unset=True)
    db.upsert_day_record(date_str, **fields)
    return _build_day_payload(date_str)


@app.post("/api/import")
async def import_entry(req: ImportTextRequest) -> dict[str, Any]:
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", req.date):
        raise HTTPException(status_code=400, detail="Date must be YYYY-MM-DD")
    existing = db.get_day_record(req.date)
    prev_text = (existing.get("custom_text") or "").strip() if existing else ""
    new_text = f"{prev_text}\n\n{req.text.strip()}".strip() if prev_text else req.text.strip()
    fields: dict[str, Any] = {"custom_text": new_text}
    if req.title:
        fields["title"] = req.title.strip()
    db.upsert_day_record(req.date, **fields)
    if req.auto_illustrate:
        return await illustrate_day(
            req.date, IllustrateDayRequest(vibe=req.vibe, sticker_count=4, replace_existing=True)
        )
    return _build_day_payload(req.date)


def _sse(event: str, payload: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


def _parse_sticker_count(raw: int | str) -> int | str:
    if str(raw).lower() == "auto":
        return "auto"
    try:
        return max(0, min(4, int(raw)))
    except (TypeError, ValueError):
        return "auto"


@app.get("/api/days/{date_str}/illustrate/stream")
async def illustrate_day_stream(
    date_str: str,
    request: Request,
    vibe: str = "gouache",
    sticker_count: str = "auto",
    replace_existing: bool = True,
) -> StreamingResponse:
    """Stream live step-by-step progress, per-sticker arrivals, and estimated cost."""
    count_spec = _parse_sticker_count(sticker_count)

    async def gen():
        ai_settings = resolve_ai_settings(db.get_settings())
        pricing = get_active_pricing(ai_settings)
        day_data = _build_day_payload(date_str)
        paragraphs = day_data["paragraphs"]
        if not paragraphs:
            yield _sse("error", {"message": "No journal text found for this day."})
            return

        est = estimate_cost_usd(count_spec, days=1, settings=ai_settings)
        yield _sse(
            "progress",
            {
                "stage": "analyzing",
                "message": f"Reading your journal with {pricing['text_model']}...",
                "current": 0,
                "total": 1,
                "cost_so_far_usd": 0.0,
                "est_usd": est["est_usd"],
            },
        )

        try:
            analysis = await analyze_journal_day(
                date_str=date_str,
                paragraphs=paragraphs,
                summaries=day_data["summaries"],
                sticker_count=count_spec,
                settings=ai_settings,
            )
        except Exception as exc:
            yield _sse("error", {"message": str(exc)})
            return

        u = analysis.get("_usage") or {}
        cost_so_far = float(u.get("estimated_cost_usd") or pricing["analysis_est_usd"])
        db.record_ai_usage(
            date_str=date_str,
            action="analyze_day",
            model=u.get("model") or pricing["text_model"],
            input_tokens=u.get("input_tokens") or 0,
            output_tokens=u.get("output_tokens") or 0,
            images_generated=0,
            estimated_cost_usd=cost_so_far,
        )

        moments = analysis.get("moments") or []
        total_steps = len(moments) + 1
        yield _sse(
            "progress",
            {
                "stage": "analyzed",
                "message": (
                    f"Mood: {analysis.get('mood') or 'Warm'} — painting {len(moments)} "
                    f"die-cut {'sticker' if len(moments) == 1 else 'stickers'}..."
                    if moments
                    else f"Mood: {analysis.get('mood') or 'Warm'} — saving mood & title (no stickers)."
                ),
                "current": 1,
                "total": total_steps,
                "cost_so_far_usd": round(cost_so_far, 4),
                "day_title": analysis.get("day_title"),
                "mood": analysis.get("mood"),
            },
        )

        if replace_existing and moments:
            db.delete_ai_stickers_for_day(date_str)

        hero_id: str | None = None
        mood_hint = analysis.get("mood") or ""

        for idx, moment in enumerate(moments):
            if await request.is_disconnected():
                return
            label = moment.get("label") or f"Moment {idx + 1}"
            yield _sse(
                "progress",
                {
                    "stage": "painting",
                    "message": f'Painting "{label}" ({idx + 1}/{len(moments)})...',
                    "current": idx + 1,
                    "total": total_steps,
                    "cost_so_far_usd": round(cost_so_far, 4),
                },
            )
            try:
                png_bytes = await generate_sticker_png(
                    art_prompt=moment.get("art_prompt") or label,
                    vibe=vibe,
                    mood_hint=mood_hint,
                    settings=ai_settings,
                )
            except Exception as exc:
                yield _sse(
                    "progress",
                    {
                        "stage": "warning",
                        "message": f'Skipped "{label}": {exc}',
                        "current": idx + 2,
                        "total": total_steps,
                        "cost_so_far_usd": round(cost_so_far, 4),
                    },
                )
                continue

            cost_so_far += pricing["image_1k_usd"]
            db.record_ai_usage(
                date_str=date_str,
                action="generate_sticker",
                model=pricing["image_model"],
                images_generated=1,
                estimated_cost_usd=pricing["image_1k_usd"],
            )
            image_url = _save_sticker_file(date_str, png_bytes, prefix="ai")
            slot = COLLAGE_SLOTS[idx % len(COLLAGE_SLOTS)]
            item = db.create_item(
                date_str,
                kind="sticker",
                label=label,
                prompt=moment.get("art_prompt") or "",
                vibe=vibe,
                image_url=image_url,
                source_paragraph_id=moment.get("source_paragraph_id"),
                source_quote=moment.get("source_quote"),
                x=slot["x"],
                y=slot["y"],
                width=slot["width"],
                height=slot["height"],
                rotation=slot["rotation"],
                frame_style="diecut",
            )
            if moment.get("is_hero") and hero_id is None:
                hero_id = item["id"]
            elif hero_id is None:
                hero_id = item["id"]

            yield _sse(
                "sticker_ready",
                {
                    "item": item,
                    "current": idx + 2,
                    "total": total_steps,
                    "cost_so_far_usd": round(cost_so_far, 4),
                },
            )

        day_patch: dict[str, Any] = {
            "title": analysis.get("day_title"),
            "mood": analysis.get("mood"),
            "mood_emoji": analysis.get("mood_emoji"),
            "mood_color": analysis.get("mood_color"),
            "palette": analysis.get("palette") or [],
            "illustrated_at": datetime.now(timezone.utc).isoformat(),
        }
        if hero_id:
            day_patch["hero_item_id"] = hero_id
        db.upsert_day_record(date_str, **day_patch)

        yield _sse(
            "done",
            {
                "day": _build_day_payload(date_str),
                "cost_usd": round(cost_so_far, 4),
                "usage": db.get_usage_summary(),
            },
        )

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/months/{year_month}/illustrate/stream")
async def illustrate_month_stream(
    year_month: str,
    request: Request,
    vibe: str = "gouache",
    sticker_count: str = "1",
    only_unillustrated: bool = True,
) -> StreamingResponse:
    """Batch-illustrate all (or unillustrated) journal days in a month with live SSE progress."""
    count_spec = _parse_sticker_count(sticker_count)

    async def gen():
        all_days = list_days()["days"]
        targets = [
            d
            for d in all_days
            if d["date"].startswith(year_month)
            and (d["has_maya"] or d["has_local_entry"])
            and (not only_unillustrated or not d["illustrated"])
        ]
        targets.sort(key=lambda x: x["date"])

        if not targets:
            yield _sse("done", {"completed": 0, "total": 0, "cost_usd": 0.0, "usage": db.get_usage_summary()})
            return

        running_cost = 0.0
        completed = 0
        yield _sse(
            "progress",
            {
                "message": f"Starting {len(targets)} days in {year_month}...",
                "current": 0,
                "total": len(targets),
                "cost_so_far_usd": 0.0,
            },
        )

        for idx, day_info in enumerate(targets):
            if await request.is_disconnected():
                return
            d_str = day_info["date"]
            yield _sse(
                "progress",
                {
                    "date": d_str,
                    "message": f"Illustrating {d_str} ({idx + 1}/{len(targets)})...",
                    "current": idx,
                    "total": len(targets),
                    "cost_so_far_usd": round(running_cost, 4),
                },
            )
            day_data = _build_day_payload(d_str)
            if not day_data["paragraphs"]:
                continue
            try:
                ai_settings = resolve_ai_settings(db.get_settings())
                pricing = get_active_pricing(ai_settings)
                analysis = await analyze_journal_day(
                    date_str=d_str,
                    paragraphs=day_data["paragraphs"],
                    summaries=day_data["summaries"],
                    sticker_count=count_spec,
                    settings=ai_settings,
                )
                u = analysis.get("_usage") or {}
                day_cost = float(u.get("estimated_cost_usd") or pricing["analysis_est_usd"])
                running_cost += day_cost
                db.record_ai_usage(
                    date_str=d_str,
                    action="batch_analyze",
                    model=u.get("model") or pricing["text_model"],
                    input_tokens=u.get("input_tokens") or 0,
                    output_tokens=u.get("output_tokens") or 0,
                    estimated_cost_usd=day_cost,
                )
                moments = analysis.get("moments") or []
                hero_id: str | None = None
                hero_url: str | None = None
                if moments:
                    db.delete_ai_stickers_for_day(d_str)
                    for m_idx, moment in enumerate(moments):
                        if await request.is_disconnected():
                            return
                        png_bytes = await generate_sticker_png(
                            art_prompt=moment.get("art_prompt") or moment.get("label") or "cozy sticker",
                            vibe=vibe,
                            mood_hint=analysis.get("mood") or "",
                            settings=ai_settings,
                        )
                        running_cost += pricing["image_1k_usd"]
                        db.record_ai_usage(
                            date_str=d_str,
                            action="batch_sticker",
                            model=pricing["image_model"],
                            images_generated=1,
                            estimated_cost_usd=pricing["image_1k_usd"],
                        )
                        image_url = _save_sticker_file(d_str, png_bytes, prefix="ai")
                        slot = COLLAGE_SLOTS[m_idx % len(COLLAGE_SLOTS)]
                        item = db.create_item(
                            d_str,
                            kind="sticker",
                            label=moment.get("label") or f"Moment {m_idx + 1}",
                            prompt=moment.get("art_prompt") or "",
                            vibe=vibe,
                            image_url=image_url,
                            source_paragraph_id=moment.get("source_paragraph_id"),
                            source_quote=moment.get("source_quote"),
                            x=slot["x"],
                            y=slot["y"],
                            width=slot["width"],
                            height=slot["height"],
                            rotation=slot["rotation"],
                            frame_style="diecut",
                        )
                        if moment.get("is_hero") or hero_id is None:
                            hero_id = item["id"]
                            hero_url = image_url

                patch: dict[str, Any] = {
                    "title": analysis.get("day_title"),
                    "mood": analysis.get("mood"),
                    "mood_emoji": analysis.get("mood_emoji"),
                    "mood_color": analysis.get("mood_color"),
                    "palette": analysis.get("palette") or [],
                    "illustrated_at": datetime.now(timezone.utc).isoformat(),
                }
                if hero_id:
                    patch["hero_item_id"] = hero_id
                db.upsert_day_record(d_str, **patch)
                completed += 1
                yield _sse(
                    "day_done",
                    {
                        "date": d_str,
                        "title": analysis.get("day_title"),
                        "hero_image_url": hero_url,
                        "current": idx + 1,
                        "total": len(targets),
                        "cost_so_far_usd": round(running_cost, 4),
                    },
                )
            except Exception as exc:
                yield _sse(
                    "progress",
                    {
                        "date": d_str,
                        "message": f"Skipped {d_str}: {exc}",
                        "current": idx + 1,
                        "total": len(targets),
                        "cost_so_far_usd": round(running_cost, 4),
                    },
                )

        yield _sse(
            "done",
            {
                "completed": completed,
                "total": len(targets),
                "cost_usd": round(running_cost, 4),
                "usage": db.get_usage_summary(),
            },
        )

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/days/{date_str}/illustrate")
async def illustrate_day(date_str: str, req: IllustrateDayRequest) -> dict[str, Any]:
    """Read the day's journal, analyze mood & moments, and generate custom die-cut stickers."""
    day_data = _build_day_payload(date_str)
    paragraphs = day_data["paragraphs"]
    if not paragraphs:
        raise HTTPException(
            status_code=400,
            detail="No journal text found for this day. Write or import an entry first!",
        )

    ai_settings = resolve_ai_settings(db.get_settings())
    analysis = await analyze_journal_day(
        date_str=date_str,
        paragraphs=paragraphs,
        summaries=day_data["summaries"],
        sticker_count=req.sticker_count,
        settings=ai_settings,
    )

    moments = analysis.get("moments") or []
    if not moments:
        raise HTTPException(status_code=500, detail="AI could not extract visual moments.")

    # Generate all sticker PNGs concurrently for snappy turnaround!
    mood_hint = analysis.get("mood") or ""

    async def _gen_one(idx: int, moment: dict[str, Any]) -> tuple[int, dict[str, Any], bytes]:
        png_bytes = await generate_sticker_png(
            art_prompt=moment.get("art_prompt") or moment.get("label") or "cozy journal charm",
            vibe=req.vibe,
            mood_hint=mood_hint,
            settings=ai_settings,
        )
        return idx, moment, png_bytes

    results = await asyncio.gather(*[_gen_one(i, m) for i, m in enumerate(moments)], return_exceptions=True)

    if req.replace_existing:
        db.delete_ai_stickers_for_day(date_str)

    hero_id: str | None = None
    created_any = False

    for res in results:
        if isinstance(res, Exception):
            continue
        idx, moment, png_bytes = res
        image_url = _save_sticker_file(date_str, png_bytes, prefix="ai")
        slot = COLLAGE_SLOTS[idx % len(COLLAGE_SLOTS)]
        item = db.create_item(
            date_str,
            kind="sticker",
            label=moment.get("label") or f"Moment {idx + 1}",
            prompt=moment.get("art_prompt") or "",
            vibe=req.vibe,
            image_url=image_url,
            source_paragraph_id=moment.get("source_paragraph_id"),
            source_quote=moment.get("source_quote"),
            x=slot["x"],
            y=slot["y"],
            width=slot["width"],
            height=slot["height"],
            rotation=slot["rotation"],
            frame_style="diecut",
        )
        created_any = True
        if moment.get("is_hero") and hero_id is None:
            hero_id = item["id"]
        elif hero_id is None:
            hero_id = item["id"]

    if not created_any:
        first_err = next((str(r) for r in results if isinstance(r, Exception)), "Unknown error")
        raise HTTPException(status_code=502, detail=f"Sticker generation failed: {first_err}")

    db.upsert_day_record(
        date_str,
        title=analysis.get("day_title"),
        mood=analysis.get("mood"),
        mood_emoji=analysis.get("mood_emoji"),
        mood_color=analysis.get("mood_color"),
        palette=analysis.get("palette") or [],
        hero_item_id=hero_id,
        illustrated_at=datetime.now(timezone.utc).isoformat(),
    )

    return _build_day_payload(date_str)


@app.post("/api/days/{date_str}/stickers/generate")
async def generate_custom_sticker(date_str: str, req: GenerateSingleStickerRequest) -> dict[str, Any]:
    """Generate a single custom die-cut sticker from a user prompt and add it to the day."""
    ai_settings = resolve_ai_settings(db.get_settings())
    pricing = get_active_pricing(ai_settings)
    day_rec = db.get_day_record(date_str) or {}
    png_bytes = await generate_sticker_png(
        art_prompt=req.prompt,
        vibe=req.vibe,
        mood_hint=day_rec.get("mood") or "",
        settings=ai_settings,
    )
    db.record_ai_usage(
        date_str=date_str,
        action="custom_sticker",
        model=pricing["image_model"],
        images_generated=1,
        estimated_cost_usd=pricing["image_1k_usd"],
    )
    image_url = _save_sticker_file(date_str, png_bytes, prefix="custom")
    existing = db.list_items_for_day(date_str)
    slot = COLLAGE_SLOTS[len(existing) % len(COLLAGE_SLOTS)]
    item = db.create_item(
        date_str,
        kind="sticker",
        label=req.label or "Custom Sticker",
        prompt=req.prompt,
        vibe=req.vibe,
        image_url=image_url,
        source_paragraph_id=req.source_paragraph_id,
        source_quote=req.source_quote,
        x=slot["x"],
        y=slot["y"],
        width=185,
        height=185,
        rotation=slot["rotation"],
        frame_style="diecut",
    )
    if not day_rec.get("hero_item_id"):
        db.upsert_day_record(date_str, hero_item_id=item["id"])
    return item


@app.post("/api/items/{item_id}/regenerate")
async def regenerate_sticker(item_id: str, req: RegenerateStickerRequest) -> dict[str, Any]:
    item = db.get_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    prompt = (req.prompt or item["prompt"] or item["label"] or "cozy scrapbook sticker").strip()
    vibe = req.vibe or item["vibe"] or "gouache"
    day_rec = db.get_day_record(item["date"]) or {}

    ai_settings = resolve_ai_settings(db.get_settings())
    pricing = get_active_pricing(ai_settings)
    png_bytes = await generate_sticker_png(
        art_prompt=prompt,
        vibe=vibe,
        mood_hint=day_rec.get("mood") or "",
        settings=ai_settings,
    )
    db.record_ai_usage(
        date_str=item["date"],
        action="regenerate_sticker",
        model=pricing["image_model"],
        images_generated=1,
        estimated_cost_usd=pricing["image_1k_usd"],
    )
    image_url = _save_sticker_file(item["date"], png_bytes, prefix="regen")
    updated = db.update_item(
        item_id,
        prompt=prompt,
        vibe=vibe,
        label=req.label if req.label is not None else item["label"],
        image_url=image_url,
    )
    return updated or item


@app.post("/api/days/{date_str}/items")
def add_item(date_str: str, req: CreateItemRequest) -> dict[str, Any]:
    if req.asset_id:
        asset = db.get_sticker_asset(req.asset_id)
        if not asset:
            raise HTTPException(status_code=404, detail="Sticker asset not found")
        fields_set = req.model_fields_set
        existing = db.list_items_for_day(date_str)
        slot = COLLAGE_SLOTS[len(existing) % len(COLLAGE_SLOTS)]
        default_size = 210.0 if asset["kind"] == "photo" else 185.0
        default_frame = "polaroid" if asset["kind"] == "photo" else "diecut"
        payload: dict[str, Any] = {
            "asset_id": asset["id"],
            "kind": req.kind if "kind" in fields_set else asset["kind"],
            "label": req.label if "label" in fields_set else asset["label"],
            "prompt": req.prompt if "prompt" in fields_set else asset["prompt"],
            "vibe": req.vibe if "vibe" in fields_set else asset["vibe"],
            "image_url": asset["image_url"],
            "source_paragraph_id": (
                req.source_paragraph_id if "source_paragraph_id" in fields_set else None
            ),
            "source_quote": req.source_quote if "source_quote" in fields_set else None,
            "x": req.x if "x" in fields_set else slot["x"],
            "y": req.y if "y" in fields_set else slot["y"],
            "width": req.width if "width" in fields_set else default_size,
            "height": req.height if "height" in fields_set else default_size,
            "rotation": req.rotation if "rotation" in fields_set else slot["rotation"],
            "frame_style": req.frame_style if "frame_style" in fields_set else default_frame,
            "caption": req.caption if "caption" in fields_set else "",
            "tape_color": req.tape_color,
        }
        if req.z_index is not None:
            payload["z_index"] = req.z_index
        return db.create_item(date_str, **payload)

    payload = req.model_dump(exclude_none=True)
    item = db.create_item(date_str, **payload)
    return item


@app.patch("/api/items/{item_id}")
def patch_item(item_id: str, req: UpdateItemRequest) -> dict[str, Any]:
    existing = db.get_item(item_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Item not found")
    updates = req.model_dump(exclude_unset=True)
    if "source_paragraph_id" in updates:
        raw_pid = updates["source_paragraph_id"]
        if raw_pid is None or str(raw_pid).strip() == "":
            updates["source_paragraph_id"] = None
            updates["source_quote"] = None
        else:
            pid = str(raw_pid).strip()
            updates["source_paragraph_id"] = pid
            if "source_quote" not in updates or not updates.get("source_quote"):
                day_payload = _build_day_payload(existing["date"])
                candidates = day_payload["paragraphs"] + day_payload["all_messages"]
                matched = next((p for p in candidates if p["id"] == pid), None)
                if matched:
                    updates["source_quote"] = matched["text"][:90]
                elif "source_quote" not in updates:
                    updates["source_quote"] = None
    updated = db.update_item(item_id, **updates)
    if not updated:
        raise HTTPException(status_code=404, detail="Item not found")
    return updated


@app.delete("/api/items/{item_id}")
def remove_item(item_id: str) -> dict[str, bool]:
    ok = db.delete_item(item_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"deleted": True}


class UploadPhotoRequest(BaseModel):
    data_url: str
    filename: str = "snapshot.jpg"
    caption: str = ""
    frame_style: str = "polaroid"


@app.post("/api/days/{date_str}/photos")
async def upload_photo(date_str: str, req: UploadPhotoRequest) -> dict[str, Any]:
    raw_b64 = req.data_url.split(",", 1)[1] if "," in req.data_url else req.data_url
    try:
        raw = base64.b64decode(raw_b64)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid image data: {exc}")
    if not raw:
        raise HTTPException(status_code=400, detail="Empty file")
    image_url, w, h = _save_photo_file(date_str, raw)
    aspect = h / max(w, 1)
    width = 210.0
    height = round(max(150.0, min(280.0, width * aspect)), 1)
    existing = db.list_items_for_day(date_str)
    slot = COLLAGE_SLOTS[len(existing) % len(COLLAGE_SLOTS)]
    return db.create_item(
        date_str,
        kind="photo",
        label=req.caption or req.filename or "Snapshot",
        image_url=image_url,
        x=slot["x"],
        y=slot["y"],
        width=width,
        height=height,
        rotation=slot["rotation"],
        frame_style=req.frame_style,
        caption=req.caption,
    )


@app.get("/api/maya/attachments/{attachment_id}")
def serve_maya_attachment(attachment_id: str) -> Response:
    found = maya_reader.get_maya_attachment_bytes(attachment_id)
    if not found:
        raise HTTPException(status_code=404, detail="Attachment not found")
    data, media_type, _name = found
    return Response(content=data, media_type=media_type)


@app.post("/api/days/{date_str}/maya-attachments/{attachment_id}/place")
def place_maya_attachment_as_polaroid(date_str: str, attachment_id: str) -> dict[str, Any]:
    """Copy a Maya journal image attachment onto the scrapbook page as a Polaroid."""
    found = maya_reader.get_maya_attachment_bytes(attachment_id)
    if not found:
        raise HTTPException(status_code=404, detail="Attachment not found")
    data, _media_type, name = found
    image_url, w, h = _save_photo_file(date_str, data)
    aspect = h / max(w, 1)
    width = 215.0
    height = round(max(145.0, min(270.0, width * aspect)), 1)
    existing = db.list_items_for_day(date_str)
    slot = COLLAGE_SLOTS[len(existing) % len(COLLAGE_SLOTS)]
    return db.create_item(
        date_str,
        kind="photo",
        label=name,
        image_url=image_url,
        x=slot["x"],
        y=slot["y"],
        width=width,
        height=height,
        rotation=slot["rotation"],
        frame_style="polaroid",
        caption=Path(name).stem[:40],
    )


@app.get("/api/stickers")
def list_sticker_collection() -> dict[str, Any]:
    return {"items": db.list_all_stickers()}


# Serve locally generated stickers and uploaded photos
db.DATA_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/data", StaticFiles(directory=str(db.DATA_DIR)), name="data")


# Serve built React frontend when present
if WEB_DIST_DIR.exists():
    assets_dir = WEB_DIST_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str) -> FileResponse:
        candidate = WEB_DIST_DIR / full_path
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(WEB_DIST_DIR / "index.html")
