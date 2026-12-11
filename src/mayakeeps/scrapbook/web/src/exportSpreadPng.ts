import type { DayDetail } from "./types";
import { assetUrl } from "./api";
import { getInkStamp, getWashiPattern } from "./decorations";

function loadImage(src: string): Promise<HTMLImageElement | null> {
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    img.onload = () => resolve(img);
    img.onerror = () => resolve(null);
    img.src = src;
  });
}

function wrapLines(
  ctx: CanvasRenderingContext2D,
  text: string,
  maxWidth: number,
  maxLines: number
): string[] {
  const words = text.replace(/\s+/g, " ").trim().split(" ");
  const lines: string[] = [];
  let cur = "";
  for (const w of words) {
    const test = cur ? `${cur} ${w}` : w;
    if (ctx.measureText(test).width > maxWidth && cur) {
      lines.push(cur);
      cur = w;
      if (lines.length >= maxLines) break;
    } else {
      cur = test;
    }
  }
  if (cur && lines.length < maxLines) lines.push(cur);
  return lines;
}

/**
 * Render the open two-page Keepsake scrapbook spread to a crisp 2x PNG and download it.
 */
export async function exportSpreadAsPng(day: DayDetail): Promise<void> {
  const W = 1240;
  const H = 780;
  const scale = 2;

  const canvas = document.createElement("canvas");
  canvas.width = W * scale;
  canvas.height = H * scale;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  ctx.scale(scale, scale);

  // Desk backdrop
  ctx.fillStyle = "#ebe3d5";
  ctx.fillRect(0, 0, W, H);

  // Linen hardcover book frame
  const bx = 26;
  const by = 24;
  const bw = W - 52;
  const bh = H - 48;
  ctx.fillStyle = "#5b4a3f";
  ctx.beginPath();
  ctx.roundRect(bx, by, bw, bh, 22);
  ctx.fill();

  // Cream paper spread
  const px = bx + 16;
  const py = by + 16;
  const pw = bw - 32;
  const ph = bh - 32;
  const midX = px + pw / 2;

  ctx.fillStyle = "#fcf9f2";
  ctx.beginPath();
  ctx.roundRect(px, py, pw, ph, 12);
  ctx.fill();

  // Paper pattern
  const pStyle = day.meta.paper_style || "dotgrid";
  if (pStyle === "dotgrid") {
    ctx.fillStyle = "rgba(116, 98, 82, 0.22)";
    for (let x = px + 18; x < px + pw - 10; x += 20) {
      for (let y = py + 18; y < py + ph - 10; y += 20) {
        ctx.beginPath();
        ctx.arc(x, y, 1.1, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  } else if (pStyle === "ruled") {
    ctx.strokeStyle = "rgba(130, 112, 96, 0.18)";
    ctx.lineWidth = 1;
    for (let y = py + 36; y < py + ph - 16; y += 28) {
      ctx.beginPath();
      ctx.moveTo(px + 12, y);
      ctx.lineTo(px + pw - 12, y);
      ctx.stroke();
    }
  } else if (pStyle === "graph") {
    ctx.strokeStyle = "rgba(124, 108, 92, 0.13)";
    ctx.lineWidth = 1;
    for (let x = px + 20; x < px + pw; x += 20) {
      ctx.beginPath();
      ctx.moveTo(x, py);
      ctx.lineTo(x, py + ph);
      ctx.stroke();
    }
    for (let y = py + 20; y < py + ph; y += 20) {
      ctx.beginPath();
      ctx.moveTo(px, y);
      ctx.lineTo(px + pw, y);
      ctx.stroke();
    }
  }

  // Spine gutter shadow
  const spineGrad = ctx.createLinearGradient(midX - 24, 0, midX + 24, 0);
  spineGrad.addColorStop(0, "rgba(61,46,35,0)");
  spineGrad.addColorStop(0.5, "rgba(61,46,35,0.16)");
  spineGrad.addColorStop(1, "rgba(61,46,35,0)");
  ctx.fillStyle = spineGrad;
  ctx.fillRect(midX - 24, py, 48, ph);

  // Ribbon bookmark
  ctx.fillStyle = "#b85038";
  ctx.beginPath();
  ctx.moveTo(midX - 11, by);
  ctx.lineTo(midX + 11, by);
  ctx.lineTo(midX + 11, by + 44);
  ctx.lineTo(midX, by + 35);
  ctx.lineTo(midX - 11, by + 44);
  ctx.closePath();
  ctx.fill();

  // LEFT PAGE: Date, Title, Mood & Journal Text
  const lx = px + 36;
  const lw = pw / 2 - 72;
  const [yy, mm, dd] = day.date.split("-").map(Number);
  const dt = new Date(yy, (mm || 1) - 1, dd || 1);
  const weekday = dt.toLocaleDateString("en-US", { weekday: "long" }).toUpperCase();
  const displayDate = dt.toLocaleDateString("en-US", {
    month: "long",
    day: "numeric",
    year: "numeric",
  });

  ctx.fillStyle = "#c46848";
  ctx.font = "700 12px 'Plus Jakarta Sans', sans-serif";
  ctx.fillText(weekday, lx, py + 44);

  ctx.fillStyle = "#2f2620";
  ctx.font = "700 28px Fraunces, Georgia, serif";
  ctx.fillText(displayDate, lx, py + 76);

  let curY = py + 104;
  if (day.meta.title) {
    ctx.fillStyle = "#6c5e53";
    ctx.font = "600 24px Caveat, cursive";
    ctx.fillText(`“${day.meta.title}”`, lx, curY);
    curY += 22;
  }

  if (day.meta.mood) {
    ctx.fillStyle = "#6c5e53";
    ctx.font = "600 13px 'Plus Jakarta Sans', sans-serif";
    const moodText = `${day.meta.mood_emoji || "✦"} ${day.meta.mood}`;
    const mw = ctx.measureText(moodText).width + 20;
    ctx.fillStyle = "rgba(196, 104, 72, 0.13)";
    ctx.beginPath();
    ctx.roundRect(lx + lw - mw, py + 34, mw, 26, 13);
    ctx.fill();
    ctx.fillStyle = "#2f2620";
    ctx.fillText(moodText, lx + lw - mw + 10, py + 51);
  }

  // Divider line
  ctx.strokeStyle = "rgba(92, 75, 64, 0.2)";
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(lx, curY + 6);
  ctx.lineTo(lx + lw, curY + 6);
  ctx.stroke();
  ctx.setLineDash([]);
  curY += 28;

  // Summary callout if present
  if (day.summaries.length > 0) {
    ctx.font = "italic 13.5px Lora, Georgia, serif";
    const sumLines = wrapLines(ctx, day.summaries[0], lw - 24, 4);
    const boxH = sumLines.length * 19 + 18;
    ctx.fillStyle = "rgba(235, 224, 204, 0.5)";
    ctx.beginPath();
    ctx.roundRect(lx, curY, lw, boxH, 8);
    ctx.fill();
    ctx.fillStyle = "#c46848";
    ctx.fillRect(lx, curY, 3, boxH);
    ctx.fillStyle = "#5f5247";
    sumLines.forEach((line, idx) => {
      ctx.fillText(line, lx + 12, curY + 20 + idx * 19);
    });
    curY += boxH + 16;
  }

  // Journal paragraphs
  ctx.font = "400 14.5px Lora, Georgia, serif";
  const maxY = py + ph - 32;
  for (const p of day.paragraphs) {
    if (curY > maxY - 26) break;
    ctx.fillStyle = "#9b8c7f";
    ctx.font = "600 11px 'Plus Jakarta Sans', sans-serif";
    ctx.fillText(`${p.source === "local" ? "Note" : "You"} · ${p.time_label}`, lx, curY);
    curY += 18;
    ctx.fillStyle = "#2f2620";
    ctx.font = "400 14.5px Lora, Georgia, serif";
    const lines = wrapLines(ctx, p.text, lw, 5);
    for (const line of lines) {
      if (curY > maxY) break;
      ctx.fillText(line, lx, curY);
      curY += 21;
    }
    curY += 12;
  }

  // RIGHT PAGE: Render all stickers, Polaroids, tape, stamps, notes
  const rx = midX + 26;
  const ry = py + 48;
  const sortedItems = [...day.items].sort((a, b) => a.z_index - b.z_index);

  ctx.save();
  ctx.beginPath();
  ctx.rect(midX + 2, py, pw / 2 - 2, ph);
  ctx.clip();

  for (const item of sortedItems) {
    const cx = rx + item.x + item.width / 2;
    const cy = ry + item.y + item.height / 2;
    ctx.save();
    ctx.translate(cx, cy);
    ctx.rotate((item.rotation * Math.PI) / 180);

    if (item.kind === "note") {
      ctx.shadowColor = "rgba(46,34,24,0.22)";
      ctx.shadowBlur = 12;
      ctx.shadowOffsetY = 6;
      ctx.fillStyle = item.tape_color || "#fff2b2";
      ctx.fillRect(-item.width / 2, -item.height / 2, item.width, item.height);
      ctx.shadowColor = "transparent";
      ctx.fillStyle = "#4b3d2d";
      ctx.font = "600 20px Caveat, cursive";
      ctx.textAlign = "center";
      const noteLines = wrapLines(ctx, item.caption || item.label, item.width - 24, 4);
      noteLines.forEach((l, i) => {
        ctx.fillText(l, 0, -((noteLines.length - 1) * 12) + i * 24);
      });
    } else if (item.kind === "tape" && item.frame_style === "stamp") {
      const stamp = getInkStamp(item.tape_color || item.label);
      const path = new Path2D(stamp.svgPath);
      const sc = Math.min(item.width, item.height) / 64;
      ctx.scale(sc, sc);
      ctx.translate(-32, -32);
      ctx.strokeStyle = stamp.color;
      ctx.lineWidth = 2.6;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      ctx.globalAlpha = 0.86;
      ctx.stroke(path);
    } else if (item.kind === "tape") {
      const pat = getWashiPattern(item.tape_color);
      ctx.globalAlpha = 0.82;
      ctx.fillStyle = pat.bg;
      ctx.fillRect(-item.width / 2, -item.height / 2, item.width, item.height);
    } else if (item.image_url) {
      const img = await loadImage(assetUrl(item.image_url));
      if (img) {
        if (item.frame_style === "polaroid") {
          ctx.shadowColor = "rgba(46,34,24,0.26)";
          ctx.shadowBlur = 16;
          ctx.shadowOffsetY = 8;
          ctx.fillStyle = "#fffdf9";
          ctx.fillRect(-item.width / 2, -item.height / 2, item.width, item.height);
          ctx.shadowColor = "transparent";
          ctx.drawImage(
            img,
            -item.width / 2 + 10,
            -item.height / 2 + 10,
            item.width - 20,
            item.height - 44
          );
          ctx.fillStyle = "#6c5e53";
          ctx.font = "600 17px Caveat, cursive";
          ctx.textAlign = "center";
          ctx.fillText(item.caption || item.label, 0, item.height / 2 - 11);
        } else {
          ctx.shadowColor = "rgba(46,34,24,0.22)";
          ctx.shadowBlur = 10;
          ctx.shadowOffsetY = 5;
          const imgRatio = img.width / Math.max(img.height, 1);
          const boxRatio = item.width / Math.max(item.height, 1);
          let dw = item.width;
          let dh = item.height;
          if (imgRatio > boxRatio) dh = dw / imgRatio;
          else dw = dh * imgRatio;
          ctx.drawImage(img, -dw / 2, -dh / 2, dw, dh);
        }
      }
    }
    ctx.restore();
  }
  ctx.restore();

  // Trigger download
  const link = document.createElement("a");
  link.download = `keepsake-${day.date}.png`;
  link.href = canvas.toDataURL("image/png");
  link.click();
}
