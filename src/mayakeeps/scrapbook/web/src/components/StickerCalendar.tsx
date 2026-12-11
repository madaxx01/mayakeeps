import React, { useMemo, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Feather, Loader2, Sparkles, Square } from "lucide-react";
import type { DaySummary, PricingInfo, StickerCountOption, VibeOption } from "../types";
import { api, assetUrl, formatEstCost } from "../api";
import { Modal } from "./Modal";

interface StickerCalendarProps {
  days: DaySummary[];
  yearMonth: string; // YYYY-MM controlled by App for browser history
  onChangeMonth: (ym: string) => void;
  vibes: Record<string, VibeOption>;
  pricing?: PricingInfo;
  onOpenDay: (date: string) => void;
  onRefreshDays: () => Promise<void>;
  onRefreshUsage: () => void;
  onToast: (msg: string) => void;
}

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

export const StickerCalendar: React.FC<StickerCalendarProps> = ({
  days,
  yearMonth,
  onChangeMonth,
  vibes,
  pricing,
  onOpenDay,
  onRefreshDays,
  onRefreshUsage,
  onToast,
}) => {
  const [batchOpen, setBatchOpen] = useState(false);
  const [batchVibe, setBatchVibe] = useState("gouache");
  const [batchCount, setBatchCount] = useState<StickerCountOption>("1");
  const [onlyUnillustrated, setOnlyUnillustrated] = useState(true);
  const [batchRunning, setBatchRunning] = useState(false);
  const [batchProgress, setBatchProgress] = useState<{
    message: string;
    current: number;
    total: number;
    cost: number;
  } | null>(null);
  const esRef = useRef<EventSource | null>(null);

  const dayMap = useMemo(() => {
    const m: Record<string, DaySummary> = {};
    for (const d of days) m[d.date] = d;
    return m;
  }, [days]);

  const [year, month] = yearMonth.split("-").map(Number);

  const cells = useMemo(() => {
    const first = new Date(year, month - 1, 1);
    const startDow = first.getDay();
    const daysInMonth = new Date(year, month, 0).getDate();
    const result: Array<{ date: string; dayNum: number; inMonth: boolean }> = [];

    const prevLast = new Date(year, month - 1, 0).getDate();
    for (let i = startDow - 1; i >= 0; i--) {
      const prevDt = new Date(year, month - 2, prevLast - i);
      result.push({
        date: `${prevDt.getFullYear()}-${String(prevDt.getMonth() + 1).padStart(
          2,
          "0"
        )}-${String(prevDt.getDate()).padStart(2, "0")}`,
        dayNum: prevDt.getDate(),
        inMonth: false,
      });
    }

    for (let d = 1; d <= daysInMonth; d++) {
      result.push({
        date: `${year}-${String(month).padStart(2, "0")}-${String(d).padStart(2, "0")}`,
        dayNum: d,
        inMonth: true,
      });
    }

    while (result.length % 7 !== 0) {
      const nextNum = result.length - (startDow + daysInMonth) + 1;
      const nextDt = new Date(year, month, nextNum);
      result.push({
        date: `${nextDt.getFullYear()}-${String(nextDt.getMonth() + 1).padStart(
          2,
          "0"
        )}-${String(nextDt.getDate()).padStart(2, "0")}`,
        dayNum: nextDt.getDate(),
        inMonth: false,
      });
    }
    return result;
  }, [year, month]);

  const shiftMonth = (delta: number) => {
    const dt = new Date(year, month - 1 + delta, 1);
    onChangeMonth(`${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}`);
  };

  const monthLabel = new Date(year, month - 1, 1).toLocaleDateString("en-US", {
    month: "long",
    year: "numeric",
  });

  const monthDays = days.filter(
    (d) => d.date.startsWith(yearMonth) && (d.has_maya || d.has_local_entry)
  );
  const illustratedCount = monthDays.filter((d) => d.hero_image_url).length;
  const targetCount = onlyUnillustrated
    ? monthDays.filter((d) => !d.illustrated).length
    : monthDays.length;

  const startBatch = () => {
    if (targetCount === 0) return;
    setBatchOpen(false);
    setBatchRunning(true);
    setBatchProgress({
      message: `Preparing ${targetCount} days in ${monthLabel}...`,
      current: 0,
      total: targetCount,
      cost: 0,
    });

    const url = api.illustrateMonthStreamUrl(yearMonth, {
      vibe: batchVibe,
      sticker_count: batchCount,
      only_unillustrated: onlyUnillustrated,
    });
    const es = new EventSource(url);
    esRef.current = es;

    es.addEventListener("progress", (ev) => {
      const d = JSON.parse((ev as MessageEvent).data);
      setBatchProgress({
        message: d.message,
        current: d.current ?? 0,
        total: d.total ?? targetCount,
        cost: d.cost_so_far_usd ?? 0,
      });
    });

    es.addEventListener("day_done", (ev) => {
      const d = JSON.parse((ev as MessageEvent).data);
      setBatchProgress({
        message: `Finished ${d.date}${d.title ? ` — “${d.title}”` : ""}`,
        current: d.current ?? 0,
        total: d.total ?? targetCount,
        cost: d.cost_so_far_usd ?? 0,
      });
      onRefreshDays();
      onRefreshUsage();
    });

    es.addEventListener("done", (ev) => {
      const d = JSON.parse((ev as MessageEvent).data);
      es.close();
      esRef.current = null;
      setBatchRunning(false);
      setBatchProgress(null);
      onRefreshDays();
      onRefreshUsage();
      onToast(
        `Illustrated ${d.completed} day${d.completed === 1 ? "" : "s"} (est. $${Number(
          d.cost_usd || 0
        ).toFixed(3)})`
      );
    });

    es.onerror = () => {
      es.close();
      esRef.current = null;
      setBatchRunning(false);
      onRefreshDays();
      onToast("Batch illustration stopped.");
    };
  };

  const stopBatch = () => {
    esRef.current?.close();
    esRef.current = null;
    setBatchRunning(false);
    setBatchProgress(null);
    onRefreshDays();
    onToast("Batch illustration cancelled — completed days were saved.");
  };

  return (
    <div className="calendar-shell paper-dotgrid">
      <div className="calendar-header">
        <div>
          <h1 className="calendar-month-title">{monthLabel}</h1>
          <div style={{ fontSize: "0.84rem", color: "var(--ink-soft)", marginTop: 4 }}>
            {monthDays.length} journal {monthDays.length === 1 ? "day" : "days"} ·{" "}
            {illustratedCount} with calendar stickers
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
          <button
            className="btn btn-primary btn-sm"
            onClick={() => setBatchOpen(true)}
            disabled={batchRunning || monthDays.length === 0}
          >
            {batchRunning ? (
              <Loader2 size={14} className="spin" />
            ) : (
              <Sparkles size={14} />
            )}
            Illustrate Month
          </button>
          <button className="btn btn-sm" onClick={() => shiftMonth(-1)}>
            <ChevronLeft size={15} /> Previous
          </button>
          <button className="btn btn-sm" onClick={() => shiftMonth(1)}>
            Next <ChevronRight size={15} />
          </button>
        </div>
      </div>

      {batchRunning && batchProgress && (
        <div className="progress-banner" style={{ marginBottom: 16 }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontWeight: 600, fontSize: "0.84rem" }}>
              <Loader2 size={15} className="spin" />
              <span>{batchProgress.message}</span>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <span style={{ fontSize: "0.78rem", color: "var(--ink-soft)" }}>
                {batchProgress.current}/{batchProgress.total} · Est. ${batchProgress.cost.toFixed(3)}
              </span>
              <button className="btn btn-sm" onClick={stopBatch}>
                <Square size={12} /> Stop
              </button>
            </div>
          </div>
          <div className="progress-track">
            <div
              className="progress-fill"
              style={{
                width: `${Math.round(
                  (batchProgress.current / Math.max(batchProgress.total, 1)) * 100
                )}%`,
              }}
            />
          </div>
        </div>
      )}

      <div className="calendar-weekdays">
        {WEEKDAYS.map((w) => (
          <div key={w} className="calendar-weekday">
            {w}
          </div>
        ))}
      </div>

      <div className="calendar-grid">
        {cells.map((cell) => {
          const info = dayMap[cell.date];
          const hasEntry = Boolean(info && (info.has_maya || info.has_local_entry || info.item_count > 0));

          return (
            <div
              key={cell.date}
              role={cell.inMonth ? "button" : undefined}
              tabIndex={cell.inMonth ? 0 : -1}
              aria-label={
                info
                  ? `${cell.date}${info.title ? `, ${info.title}` : ""}${
                      info.hero_label ? `, sticker: ${info.hero_label}` : ""
                    }`
                  : `${cell.date}, start a page`
              }
              className={`cal-cell ${!cell.inMonth ? "outside" : ""} ${
                hasEntry ? "has-entry" : ""
              }`}
              onClick={() => cell.inMonth && onOpenDay(cell.date)}
              onKeyDown={(e) => {
                if (cell.inMonth && (e.key === "Enter" || e.key === " ")) {
                  e.preventDefault();
                  onOpenDay(cell.date);
                }
              }}
              title={
                info
                  ? `${cell.date}${info.title ? ` — ${info.title}` : ""}\n${info.preview || ""}`
                  : `${cell.date} — Click to start a page`
              }
            >
              <div className="cal-cell-top">
                <span className="cal-day-num">{cell.dayNum}</span>
                {info?.mood_color ? (
                  <span
                    className="cal-mood-dot"
                    style={{ background: info.mood_color }}
                    title={info.mood || ""}
                  />
                ) : hasEntry ? (
                  <span
                    className="cal-mood-dot"
                    style={{ background: "rgba(196, 104, 72, 0.45)" }}
                  />
                ) : null}
              </div>

              <div className="cal-sticker-wrap">
                {info?.hero_image_url ? (
                  <img
                    src={assetUrl(info.hero_image_url)}
                    alt={info.hero_label || info.title || cell.date}
                    className="cal-hero-sticker"
                  />
                ) : hasEntry ? (
                  <div className="cal-unillustrated">
                    <Feather size={18} strokeWidth={1.6} />
                    <span>{info?.user_message_count || 1} notes</span>
                  </div>
                ) : null}
              </div>

              <div className="cal-label">
                {info?.title || info?.hero_label || (hasEntry ? "Ready to illustrate" : "")}
              </div>
            </div>
          );
        })}
      </div>

      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          marginTop: 18,
          fontSize: "0.78rem",
          color: "var(--ink-soft)",
          flexWrap: "wrap",
          gap: 8,
        }}
      >
        <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
          <Sparkles size={13} color="var(--terracotta)" /> Click any day to open its two-page
          flipbook spread.
        </span>
        <span>Synced read-only from Maya&apos;s journal</span>
      </div>

      {/* Batch Illustrate Month Modal */}
      {batchOpen && (
        <Modal titleId="batch-month-title" onClose={() => setBatchOpen(false)}>
            <h2 id="batch-month-title">Illustrate {monthLabel}</h2>
            <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--ink-soft)" }}>
              Paint stickers across your journal days so your monthly calendar comes alive.
              You can stop anytime—each finished day saves immediately.
            </p>

            <label className="field-label">
              Stickers Per Day
              <select
                className="field-input"
                value={batchCount}
                onChange={(e) => setBatchCount(e.target.value as StickerCountOption)}
              >
                <option value="1">1 Hero Sticker per day (recommended for calendar)</option>
                <option value="auto">Auto (1–3 based on how eventful the day was)</option>
                <option value="2">2 Stickers per day</option>
                <option value="0">Mood &amp; Title only (no stickers)</option>
              </select>
            </label>

            <label className="field-label">
              Illustration Vibe
              <select
                className="field-input"
                value={batchVibe}
                onChange={(e) => setBatchVibe(e.target.value)}
              >
                {Object.entries(vibes).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v.name} — {v.desc}
                  </option>
                ))}
              </select>
            </label>

            <label
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 8,
                fontSize: "0.84rem",
                cursor: "pointer",
              }}
            >
              <input
                type="checkbox"
                checked={onlyUnillustrated}
                onChange={(e) => setOnlyUnillustrated(e.target.checked)}
              />
              Only unillustrated days ({monthDays.filter((d) => !d.illustrated).length} of{" "}
              {monthDays.length})
            </label>

            <div className="cost-estimate-box">
              <div>
                <strong>{targetCount}</strong> {targetCount === 1 ? "day" : "days"} selected ·{" "}
                <span style={{ fontSize: "0.78rem", color: "var(--ink-soft)" }}>
                  {pricing?.image_model || "active model"}
                </span>
              </div>
              <div>
                Estimated API cost:{" "}
                <strong>{formatEstCost(batchCount, targetCount, pricing)}</strong>
              </div>
            </div>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button className="btn" onClick={() => setBatchOpen(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                disabled={targetCount === 0}
                onClick={startBatch}
              >
                <Sparkles size={14} /> Start Painting ({targetCount} days)
              </button>
            </div>
        </Modal>
      )}
    </div>
  );
};
