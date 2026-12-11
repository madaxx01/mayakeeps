"""Multi-provider (Gemini & OpenAI) personal illustrator for Keepsake scrapbook pages."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
from typing import Any

import httpx

from .sticker_cutout import make_diecut_sticker


GEMINI_INTERACTIONS_URL = "https://generativelanguage.googleapis.com/v1/interactions"
GEMINI_INTERACTIONS_BETA_URL = "https://generativelanguage.googleapis.com/v1beta/interactions"
API_REVISION = "2026-05-20"
OPENAI_CHAT_URL = "https://api.openai.com/v1/chat/completions"
OPENAI_IMAGES_URL = "https://api.openai.com/v1/images/generations"

TEXT_MODEL = "gpt-4.1-mini"
IMAGE_MODEL = "gpt-image-1-mini"

DEFAULT_AI_SETTINGS = {
    "text_provider": "openai",
    "text_model": "gpt-4.1-mini",
    "image_provider": "openai",
    "image_model": "gpt-image-1-mini",
}

PROVIDER_CATALOG: dict[str, Any] = {
    "text_models": [
        {
            "provider": "gemini",
            "id": "gemini-4-hydrogen",
            "name": "Gemini 4 Hydrogen",
            "desc": "Fast, balanced Gemini 4 daily driver",
            "input_per_1m_usd": 0.50,
            "output_per_1m_usd": 3.00,
            "est_per_day_usd": 0.002,
        },
        {
            "provider": "gemini",
            "id": "gemini-3.5-flash-lite",
            "name": "Gemini 3.5 Flash-Lite",
            "desc": "Ultra-fast, lowest-cost Gemini text model",
            "input_per_1m_usd": 0.10,
            "output_per_1m_usd": 0.40,
            "est_per_day_usd": 0.0006,
        },
        {
            "provider": "openai",
            "id": "gpt-4.1-mini",
            "name": "OpenAI GPT-4.1 Mini",
            "desc": "Fast, thoughtful OpenAI journal reader",
            "input_per_1m_usd": 0.40,
            "output_per_1m_usd": 1.60,
            "est_per_day_usd": 0.0015,
        },
        {
            "provider": "openai",
            "id": "gpt-4.1",
            "name": "OpenAI GPT-4.1",
            "desc": "Full flagship OpenAI reasoning & nuance",
            "input_per_1m_usd": 2.00,
            "output_per_1m_usd": 8.00,
            "est_per_day_usd": 0.007,
        },
        {
            "provider": "chatgpt",
            "id": "chatgpt-plan",
            "name": "ChatGPT Subscription (Maya Plan)",
            "desc": "Uses your signed-in Maya ChatGPT subscription ($0 API cost)",
            "input_per_1m_usd": 0.0,
            "output_per_1m_usd": 0.0,
            "est_per_day_usd": 0.0,
        },
    ],
    "image_models": [
        {
            "provider": "gemini",
            "id": "gemini-nano-banana-2.1",
            "name": "Gemini Nano Banana 2.1",
            "desc": "Default high-craft gouache & illustration model (standard 1K image output)",
            "per_image_usd": 0.0336,
        },
        {
            "provider": "gemini",
            "id": "gemini-3.1-flash-lite-image",
            "name": "Gemini Nano Banana 2 Lite",
            "desc": "Ultra-fast sticker generator (standard 1K image output)",
            "per_image_usd": 0.0336,
        },
        {
            "provider": "gemini",
            "id": "gemini-3-pro-image",
            "name": "Gemini Nano Banana Pro",
            "desc": "Maximum detail & editorial richness",
            "per_image_usd": 0.070,
        },
        {
            "provider": "openai",
            "id": "gpt-image-1",
            "name": "OpenAI GPT Image 1",
            "desc": "Rich hand-illustrated stickers (medium 1024px image output)",
            "per_image_usd": 0.042,
        },
        {
            "provider": "openai",
            "id": "gpt-image-1-mini",
            "name": "OpenAI GPT Image 1 Mini",
            "desc": "Fast, budget-friendly OpenAI sticker generator (medium 1024px image output)",
            "per_image_usd": 0.011,
        },
        {
            "provider": "chatgpt",
            "id": "chatgpt-image",
            "name": "ChatGPT Subscription (Maya Plan)",
            "desc": "Uses your signed-in Maya ChatGPT plan ($0 API cost)",
            "per_image_usd": 0.0,
        },
    ],
}

PRICING = {
    "text_model": TEXT_MODEL,
    "image_model": IMAGE_MODEL,
    "text_input_per_1m_usd": 0.50,
    "text_output_per_1m_usd": 3.00,
    "analysis_est_usd": 0.002,
    "image_1k_usd": 0.039,
}

STYLE_VIBES: dict[str, dict[str, str]] = {
    "gouache": {
        "name": "Gouache & Pencil",
        "desc": "Cozy storybook gouache paint with colored-pencil texture",
        "prompt": (
            "Warm hand-painted gouache and colored-pencil die-cut scrapbook sticker illustration, "
            "cozy indie stationery aesthetic, tactile matte brush texture, gentle warm lighting, "
            "charming expressive details"
        ),
    },
    "watercolor": {
        "name": "Warm Watercolor",
        "desc": "Airy Japanese watercolor washes with fine sepia ink",
        "prompt": (
            "Delicate Japanese watercolor and fine sepia fountain-pen ink sticker illustration, "
            "luminous soft pigment washes, airy journal art style, gentle paper bloom"
        ),
    },
    "risograph": {
        "name": "Cozy Risograph",
        "desc": "Retro risograph print grain with warm layered inks",
        "prompt": (
            "Playful indie risograph print sticker illustration, subtle halftone grain, "
            "warm terracotta, sage green, mustard yellow, and navy ink palette, charming modern stationery"
        ),
    },
    "botanical": {
        "name": "Vintage Field Guide",
        "desc": "Pressed-flower notebook sketches & earthy pigments",
        "prompt": (
            "Vintage naturalist field-guide notebook sticker illustration, fine dip-pen crosshatching "
            "with muted botanical earth pigments, heirloom journal ephemera feel"
        ),
    },
    "pastel": {
        "name": "Soft Oil Pastel",
        "desc": "Dreamy chunky pastel & crayon sketchbook strokes",
        "prompt": (
            "Dreamy soft oil-pastel and warm crayon sketchbook sticker illustration, "
            "chunky handcrafted strokes, gentle pastel warmth, whimsical diary art"
        ),
    },
}


def _get_gemini_key() -> str:
    try:
        from ... import gemini as mk_gemini
        return mk_gemini.api_key()
    except Exception:
        return (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()


def _get_openai_key() -> str:
    try:
        from ... import openai_api as mk_openai
        return mk_openai.api_key()
    except Exception:
        return (os.environ.get("OPENAI_API_KEY") or "").strip()


def has_gemini_key() -> bool:
    return bool(_get_gemini_key())


def has_openai_key() -> bool:
    return bool(_get_openai_key())


def has_chatgpt_plan() -> bool:
    try:
        from ... import chatgpt as maya_chatgpt

        st = maya_chatgpt.status()
        return bool(st.get("connected") and st.get("plan_enabled") and not st.get("reauth_required"))
    except Exception:
        return False


def _maya_chatgpt_model() -> str:
    try:
        from ... import chatgpt as maya_chatgpt

        s = maya_chatgpt.settings()
        return s.get("chat_model") or maya_chatgpt.MODEL
    except Exception:
        return "gpt-5.6-sol"


def resolve_ai_settings(saved: dict[str, str] | None = None) -> dict[str, str]:
    s = dict(DEFAULT_AI_SETTINGS)
    # Auto-adapt defaults to whichever provider the user actually connected.
    if not saved:
        if has_chatgpt_plan() and not has_openai_key():
            s["text_provider"] = "chatgpt"
            s["text_model"] = "chatgpt-plan"
            s["image_provider"] = "chatgpt"
            s["image_model"] = "chatgpt-image"
        elif not has_openai_key() and has_gemini_key():
            s["text_provider"] = "gemini"
            s["text_model"] = "gemini-4-hydrogen"
            s["image_provider"] = "gemini"
            s["image_model"] = "gemini-nano-banana-2.1"
    if saved:
        for k in DEFAULT_AI_SETTINGS:
            if saved.get(k):
                s[k] = saved[k]
    return s


def get_active_pricing(settings: dict[str, str] | None = None) -> dict[str, Any]:
    s = resolve_ai_settings(settings)
    tm = next(
        (m for m in PROVIDER_CATALOG["text_models"] if m["id"] == s["text_model"]),
        PROVIDER_CATALOG["text_models"][0],
    )
    im = next(
        (m for m in PROVIDER_CATALOG["image_models"] if m["id"] == s["image_model"]),
        PROVIDER_CATALOG["image_models"][0],
    )
    return {
        "text_provider": s["text_provider"],
        "text_model": s["text_model"],
        "image_provider": s["image_provider"],
        "image_model": s["image_model"],
        "text_input_per_1m_usd": tm["input_per_1m_usd"],
        "text_output_per_1m_usd": tm["output_per_1m_usd"],
        "analysis_est_usd": tm["est_per_day_usd"],
        "image_1k_usd": im["per_image_usd"],
    }


def estimate_cost_usd(
    sticker_count: int | str, days: int = 1, settings: dict[str, str] | None = None
) -> dict[str, float]:
    p = get_active_pricing(settings)
    if sticker_count == "auto":
        min_cost = days * (p["analysis_est_usd"] + 1 * p["image_1k_usd"])
        max_cost = days * (p["analysis_est_usd"] + 3 * p["image_1k_usd"])
        return {
            "min_usd": round(min_cost, 4),
            "max_usd": round(max_cost, 4),
            "est_usd": round((min_cost + max_cost) / 2, 4),
        }
    n = max(0, min(4, int(sticker_count)))
    total = days * (p["analysis_est_usd"] + n * p["image_1k_usd"])
    return {"min_usd": round(total, 4), "max_usd": round(total, 4), "est_usd": round(total, 4)}


def _calc_text_cost(usage: dict[str, Any], pricing: dict[str, Any]) -> tuple[int, int, float]:
    inp = int(
        usage.get("total_input_tokens")
        or usage.get("input_tokens")
        or usage.get("prompt_tokens")
        or 0
    )
    out = int(
        usage.get("total_output_tokens")
        or usage.get("output_tokens")
        or usage.get("completion_tokens")
        or 0
    )
    if inp == 0 and out == 0:
        return 0, 0, pricing["analysis_est_usd"]
    cost = (inp / 1_000_000) * pricing["text_input_per_1m_usd"] + (
        out / 1_000_000
    ) * pricing["text_output_per_1m_usd"]
    return inp, out, round(max(cost, 0.0003), 5)


def _extract_interaction_text(data: dict[str, Any]) -> str:
    parts: list[str] = []
    for step in data.get("steps", []):
        if step.get("type") == "model_output":
            for item in step.get("content", []):
                if item.get("type") == "text" and item.get("text"):
                    parts.append(item["text"])
    return "".join(parts).strip()


def _extract_interaction_image(data: dict[str, Any]) -> bytes | None:
    for step in reversed(data.get("steps", [])):
        if step.get("type") == "model_output":
            for item in reversed(step.get("content", [])):
                if item.get("type") == "image" and item.get("data"):
                    return base64.b64decode(item["data"])
    return None


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, flags=re.DOTALL)
    if m:
        return m.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


async def analyze_journal_day(
    date_str: str,
    paragraphs: list[dict[str, Any]],
    summaries: list[str] | None = None,
    sticker_count: int | str = "auto",
    settings: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Read a day's journal paragraphs with the active provider (Gemini or OpenAI)."""
    s = resolve_ai_settings(settings)
    pricing = get_active_pricing(s)
    provider = s["text_provider"]
    model = s["text_model"]

    selected = [p for p in paragraphs if len((p.get("text") or "").strip()) >= 12]
    if not selected:
        selected = paragraphs
    selected = selected[:40]

    lines = []
    for p in selected:
        snippet = p["text"].strip().replace("\n", " ")
        if len(snippet) > 420:
            snippet = snippet[:420] + "..."
        lines.append(f"[{p['id']}] ({p.get('time_label', '')}): {snippet}")

    summary_block = ""
    if summaries:
        summary_block = "\nDay context summaries:\n" + "\n".join(f"- {sm}" for sm in summaries[:4])

    if sticker_count == "auto":
        count_rule = (
            "- Decide thoughtfully how many stickers this day truly warrants between 1 and 3 "
            "(pick 1 for a brief/quiet check-in, 2 for a cozy everyday entry, 3 for a rich/eventful day). "
            "Do NOT pad with filler stickers."
        )
    elif int(sticker_count) == 0:
        count_rule = "- Return an empty array [] for moments (the user only wants the day title, mood, and color palette)."
    else:
        n = min(max(int(sticker_count), 1), 4)
        count_rule = f"- Pick exactly {n} distinct, visually varied moment(s) from across the day."

    system_instruction = (
        "You are an empathetic, observant personal scrapbook illustrator who reads a person's daily journal "
        "and designs a cozy, visual Zinnia-style memory page.\n"
        "Return ONLY valid JSON (no markdown fences, no commentary) matching this exact structure:\n"
        "{\n"
        '  "day_title": "Short poetic 3-6 word title for the day",\n'
        '  "mood": "2-3 word emotional mood (e.g. Cozy & Reflective, Quietly Energized)",\n'
        '  "mood_emoji": "single fitting emoji",\n'
        '  "mood_color": "#hex warm muted accent color matching the mood",\n'
        '  "palette": ["#hex1", "#hex2", "#hex3", "#hex4"],\n'
        '  "moments": [\n'
        "    {\n"
        '      "label": "Short 2-4 word sticker title",\n'
        '      "source_paragraph_id": "EXACT bracketed ID from the journal text above, e.g. maya-msg-3092",\n'
        '      "source_quote": "Short verbatim 6-18 word quote copied directly from that paragraph",\n'
        '      "art_prompt": "Concrete, charming visual subject for a single isolated die-cut sticker (no text, no words, no background scene clutter — focus on 1-2 iconic objects, cozy vignette, nature element, or playful metaphor)",\n'
        '      "is_hero": true\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Rules:\n"
        f"{count_rule}\n"
        "- If moments is non-empty, exactly ONE moment has is_hero: true (the signature emblem for the monthly calendar).\n"
        "- NEVER include text, letters, or words inside art_prompt; keep every sticker purely visual and iconic.\n"
        "- source_paragraph_id MUST exactly match one of the provided [ID] values."
    )

    user_prompt = f"Date: {date_str}{summary_block}\n\nJournal paragraphs:\n" + "\n".join(lines)

    if provider == "chatgpt":
        from ... import chatgpt as maya_chatgpt

        cg_model = _maya_chatgpt_model()
        msgs = [
            {"role": "system", "content": system_instruction},
            {"role": "user", "content": user_prompt},
        ]

        def _run_chatgpt_text() -> str:
            return "".join(maya_chatgpt.stream(msgs, cg_model))

        raw_text = await asyncio.to_thread(_run_chatgpt_text)
        usage_raw = {}
    elif provider == "openai":
        api_key = _get_openai_key()
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured in the environment.")
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                OPENAI_CHAT_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": user_prompt},
                    ],
                },
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"OpenAI analysis failed ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()
        raw_text = (data.get("choices") or [{}])[0].get("message", {}).get("content") or "{}"
        usage_raw = data.get("usage") or {}
    else:
        api_key = _get_gemini_key()
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not configured in the environment.")
        payload = {
            "model": model,
            "system_instruction": system_instruction,
            "input": user_prompt,
            "store": False,
            "generation_config": {"thinking_level": "low"},
        }
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                GEMINI_INTERACTIONS_URL,
                headers={
                    "x-goog-api-key": api_key,
                    "Api-Revision": API_REVISION,
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini analysis failed ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()
        raw_text = _extract_interaction_text(data)
        usage_raw = data.get("usage") or {}

    parsed = json.loads(_strip_json_fences(raw_text))
    inp_tok, out_tok, est_cost = _calc_text_cost(usage_raw, pricing)
    parsed["_usage"] = {
        "provider": provider,
        "model": model,
        "input_tokens": inp_tok,
        "output_tokens": out_tok,
        "estimated_cost_usd": est_cost,
    }

    valid_ids = {p["id"] for p in paragraphs}
    fallback_id = selected[0]["id"] if selected else None
    moments = parsed.get("moments") or []
    if sticker_count == 0 or sticker_count == "0":
        moments = []
    elif sticker_count != "auto":
        moments = moments[: min(max(int(sticker_count), 1), 4)]
    for i, m in enumerate(moments):
        if m.get("source_paragraph_id") not in valid_ids:
            m["source_paragraph_id"] = fallback_id
        m["is_hero"] = bool(m.get("is_hero")) if any(x.get("is_hero") for x in moments) else (i == 0)
    parsed["moments"] = moments

    return parsed


async def generate_sticker_png(
    art_prompt: str,
    vibe: str = "gouache",
    mood_hint: str = "",
    settings: dict[str, str] | None = None,
) -> bytes:
    """
    Generate a single die-cut scrapbook sticker illustration via the active provider
    (Gemini Nano Banana or OpenAI gpt-image-1) and wrap it in a crisp vinyl die-cut border.
    """
    s = resolve_ai_settings(settings)
    provider = s["image_provider"]
    model = s["image_model"]

    vibe_cfg = STYLE_VIBES.get(vibe, STYLE_VIBES["gouache"])
    mood_clause = f" Emotional atmosphere: {mood_hint}." if mood_hint else ""

    if provider == "chatgpt":
        from ... import chatgpt as maya_chatgpt

        token = await asyncio.to_thread(maya_chatgpt.access_token)
        cg_model = _maya_chatgpt_model()
        full_prompt = (
            f"{vibe_cfg['prompt']}.{mood_clause} "
            f"Subject: {art_prompt}. "
            "Single self-contained cohesive sticker subject centered with generous empty margin around it. "
            "Isolated on a transparent background with NO drop shadow, NO frame, NO border, NO text, and NO clutter."
        )
        async with httpx.AsyncClient(timeout=150.0) as client:
            resp = await client.post(
                f"{maya_chatgpt.API}/responses",
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": cg_model,
                    "input": full_prompt,
                    "store": False,
                    "tools": [
                        {
                            "type": "image_generation",
                            "background": "transparent",
                            "quality": "medium",
                            "size": "1024x1024",
                        }
                    ],
                    "tool_choice": {"type": "image_generation"},
                },
            )
            if resp.status_code in (400, 401, 403):
                raise RuntimeError(
                    f"ChatGPT plan image generation was rejected ({resp.status_code}). "
                    "Your ChatGPT subscription works great for Journal Reading — for stickers, "
                    "switch Sticker Illustrator to Gemini or OpenAI API in Models."
                )
            if resp.status_code >= 400:
                raise RuntimeError(f"ChatGPT image generation failed ({resp.status_code}): {resp.text[:300]}")
            data = resp.json()
        b64 = None
        for item in data.get("output") or []:
            if item.get("type") == "image_generation_call" and item.get("result"):
                b64 = item["result"]
                break
        if not b64:
            raise RuntimeError("ChatGPT response did not include a generated image.")
        return make_diecut_sticker(base64.b64decode(b64))

    elif provider == "openai":
        api_key = _get_openai_key()
        if not api_key:
            raise RuntimeError("OPENAI_API_KEY is not configured in the environment.")
        full_prompt = (
            f"{vibe_cfg['prompt']}.{mood_clause} "
            f"Subject: {art_prompt}. "
            "Single self-contained cohesive sticker subject centered with generous empty margin around it. "
            "Isolated on a transparent background with NO drop shadow, NO frame, NO border, NO text, and NO clutter."
        )
        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(
                OPENAI_IMAGES_URL,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": model,
                    "prompt": full_prompt,
                    "size": "1024x1024",
                    "quality": "medium",
                    "background": "transparent",
                    "output_format": "png",
                    "n": 1,
                },
            )
            if resp.status_code >= 400:
                raise RuntimeError(f"OpenAI image generation failed ({resp.status_code}): {resp.text[:400]}")
            data = resp.json()
        items = data.get("data") or []
        b64 = items[0].get("b64_json") if items else None
        if not b64:
            raise RuntimeError("OpenAI image response did not contain b64_json image bytes.")
        raw_img = base64.b64decode(b64)
        return make_diecut_sticker(raw_img)

    # Gemini image generation
    api_key = _get_gemini_key()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured in the environment.")

    full_prompt = (
        f"{vibe_cfg['prompt']}.{mood_clause} "
        f"Subject: {art_prompt}. "
        "Single self-contained cohesive subject centered with generous empty margin around it. "
        "Drawn on a completely pure flat solid white #FFFFFF background with NO drop shadow, "
        "NO frame, NO border, NO text, NO watermark, and NO background clutter."
    )

    payload = {
        "model": model,
        "input": full_prompt,
        "store": False,
        "response_modalities": ["image"],
        "generation_config": {
            "image_config": {
                "aspect_ratio": "1:1",
                "image_size": "1K",
            }
        },
    }

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(
            GEMINI_INTERACTIONS_BETA_URL,
            headers={
                "x-goog-api-key": api_key,
                "Api-Revision": API_REVISION,
                "Content-Type": "application/json",
            },
            json=payload,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Gemini image generation failed ({resp.status_code}): {resp.text[:400]}")
        data = resp.json()

    raw_img = _extract_interaction_image(data)
    if not raw_img:
        raise RuntimeError("Gemini image response did not contain image bytes.")

    return make_diecut_sticker(raw_img)
