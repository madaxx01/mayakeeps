import React, { useState } from "react";
import { Plus, Sparkles } from "lucide-react";
import type { StickerAsset } from "../types";
import { assetUrl } from "../api";

interface StickerGalleryProps {
  assets: StickerAsset[];
  activeDate: string;
  onPlaceAsset: (asset: StickerAsset) => Promise<void> | void;
}

export const StickerGallery: React.FC<StickerGalleryProps> = ({
  assets,
  activeDate,
  onPlaceAsset,
}) => {
  const [placingId, setPlacingId] = useState<string | null>(null);

  const handlePlace = async (asset: StickerAsset) => {
    setPlacingId(asset.id);
    try {
      await onPlaceAsset(asset);
    } finally {
      setPlacingId(null);
    }
  };

  return (
    <div className="gallery-shell paper-dotgrid">
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline", gap: 12, flexWrap: "wrap" }}>
        <div>
          <h1 className="calendar-month-title" style={{ fontSize: "1.75rem" }}>
            Sticker &amp; Snapshot Drawer
          </h1>
          <p style={{ margin: "4px 0 0", fontSize: "0.86rem", color: "var(--ink-soft)" }}>
            Your reusable sticker library. Pick any sticker to place a fresh copy on{" "}
            <strong>{activeDate || "your current page"}</strong>.
          </p>
        </div>
        <span style={{ fontSize: "0.82rem", fontWeight: 600, color: "var(--ink-muted)" }}>
          {assets.length} {assets.length === 1 ? "asset" : "assets"}
        </span>
      </div>

      {assets.length === 0 ? (
        <div
          style={{
            padding: "64px 20px",
            textAlign: "center",
            color: "var(--ink-soft)",
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 10,
          }}
        >
          <Sparkles size={28} color="var(--terracotta)" />
          <div>No stickers painted yet—open any day and click Illustrate This Day!</div>
        </div>
      ) : (
        <div className="sticker-grid">
          {assets.map((asset) => {
            const label = asset.label || (asset.kind === "photo" ? "Snapshot" : "Sticker");
            const isPlacing = placingId === asset.id;
            return (
              <button
                type="button"
                key={asset.id}
                className="sticker-card"
                disabled={isPlacing || !activeDate}
                onClick={() => handlePlace(asset)}
                title={`Place "${label}" on ${activeDate || "current page"}`}
                aria-label={`Place ${label} on ${activeDate || "current page"}`}
              >
                <img src={assetUrl(asset.image_url)} alt={label} />
                <div
                  style={{
                    fontFamily: "var(--font-hand)",
                    fontSize: "1.12rem",
                    fontWeight: 600,
                    textAlign: "center",
                    lineHeight: 1.15,
                    color: "var(--ink)",
                  }}
                >
                  {label}
                </div>
                <div style={{ fontSize: "0.72rem", color: "var(--ink-muted)" }}>
                  {asset.kind === "photo" ? "Snapshot" : asset.vibe}
                </div>
                <span className="sticker-card-cta">
                  <Plus size={12} /> {isPlacing ? "Placing..." : `Add to ${activeDate || "page"}`}
                </span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
