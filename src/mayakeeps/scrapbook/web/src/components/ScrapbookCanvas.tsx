import React, { useRef, useState } from "react";
import { RotateCw, Sparkles, Star, Upload } from "lucide-react";
import type { ScrapbookItem } from "../types";
import { assetUrl } from "../api";
import { getInkStamp, getWashiPattern } from "../decorations";

interface ScrapbookCanvasProps {
  items: ScrapbookItem[];
  selectedItemId: string | null;
  pulsingItemId: string | null;
  heroItemId: string | null;
  isIllustrating: boolean;
  onSelectItem: (item: ScrapbookItem | null) => void;
  onUpdateItemLocal: (itemId: string, patch: Partial<ScrapbookItem>) => void;
  onCommitItem: (itemId: string, patch: Partial<ScrapbookItem>) => void;
  onIllustrate: () => void;
  onDropFiles: (files: FileList) => void;
}

type DragState =
  | {
      mode: "move";
      itemId: string;
      startX: number;
      startY: number;
      origX: number;
      origY: number;
    }
  | {
      mode: "resize";
      itemId: string;
      startX: number;
      startY: number;
      origW: number;
      origH: number;
      freeAspect: boolean;
      rotationDeg: number;
    }
  | {
      mode: "rotate";
      itemId: string;
      centerX: number;
      centerY: number;
      startAngle: number;
      origRot: number;
    };

export const ScrapbookCanvas: React.FC<ScrapbookCanvasProps> = ({
  items,
  selectedItemId,
  pulsingItemId,
  heroItemId,
  isIllustrating,
  onSelectItem,
  onUpdateItemLocal,
  onCommitItem,
  onIllustrate,
  onDropFiles,
}) => {
  const boardRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<DragState | null>(null);
  const latestPatchRef = useRef<Partial<ScrapbookItem> | null>(null);
  const [isDragOver, setIsDragOver] = useState(false);

  const startMove = (e: React.PointerEvent, item: ScrapbookItem) => {
    e.stopPropagation();
    onSelectItem(item);
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragRef.current = {
      mode: "move",
      itemId: item.id,
      startX: e.clientX,
      startY: e.clientY,
      origX: item.x,
      origY: item.y,
    };
    latestPatchRef.current = null;
  };

  const startResize = (e: React.PointerEvent, item: ScrapbookItem) => {
    e.stopPropagation();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    const isWashiTape = item.kind === "tape" && item.frame_style !== "stamp";
    dragRef.current = {
      mode: "resize",
      itemId: item.id,
      startX: e.clientX,
      startY: e.clientY,
      origW: item.width,
      origH: item.height,
      freeAspect: isWashiTape,
      rotationDeg: item.rotation || 0,
    };
    latestPatchRef.current = null;
  };

  const startRotate = (e: React.PointerEvent, item: ScrapbookItem) => {
    e.stopPropagation();
    const board = boardRef.current;
    if (!board) return;
    const rect = board.getBoundingClientRect();
    const centerX = rect.left + item.x + item.width / 2;
    const centerY = rect.top + item.y + item.height / 2;
    const startAngle = Math.atan2(e.clientY - centerY, e.clientX - centerX);
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    dragRef.current = {
      mode: "rotate",
      itemId: item.id,
      centerX,
      centerY,
      startAngle,
      origRot: item.rotation,
    };
    latestPatchRef.current = null;
  };

  const handlePointerMove = (e: React.PointerEvent) => {
    const drag = dragRef.current;
    if (!drag) return;

    if (drag.mode === "move") {
      const dx = e.clientX - drag.startX;
      const dy = e.clientY - drag.startY;
      const patch = {
        x: Math.round(drag.origX + dx),
        y: Math.round(drag.origY + dy),
      };
      latestPatchRef.current = patch;
      onUpdateItemLocal(drag.itemId, patch);
    } else if (drag.mode === "resize") {
      const dx = e.clientX - drag.startX;
      const dy = e.clientY - drag.startY;
      let patch: Partial<ScrapbookItem>;
      if (drag.freeAspect) {
        // Project pointer delta onto the tape's local rotated axes so length & thickness adjust independently
        const rad = (-drag.rotationDeg * Math.PI) / 180;
        const localDx = dx * Math.cos(rad) - dy * Math.sin(rad);
        const localDy = dx * Math.sin(rad) + dy * Math.cos(rad);
        const newW = Math.max(48, Math.min(440, Math.round(drag.origW + localDx)));
        const newH = Math.max(12, Math.min(72, Math.round(drag.origH + localDy)));
        patch = { width: newW, height: newH };
      } else {
        const delta = (dx + dy) * 0.65;
        const ratio = drag.origH / Math.max(drag.origW, 1);
        const newW = Math.max(56, Math.min(440, Math.round(drag.origW + delta)));
        const newH = Math.max(56, Math.min(480, Math.round(newW * ratio)));
        patch = { width: newW, height: newH };
      }
      latestPatchRef.current = patch;
      onUpdateItemLocal(drag.itemId, patch);
    } else if (drag.mode === "rotate") {
      const curAngle = Math.atan2(e.clientY - drag.centerY, e.clientX - drag.centerX);
      const deg = ((curAngle - drag.startAngle) * 180) / Math.PI;
      const patch = { rotation: Math.round((drag.origRot + deg) * 10) / 10 };
      latestPatchRef.current = patch;
      onUpdateItemLocal(drag.itemId, patch);
    }
  };

  const handlePointerUp = () => {
    const drag = dragRef.current;
    if (!drag) return;
    const patch = latestPatchRef.current;
    dragRef.current = null;
    latestPatchRef.current = null;
    if (patch) {
      onCommitItem(drag.itemId, patch);
    }
  };

  const renderItemBody = (item: ScrapbookItem) => {
    if (item.kind === "note") {
      return (
        <div className="sticky-note" style={{ background: item.tape_color || undefined }}>
          <span>{item.caption || item.label || "A tiny note..."}</span>
        </div>
      );
    }

    if (item.kind === "tape" && item.frame_style === "stamp") {
      const stamp = getInkStamp(item.tape_color || item.label);
      return (
        <div
          style={{
            width: "100%",
            height: "100%",
            display: "grid",
            placeItems: "center",
            pointerEvents: "none",
          }}
        >
          <svg
            viewBox="0 0 64 64"
            width="100%"
            height="100%"
            fill="none"
            stroke={stamp.color}
            strokeWidth="2.6"
            strokeLinecap="round"
            strokeLinejoin="round"
            style={{ opacity: 0.86, filter: "drop-shadow(0 1px 1px rgba(46,34,24,0.12))" }}
          >
            <path d={stamp.svgPath} />
          </svg>
        </div>
      );
    }

    if (item.kind === "tape") {
      const pat = getWashiPattern(item.tape_color);
      return (
        <div
          style={{
            width: "100%",
            height: "100%",
            background: pat.cssBackground,
            backgroundSize: pat.id.includes("honey") || pat.id.includes("indigo") ? "14px 14px" : undefined,
            opacity: 0.84,
            boxShadow: "0 3px 6px rgba(46,34,24,0.14)",
            clipPath:
              "polygon(0% 10%, 2% 0%, 98% 2%, 100% 12%, 98% 92%, 96% 100%, 3% 97%, 0% 88%)",
            pointerEvents: "none",
          }}
        />
      );
    }

    const src = assetUrl(item.image_url);

    if (item.frame_style === "polaroid") {
      return (
        <div className="polaroid-card">
          <div
            className="washi-tape"
            style={{ background: item.tape_color || "#e4c298" }}
          />
          <img
            src={src}
            alt={item.label}
            className="polaroid-photo"
            draggable={false}
          />
          <div className="polaroid-caption">{item.caption || item.label}</div>
        </div>
      );
    }

    if (item.frame_style === "taped") {
      return (
        <div className="taped-card">
          <div
            className="washi-tape"
            style={{ background: item.tape_color || "#c7d4be" }}
          />
          <img
            src={src}
            alt={item.label}
            className="polaroid-photo"
            style={{ height: "100%" }}
            draggable={false}
          />
        </div>
      );
    }

    return (
      <img
        src={src}
        alt={item.label}
        className="sticker-img"
        draggable={false}
      />
    );
  };

  return (
    <div
      ref={boardRef}
      className="canvas-board"
      style={{
        outline: isDragOver ? "2.5px dashed var(--terracotta)" : undefined,
        background: isDragOver ? "rgba(196, 104, 72, 0.06)" : undefined,
      }}
      onClick={() => onSelectItem(null)}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerUp}
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragOver(true);
      }}
      onDragLeave={() => setIsDragOver(false)}
      onDrop={(e) => {
        e.preventDefault();
        setIsDragOver(false);
        if (e.dataTransfer.files?.length) {
          onDropFiles(e.dataTransfer.files);
        }
      }}
    >
      {items.length === 0 && (
        <div className="canvas-empty">
          <div className="canvas-empty-stamp">
            <Sparkles size={30} />
          </div>
          <h3>This page is waiting for ink & stickers</h3>
          <p>
            Let your AI personal illustrator read today&apos;s memories and paint custom
            die-cut stickers—or drag &amp; drop a real photo right onto the page.
          </p>
          <button
            className="btn btn-primary"
            onClick={(e) => {
              e.stopPropagation();
              onIllustrate();
            }}
            disabled={isIllustrating}
          >
            <Sparkles size={15} />
            {isIllustrating ? "Painting today's stickers..." : "Illustrate This Day"}
          </button>
          <div
            style={{
              display: "flex",
              alignItems: "center",
              gap: 6,
              fontSize: "0.75rem",
              color: "var(--ink-muted)",
              marginTop: 4,
            }}
          >
            <Upload size={13} /> Tip: You can drag &amp; drop photos anywhere here
          </div>
        </div>
      )}

      {items.map((item) => {
        const isSelected = item.id === selectedItemId;
        const isPulsing = item.id === pulsingItemId;
        const isHero = item.id === heroItemId;

        return (
          <div
            key={item.id}
            role="button"
            tabIndex={0}
            aria-label={
              item.source_quote
                ? `${item.label}. Linked memory: ${item.source_quote}`
                : item.label || item.kind
            }
            aria-pressed={isSelected}
            className={`scrap-item ${isSelected ? "selected" : ""} ${
              isPulsing ? "pulse-highlight" : ""
            }`}
            style={{
              left: item.x,
              top: item.y,
              width: item.width,
              height: item.height,
              zIndex: item.z_index,
              transform: `rotate(${item.rotation}deg)`,
            }}
            title={
              item.source_quote
                ? `${item.label} — "${item.source_quote}" (click to highlight memory)`
                : item.label
            }
            onPointerDown={(e) => startMove(e, item)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onSelectItem(item);
              }
            }}
            onClick={(e) => e.stopPropagation()}
          >
            {renderItemBody(item)}

            {isHero && (
              <div className="hero-crown-badge" title="Calendar Hero Sticker">
                <Star size={12} fill="#fff" />
              </div>
            )}

            {isSelected && (
              <>
                <div
                  className="handle-rotate"
                  title="Drag to rotate"
                  onPointerDown={(e) => startRotate(e, item)}
                >
                  <RotateCw size={11} />
                </div>
                <div
                  className="handle-resize"
                  title="Drag to resize"
                  onPointerDown={(e) => startResize(e, item)}
                />
              </>
            )}
          </div>
        );
      })}
    </div>
  );
};
