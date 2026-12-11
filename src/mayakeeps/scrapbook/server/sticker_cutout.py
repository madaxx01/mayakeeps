"""Turn generated illustrations into real transparent-background die-cut vinyl stickers."""

from __future__ import annotations

import io
from collections import deque
from PIL import Image, ImageFilter


def _color_dist_sq(c1: tuple[int, int, int], c2: tuple[int, int, int]) -> int:
    return (c1[0] - c2[0]) ** 2 + (c1[1] - c2[1]) ** 2 + (c1[2] - c2[2]) ** 2


def make_diecut_sticker(
    image_bytes: bytes,
    max_dim: int = 560,
    border_px: int = 14,
    tolerance: int = 38,
) -> bytes:
    """
    Remove the connected outer background via border flood-fill (preserving interior
    whites!), add a crisp warm-white die-cut vinyl sticker outline, crop cleanly,
    and return PNG bytes with full alpha transparency.
    """
    img = Image.open(io.BytesIO(image_bytes)).convert("RGBA")

    # Work at a consistent resolution so border thickness is uniform across stickers.
    img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    w, h = img.size
    px = img.load()

    # Sample corners to estimate background color (fallback to pure white).
    corners = [px[0, 0][:3], px[w - 1, 0][:3], px[0, h - 1][:3], px[w - 1, h - 1][:3]]
    bg = (
        sum(c[0] for c in corners) // 4,
        sum(c[1] for c in corners) // 4,
        sum(c[2] for c in corners) // 4,
    )

    # Only key out if the corners look like a light/solid studio backdrop.
    hard_tol_sq = tolerance * tolerance
    soft_tol_sq = (tolerance + 26) ** 2

    visited = bytearray(w * h)
    bg_mask = bytearray(w * h)
    q: deque[tuple[int, int]] = deque()

    def try_seed(x: int, y: int) -> None:
        idx = y * w + x
        if visited[idx]:
            return
        r, g, b, a = px[x, y]
        if a < 16 or _color_dist_sq((r, g, b), bg) <= hard_tol_sq:
            visited[idx] = 1
            bg_mask[idx] = 1
            q.append((x, y))

    for x in range(w):
        try_seed(x, 0)
        try_seed(x, h - 1)
    for y in range(h):
        try_seed(0, y)
        try_seed(w - 1, y)

    while q:
        cx, cy = q.popleft()
        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                nidx = ny * w + nx
                if not visited[nidx]:
                    r, g, b, a = px[nx, ny]
                    if a < 16 or _color_dist_sq((r, g, b), bg) <= hard_tol_sq:
                        visited[nidx] = 1
                        bg_mask[nidx] = 1
                        q.append((nx, ny))

    # Build foreground alpha mask with gentle edge feathering on near-bg boundary pixels.
    fg_alpha = Image.new("L", (w, h), 255)
    fg_px = fg_alpha.load()
    for y in range(h):
        row_off = y * w
        for x in range(w):
            if bg_mask[row_off + x]:
                fg_px[x, y] = 0
            else:
                # Soften 1px fringe touching background
                r, g, b, a = px[x, y]
                if a < 255:
                    fg_px[x, y] = a
                else:
                    dist_sq = _color_dist_sq((r, g, b), bg)
                    if dist_sq < soft_tol_sq:
                        # Check if adjacent to background
                        touches_bg = False
                        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                            if 0 <= nx < w and 0 <= ny < h and bg_mask[ny * w + nx]:
                                touches_bg = True
                                break
                        if touches_bg:
                            ratio = max(0.0, (dist_sq - hard_tol_sq) / max(1, (soft_tol_sq - hard_tol_sq)))
                            fg_px[x, y] = int(255 * ratio)

    # Remove tiny stray speckles outside the main subject
    fg_alpha = fg_alpha.filter(ImageFilter.MedianFilter(size=3))

    # Pad canvas so the die-cut vinyl border never clips against the image edge
    pad = border_px + 12
    cw, ch = w + pad * 2, h + pad * 2

    padded_fg = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    subject = img.copy()
    subject.putalpha(fg_alpha)
    padded_fg.paste(subject, (pad, pad))

    padded_alpha = Image.new("L", (cw, ch), 0)
    padded_alpha.paste(fg_alpha, (pad, pad))

    # Dilate alpha mask smoothly to create the crisp warm-white die-cut vinyl border
    dilated = padded_alpha
    # Repeated small max filters approximate a circular dilation cleanly
    steps = max(2, border_px // 3)
    for _ in range(steps):
        dilated = dilated.filter(ImageFilter.MaxFilter(size=7))
    dilated = dilated.filter(ImageFilter.GaussianBlur(radius=2.2))
    # Sharpen edge back into a crisp vinyl sticker contour
    vinyl_alpha = dilated.point(lambda p: 255 if p > 110 else (int((p - 60) * 5.1) if p > 60 else 0))

    # Warm paper-white vinyl backing (#FFFDF8)
    vinyl = Image.new("RGBA", (cw, ch), (255, 253, 248, 255))
    vinyl.putalpha(vinyl_alpha)

    # Composite the illustration cleanly on top of the vinyl backing
    combined = Image.alpha_composite(vinyl, padded_fg)

    # Tight crop to visible sticker bounds + tiny 6px breathing margin
    bbox = combined.getbbox()
    if bbox:
        left = max(0, bbox[0] - 6)
        top = max(0, bbox[1] - 6)
        right = min(cw, bbox[2] + 6)
        bottom = min(ch, bbox[3] + 6)
        combined = combined.crop((left, top, right, bottom))

    out = io.BytesIO()
    combined.save(out, format="PNG", optimize=True)
    return out.getvalue()
