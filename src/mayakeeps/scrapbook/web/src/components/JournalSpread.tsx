import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  Highlighter,
  ImagePlus,
  Link2,
  Loader2,
  Pencil,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Sparkles,
  Square,
  Stamp,
  Star,
  Sticker,
  StickyNote,
  Trash2,
  Unlink,
  Wand2,
  X,
} from "lucide-react";
import type {
  DayDetail,
  DaySummary,
  FrameStyle,
  JournalParagraph,
  PaperStyle,
  PricingInfo,
  ScrapbookItem,
  StickerAsset,
  StickerCountOption,
  VibeOption,
} from "../types";
import { assetUrl, formatEstCost } from "../api";
import { INK_STAMPS, WASHI_PATTERNS } from "../decorations";
import { exportSpreadAsPng } from "../exportSpreadPng";
import { Modal } from "./Modal";
import { ScrapbookCanvas } from "./ScrapbookCanvas";

interface JournalSpreadProps {
  day: DayDetail;
  allDays: DaySummary[];
  initialSelectedItemId?: string | null;
  vibes: Record<string, VibeOption>;
  pricing?: PricingInfo;
  selectedVibe: string;
  onChangeVibe: (vibe: string) => void;
  stickerCount: StickerCountOption;
  onChangeStickerCount: (count: StickerCountOption) => void;
  flipDir: "next" | "prev" | null;
  isIllustrating: boolean;
  illustrateProgress: {
    message: string;
    current: number;
    total: number;
    cost: number;
    preview?: string;
  } | null;
  onCancelIllustrate: () => void;
  isRegenerating: boolean;
  onSelectDate: (date: string, dir?: "next" | "prev") => void;
  onIllustrateDay: () => void;
  onSaveCustomText: (text: string) => Promise<void>;
  onUpdateDayPatch: (patch: Record<string, unknown>, toastMsg?: string) => Promise<void>;
  onChangePaperStyle: (style: PaperStyle) => void;
  onUpdateItemLocal: (itemId: string, patch: Partial<ScrapbookItem>) => void;
  onCommitItem: (itemId: string, patch: Partial<ScrapbookItem>) => void;
  onDeleteItem: (itemId: string) => void;
  onSetHeroItem: (itemId: string) => void;
  onRegenerateItem: (itemId: string, prompt: string, vibe: string, label: string) => void;
  onCreateCustomSticker: (
    prompt: string,
    label: string,
    vibe: string,
    sourceParagraphId?: string | null,
    sourceQuote?: string | null
  ) => void;
  onAddStickyNote: () => void;
  onAddWashiTape: (patternId: string, name: string) => void;
  onAddInkStamp: (stampId: string, name: string) => void;
  onUploadPhotoFile: (file: File) => void;
  onPlaceMayaAttachment: (attachmentId: string) => void;
  stickerAssets: StickerAsset[];
  onRefreshStickers: () => void;
  onPlaceStickerAsset: (
    asset: StickerAsset,
    opts?: Partial<ScrapbookItem>
  ) => Promise<ScrapbookItem | null>;
}

function formatLongDate(dateStr: string): { weekday: string; display: string } {
  const [y, m, d] = dateStr.split("-").map(Number);
  const dt = new Date(y, (m || 1) - 1, d || 1);
  return {
    weekday: dt.toLocaleDateString("en-US", { weekday: "long" }),
    display: dt.toLocaleDateString("en-US", { month: "long", day: "numeric", year: "numeric" }),
  };
}

function renderHighlightedText(text: string, quote: string | null | undefined, active: boolean) {
  if (!active || !quote || quote.length < 2) return text;
  const idx = text.toLowerCase().indexOf(quote.toLowerCase());
  if (idx === -1) return text;
  const before = text.slice(0, idx);
  const match = text.slice(idx, idx + quote.length);
  const after = text.slice(idx + quote.length);
  return (
    <>
      {before}
      <mark className="quote-mark-highlight">{match}</mark>
      {after}
    </>
  );
}

export const JournalSpread: React.FC<JournalSpreadProps> = ({
  day,
  allDays,
  initialSelectedItemId,
  vibes,
  pricing,
  selectedVibe,
  onChangeVibe,
  stickerCount,
  onChangeStickerCount,
  flipDir,
  isIllustrating,
  illustrateProgress,
  onCancelIllustrate,
  isRegenerating,
  onSelectDate,
  onIllustrateDay,
  onSaveCustomText,
  onUpdateDayPatch,
  onChangePaperStyle,
  onUpdateItemLocal,
  onCommitItem,
  onDeleteItem,
  onSetHeroItem,
  onRegenerateItem,
  onCreateCustomSticker,
  onAddStickyNote,
  onAddWashiTape,
  onAddInkStamp,
  onUploadPhotoFile,
  onPlaceMayaAttachment,
  stickerAssets,
  onRefreshStickers,
  onPlaceStickerAsset,
}) => {
  const [journalTab, setJournalTab] = useState<"entries" | "chat" | "write">("entries");
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);
  const [pulsingItemId, setPulsingItemId] = useState<string | null>(null);
  const [draftText, setDraftText] = useState(day.meta.custom_text || "");
  const [savingText, setSavingText] = useState(false);
  const [decorOpen, setDecorOpen] = useState(false);
  const [stickerDrawerOpen, setStickerDrawerOpen] = useState(false);
  const [exportingPng, setExportingPng] = useState(false);
  const [mobilePane, setMobilePane] = useState<"journal" | "collage">("journal");
  const [exampleOpen, setExampleOpen] = useState(false);

  // Modals for Regenerate / Custom Sticker
  const [regenModalOpen, setRegenModalOpen] = useState(false);
  const [regenPrompt, setRegenPrompt] = useState("");
  const [regenLabel, setRegenLabel] = useState("");
  const [regenVibe, setRegenVibe] = useState(selectedVibe);

  const [customStickerOpen, setCustomStickerOpen] = useState(false);
  const [customPrompt, setCustomPrompt] = useState("");
  const [customLabel, setCustomLabel] = useState("");
  const [customSourceParaId, setCustomSourceParaId] = useState<string | null>(null);
  const [customSourceQuote, setCustomSourceQuote] = useState<string | null>(null);

  // Highlighted text selection & drawer picker / highlight-to-link state
  const [textSelection, setTextSelection] = useState<{
    paragraphId: string;
    quote: string;
  } | null>(null);
  const [drawerPickTarget, setDrawerPickTarget] = useState<{
    paragraphId: string;
    quote: string;
  } | null>(null);
  const [linkingByHighlight, setLinkingByHighlight] = useState(false);

  // Inline editing state
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState(day.meta.title || "");
  const [editingParaId, setEditingParaId] = useState<string | null>(null);
  const [editingParaText, setEditingParaText] = useState("");
  const [quickNoteOpen, setQuickNoteOpen] = useState(false);
  const [quickNoteText, setQuickNoteText] = useState("");

  const fileInputRef = useRef<HTMLInputElement>(null);
  const paraRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    setDraftText(day.meta.custom_text || "");
    setTitleDraft(day.meta.title || "");
    setEditingTitle(false);
    setEditingParaId(null);
    setQuickNoteOpen(false);
    setQuickNoteText("");
    setTextSelection(null);
    setDrawerPickTarget(null);
    setLinkingByHighlight(false);

    if (initialSelectedItemId) {
      const target = day.items.find((i) => i.id === initialSelectedItemId) || null;
      setSelectedItemId(target ? target.id : null);
      if (target) {
        setPulsingItemId(target.id);
        setTimeout(() => setPulsingItemId(null), 700);
        if (target.source_paragraph_id) {
          setJournalTab("entries");
          setMobilePane("journal");
          setTimeout(() => {
            paraRefs.current[target.source_paragraph_id!]?.scrollIntoView({
              behavior: "smooth",
              block: "center",
            });
          }, 80);
        }
      }
    } else {
      setSelectedItemId(null);
    }
  }, [day.date, day.meta.custom_text, day.meta.title, initialSelectedItemId]);

  const selectedItem = useMemo(
    () => day.items.find((i) => i.id === selectedItemId) || null,
    [day.items, selectedItemId]
  );

  // Map paragraph ID -> stickers inspired by that paragraph
  const stickersByParagraph = useMemo(() => {
    const map: Record<string, ScrapbookItem[]> = {};
    for (const item of day.items) {
      if (item.source_paragraph_id) {
        (map[item.source_paragraph_id] ||= []).push(item);
      }
    }
    return map;
  }, [day.items]);

  // All messages and paragraphs on the current journal day that a placed sticker can link to
  const linkableEntries = useMemo(() => {
    const seen = new Set<string>();
    const list: JournalParagraph[] = [];
    for (const p of [...day.custom_paragraphs, ...day.paragraphs, ...day.all_messages]) {
      if (!seen.has(p.id)) {
        seen.add(p.id);
        list.push(p);
      }
    }
    return list;
  }, [day.custom_paragraphs, day.paragraphs, day.all_messages]);

  const scrollToParagraph = (paragraphId: string) => {
    const inEntries = day.paragraphs.some((p) => p.id === paragraphId);
    const inChat = day.all_messages.some((p) => p.id === paragraphId);
    if (!inEntries && inChat) {
      setJournalTab("chat");
    } else if (journalTab === "write" || (inEntries && journalTab === "chat" && !inChat)) {
      setJournalTab("entries");
    }
    setTimeout(() => {
      const el = paraRefs.current[paragraphId];
      if (el) {
        el.scrollIntoView({ behavior: "smooth", block: "center" });
      }
    }, 40);
  };

  // Previous / Next day navigation
  const sortedDates = useMemo(() => allDays.map((d) => d.date).sort(), [allDays]);
  const curIdx = sortedDates.indexOf(day.date);
  const prevDate = curIdx > 0 ? sortedDates[curIdx - 1] : null;
  const nextDate = curIdx >= 0 && curIdx < sortedDates.length - 1 ? sortedDates[curIdx + 1] : null;

  // Keyboard arrow navigation & Delete/Backspace to remove selected graphic
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (e.key === "Escape") {
        setLinkingByHighlight(false);
        setTextSelection(null);
      }
      if (e.key === "ArrowLeft" && prevDate) onSelectDate(prevDate, "prev");
      if (e.key === "ArrowRight" && nextDate) onSelectDate(nextDate, "next");
      if ((e.key === "Delete" || e.key === "Backspace") && selectedItemId) {
        e.preventDefault();
        onDeleteItem(selectedItemId);
        setSelectedItemId(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [prevDate, nextDate, onSelectDate, selectedItemId, onDeleteItem]);

  // When a sticker is clicked, scroll its source paragraph smoothly into view!
  const handleSelectItem = (item: ScrapbookItem | null) => {
    setSelectedItemId(item?.id || null);
    setLinkingByHighlight(false);
    if (item?.source_paragraph_id) {
      scrollToParagraph(item.source_paragraph_id);
    }
  };

  const handleLinkSelectedToParagraph = (
    paragraphId: string,
    customQuote?: string | null
  ) => {
    if (!selectedItem) return;
    if (!paragraphId) {
      onUpdateItemLocal(selectedItem.id, {
        source_paragraph_id: null,
        source_quote: null,
      });
      onCommitItem(selectedItem.id, {
        source_paragraph_id: null,
        source_quote: null,
      });
      return;
    }
    const target = linkableEntries.find((p) => p.id === paragraphId);
    const quote =
      customQuote && customQuote.trim()
        ? customQuote.trim().slice(0, 140)
        : target
        ? target.text.slice(0, 90)
        : null;
    onUpdateItemLocal(selectedItem.id, {
      source_paragraph_id: paragraphId,
      source_quote: quote,
    });
    onCommitItem(selectedItem.id, {
      source_paragraph_id: paragraphId,
      source_quote: quote,
    });
    scrollToParagraph(paragraphId);
  };

  const handleParagraphTextMouseUp = (p: JournalParagraph) => {
    if (editingParaId === p.id) return;
    const sel = window.getSelection();
    const raw = sel ? sel.toString() : "";
    const trimmed = raw.replace(/\s+/g, " ").trim();
    if (trimmed.length < 2) {
      return;
    }
    const quote = trimmed.slice(0, 140);
    if (
      linkingByHighlight &&
      selectedItem &&
      (selectedItem.kind === "sticker" || selectedItem.kind === "photo")
    ) {
      handleLinkSelectedToParagraph(p.id, quote);
      setLinkingByHighlight(false);
      setTextSelection(null);
      sel?.removeAllRanges();
      return;
    }
    setTextSelection({ paragraphId: p.id, quote });
  };

  // Bidirectional: clicking a memory paragraph spotlights its sticker(s) on the right page
  const handleParagraphClick = (p: JournalParagraph) => {
    const selText = window.getSelection()?.toString().trim();
    if (selText && selText.length >= 2) return;

    if (
      linkingByHighlight &&
      selectedItem &&
      (selectedItem.kind === "sticker" || selectedItem.kind === "photo")
    ) {
      handleLinkSelectedToParagraph(p.id);
      setLinkingByHighlight(false);
      setTextSelection(null);
      return;
    }

    const linked = stickersByParagraph[p.id];
    if (!linked?.length) return;
    const target = linked[0];
    setSelectedItemId(target.id);
    setPulsingItemId(target.id);
    setTimeout(() => setPulsingItemId(null), 650);
  };

  const paperClass = `paper-${day.meta.paper_style || "dotgrid"}`;
  const { weekday, display } = formatLongDate(day.date);

  const visibleParagraphs =
    journalTab === "chat" ? day.all_messages : day.paragraphs;

  const openRegenModal = () => {
    if (!selectedItem) return;
    setRegenPrompt(selectedItem.prompt || selectedItem.label);
    setRegenLabel(selectedItem.label);
    setRegenVibe(selectedItem.vibe || selectedVibe);
    setRegenModalOpen(true);
  };

  const handleSaveNotes = async () => {
    setSavingText(true);
    try {
      await onSaveCustomText(draftText);
    } finally {
      setSavingText(false);
    }
  };

  const handleSaveTitle = async () => {
    setEditingTitle(false);
    const trimmed = titleDraft.trim();
    if (trimmed === (day.meta.title || "")) return;
    await onUpdateDayPatch({ title: trimmed || null }, "Page title updated");
  };

  const handleStartEditParagraph = (e: React.MouseEvent, p: JournalParagraph) => {
    e.stopPropagation();
    setEditingParaId(p.id);
    setEditingParaText(p.text);
  };

  const handleSaveParagraph = async (p: JournalParagraph) => {
    const trimmed = editingParaText.trim();
    setEditingParaId(null);
    if (p.source === "local") {
      // Rebuild custom_text replacing this local paragraph block
      const idxStr = p.id.split("-p-").pop();
      const idx = idxStr ? Number(idxStr) : -1;
      const blocks = day.custom_paragraphs.map((cp) => cp.text);
      if (idx >= 0 && idx < blocks.length) {
        if (trimmed) {
          blocks[idx] = trimmed;
        } else {
          blocks.splice(idx, 1);
        }
        await onSaveCustomText(blocks.join("\n\n"));
      }
    } else {
      const nextOverrides = { ...(day.meta.paragraph_overrides || {}) };
      if (!trimmed) {
        nextOverrides[p.id] = null;
      } else {
        nextOverrides[p.id] = trimmed;
      }
      await onUpdateDayPatch(
        { paragraph_overrides: nextOverrides },
        "Entry updated locally (Maya stays untouched)"
      );
    }
  };

  const handleResetParagraph = async (e: React.MouseEvent, p: JournalParagraph) => {
    e.stopPropagation();
    const nextOverrides = { ...(day.meta.paragraph_overrides || {}) };
    delete nextOverrides[p.id];
    await onUpdateDayPatch(
      { paragraph_overrides: nextOverrides },
      "Restored original Maya entry"
    );
  };

  const handleQuickAddNote = async () => {
    const trimmed = quickNoteText.trim();
    if (!trimmed) return;
    const prev = (day.meta.custom_text || "").trim();
    const next = prev ? `${prev}\n\n${trimmed}` : trimmed;
    setQuickNoteText("");
    setQuickNoteOpen(false);
    await onSaveCustomText(next);
  };

  const openStickerForParagraph = (
    e: React.MouseEvent,
    p: JournalParagraph,
    explicitQuote?: string
  ) => {
    e.stopPropagation();
    const quote =
      explicitQuote ||
      (textSelection?.paragraphId === p.id ? textSelection.quote : p.text.slice(0, 90));
    setCustomSourceParaId(p.id);
    setCustomSourceQuote(quote);
    setCustomLabel("");
    setCustomPrompt(`Cozy visual sticker inspired by: ${quote.slice(0, 140)}`);
    setTextSelection(null);
    window.getSelection()?.removeAllRanges();
    setCustomStickerOpen(true);
  };

  const openDrawerPickerForParagraph = (
    e: React.MouseEvent,
    p: JournalParagraph,
    explicitQuote?: string
  ) => {
    e.stopPropagation();
    const quote =
      explicitQuote ||
      (textSelection?.paragraphId === p.id ? textSelection.quote : p.text.slice(0, 90));
    setDrawerPickTarget({ paragraphId: p.id, quote });
    setTextSelection(null);
    window.getSelection()?.removeAllRanges();
    onRefreshStickers();
  };

  const cycleFrameStyle = () => {
    if (!selectedItem) return;
    const order: FrameStyle[] = ["diecut", "polaroid", "taped"];
    const next = order[(order.indexOf(selectedItem.frame_style) + 1) % order.length];
    onUpdateItemLocal(selectedItem.id, { frame_style: next });
    onCommitItem(selectedItem.id, { frame_style: next });
  };

  const shiftZ = (delta: number) => {
    if (!selectedItem) return;
    const maxZ = Math.max(...day.items.map((i) => i.z_index), 1);
    const nextZ = delta > 0 ? maxZ + 1 : Math.max(1, selectedItem.z_index - 1);
    onUpdateItemLocal(selectedItem.id, { z_index: nextZ });
    onCommitItem(selectedItem.id, { z_index: nextZ });
  };

  return (
    <div className="spread-stage">
      {/* Top Flipbook Controls */}
      <div className="spread-controls">
        <div className="spread-nav-group">
          <button
            className="btn btn-sm"
            disabled={!prevDate}
            onClick={() => prevDate && onSelectDate(prevDate, "prev")}
            title="Previous journal day (←)"
          >
            <ChevronLeft size={15} /> Prev Page
          </button>

          <div className="day-picker-pill">
            <select
              value={day.date}
              onChange={(e) => onSelectDate(e.target.value)}
              aria-label="Jump to date"
            >
              {allDays.map((d) => (
                <option key={d.date} value={d.date}>
                  {d.date}
                  {d.title ? ` — ${d.title}` : d.illustrated ? " ✦" : ""}
                </option>
              ))}
              {!allDays.some((d) => d.date === day.date) && (
                <option value={day.date}>{day.date}</option>
              )}
            </select>
          </div>

          <button
            className="btn btn-sm"
            disabled={!nextDate}
            onClick={() => nextDate && onSelectDate(nextDate, "next")}
            title="Next journal day (→)"
          >
            Next Page <ChevronRight size={15} />
          </button>
        </div>

        <div className="spread-tools">
          <select
            className="vibe-select"
            value={day.meta.paper_style || "dotgrid"}
            onChange={(e) => onChangePaperStyle(e.target.value as PaperStyle)}
            title="Paper texture"
          >
            <option value="dotgrid">Dot Grid Paper</option>
            <option value="ruled">Ruled Paper</option>
            <option value="graph">Graph Paper</option>
            <option value="blank">Cream Blank</option>
          </select>

          <select
            className="vibe-select"
            value={selectedVibe}
            onChange={(e) => onChangeVibe(e.target.value)}
            title="AI illustration style"
          >
            {Object.entries(vibes).map(([key, v]) => (
              <option key={key} value={key}>
                {v.name}
              </option>
            ))}
          </select>

          <select
            className="vibe-select"
            value={stickerCount}
            onChange={(e) => onChangeStickerCount(e.target.value as StickerCountOption)}
            title="How many stickers to paint for this day"
          >
            <option value="auto">Auto (1–3 stickers)</option>
            <option value="1">1 Hero sticker</option>
            <option value="2">2 stickers</option>
            <option value="3">3 stickers</option>
            <option value="4">4 stickers</option>
            <option value="0">Mood &amp; title only</option>
          </select>

          <button
            className="btn btn-primary btn-sm"
            onClick={onIllustrateDay}
            disabled={isIllustrating || day.paragraphs.length === 0}
            title={`Estimated API cost (${pricing?.image_model || "active model"}): ${formatEstCost(
              stickerCount,
              1,
              pricing
            )}`}
          >
            {isIllustrating ? (
              <Loader2 size={14} className="spin" />
            ) : (
              <Sparkles size={14} />
            )}
            {isIllustrating
              ? "Painting..."
              : `${
                  stickerCount === "0"
                    ? "Sense Mood"
                    : day.items.some((i) => i.kind === "sticker")
                    ? "Re-Illustrate"
                    : "Illustrate"
                } (${formatEstCost(stickerCount, 1, pricing)})`}
          </button>

          <button
            className="btn btn-sm"
            disabled={exportingPng}
            onClick={async () => {
              setExportingPng(true);
              try {
                await exportSpreadAsPng(day);
              } finally {
                setExportingPng(false);
              }
            }}
            title="Export this two-page spread as a high-res keepsake PNG"
          >
            {exportingPng ? <Loader2 size={14} className="spin" /> : <Download size={14} />}
            Export PNG
          </button>
        </div>
      </div>

      {/* Live Illustration Progress & Cost Banner */}
      {isIllustrating && illustrateProgress && (
        <div className="progress-banner">
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
            <div style={{ display: "flex", alignItems: "center", gap: 8, fontSize: "0.84rem", fontWeight: 600 }}>
              <Loader2 size={15} className="spin" />
              {illustrateProgress.preview && (
                <img src={assetUrl(illustrateProgress.preview)} width={36} height={36} alt="Sticker preview" />
              )}
              <span>{illustrateProgress.message}</span>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              <span style={{ fontSize: "0.78rem", color: "var(--ink-soft)" }}>
                Step {illustrateProgress.current}/{illustrateProgress.total} · Est. $
                {illustrateProgress.cost.toFixed(3)}
              </span>
              <button className="btn btn-sm" onClick={onCancelIllustrate}>
                <Square size={12} /> Stop
              </button>
            </div>
          </div>
          <div className="progress-track">
            <div
              className="progress-fill"
              style={{
                width: `${Math.max(
                  8,
                  Math.round(
                    (illustrateProgress.current / Math.max(illustrateProgress.total, 1)) * 100
                  )
                )}%`,
              }}
            />
          </div>
        </div>
      )}

      {/* Mobile Journal / Collage Switch (shown on narrow screens <= 980px) */}
      <div className="mobile-page-switch" role="tablist" aria-label="Spread page view">
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === "journal"}
          className={`mobile-switch-btn ${mobilePane === "journal" ? "active" : ""}`}
          onClick={() => setMobilePane("journal")}
        >
          Journal ({day.paragraphs.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mobilePane === "collage"}
          className={`mobile-switch-btn ${mobilePane === "collage" ? "active" : ""}`}
          onClick={() => setMobilePane("collage")}
        >
          Collage ({day.items.length})
        </button>
      </div>

      {/* Open Two-Page Hardcover Book */}
      <div className="book-frame">
        <button
          className="book-edge-nav prev"
          disabled={!prevDate}
          onClick={() => prevDate && onSelectDate(prevDate, "prev")}
          title={prevDate ? `Previous day (${prevDate})` : "First journal page"}
          aria-label="Previous journal page"
        >
          <ChevronLeft size={22} />
        </button>
        <button
          className="book-edge-nav next"
          disabled={!nextDate}
          onClick={() => nextDate && onSelectDate(nextDate, "next")}
          title={nextDate ? `Next day (${nextDate})` : "Latest journal page"}
          aria-label="Next journal page"
        >
          <ChevronRight size={22} />
        </button>
        <div className="book-ribbon" />
        <div
          key={day.date}
          className={`book-spread ${
            flipDir === "next" ? "flip-next" : flipDir === "prev" ? "flip-prev" : ""
          }`}
        >
          <div className="book-spine" />

          {/* LEFT PAGE: Journal Entry & Interactive Highlights */}
          <section
            className={`page page-left ${paperClass} ${
              mobilePane !== "journal" ? "mobile-pane-hidden" : ""
            }`}
          >
            <header className="date-header">
              <div>
                <div className="date-weekday">{weekday}</div>
                <div className="date-big">{display}</div>
                {editingTitle ? (
                  <input
                    className="title-input-inline"
                    autoFocus
                    value={titleDraft}
                    onChange={(e) => setTitleDraft(e.target.value)}
                    onBlur={handleSaveTitle}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") handleSaveTitle();
                      if (e.key === "Escape") {
                        setTitleDraft(day.meta.title || "");
                        setEditingTitle(false);
                      }
                    }}
                    placeholder="Give this day a title..."
                  />
                ) : (
                  <div
                    className="day-poetic-title title-editable"
                    onClick={() => setEditingTitle(true)}
                    title="Click to edit page title"
                  >
                    <span>
                      {day.meta.title ? `“${day.meta.title}”` : "+ Add a page title..."}
                    </span>
                    <Pencil size={12} style={{ opacity: 0.45 }} />
                  </div>
                )}
              </div>

              <div style={{ textAlign: "right" }}>
                {day.meta.mood && (
                  <div
                    className="mood-badge"
                    style={{
                      background: day.meta.mood_color
                        ? `${day.meta.mood_color}24`
                        : undefined,
                      borderColor: day.meta.mood_color
                        ? `${day.meta.mood_color}55`
                        : undefined,
                    }}
                  >
                    <span>{day.meta.mood_emoji || "✨"}</span>
                    <span>{day.meta.mood}</span>
                  </div>
                )}
                {day.meta.palette?.length > 0 && (
                  <div className="palette-swatches" title="Day's color palette">
                    {day.meta.palette.slice(0, 5).map((hex, idx) => (
                      <span
                        key={idx}
                        className="swatch"
                        style={{ background: hex }}
                      />
                    ))}
                  </div>
                )}
              </div>
            </header>

            <div className="journal-mode-bar">
              <div className="mode-tabs">
                <button
                  className={`mode-tab ${journalTab === "entries" ? "active" : ""}`}
                  onClick={() => setJournalTab("entries")}
                >
                  My Journal ({day.paragraphs.length})
                </button>
                {day.has_maya_source && (
                  <button
                    className={`mode-tab ${journalTab === "chat" ? "active" : ""}`}
                    onClick={() => setJournalTab("chat")}
                  >
                    Maya Thread ({day.all_messages.length})
                  </button>
                )}
                <button
                  className={`mode-tab ${journalTab === "write" ? "active" : ""}`}
                  onClick={() => setJournalTab("write")}
                >
                  Write / Add Note
                </button>
              </div>

              {selectedItem?.source_paragraph_id && (
                <span
                  style={{
                    fontSize: "0.72rem",
                    color: "var(--terracotta-deep)",
                    fontWeight: 600,
                  }}
                >
                  ✦ Highlighted from sticker
                </span>
              )}
            </div>

            {journalTab === "write" ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 10, flex: 1 }}>
                <textarea
                  className="journal-editor"
                  value={draftText}
                  onChange={(e) => setDraftText(e.target.value)}
                  placeholder="Write your thoughts, little moments, or paste a journal entry for this day..."
                />
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span style={{ fontSize: "0.75rem", color: "var(--ink-muted)" }}>
                    Saved locally in Keepsake (Maya&apos;s database stays untouched).
                  </span>
                  <button
                    className="btn btn-sage btn-sm"
                    onClick={handleSaveNotes}
                    disabled={savingText}
                  >
                    <Save size={14} /> {savingText ? "Saving..." : "Save Journal Note"}
                  </button>
                </div>
              </div>
            ) : (
              <div className="journal-scroll">
                {linkingByHighlight && selectedItem && (
                  <div className="link-highlight-banner" role="status">
                    <span>
                      <Highlighter size={13} style={{ verticalAlign: "-2px", marginRight: 6 }} />
                      Highlight text below to link <strong>“{selectedItem.label || "sticker"}”</strong>{" "}
                      (or click a paragraph to link the whole entry).
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => setLinkingByHighlight(false)}
                    >
                      Cancel
                    </button>
                  </div>
                )}

                {day.summaries.length > 0 && journalTab === "entries" && (
                  <div className="summary-callout">
                    {day.summaries[0]}
                  </div>
                )}

                {visibleParagraphs.length === 0 ? (
                  <div
                    style={{
                      padding: "40px 16px",
                      textAlign: "center",
                      color: "var(--ink-muted)",
                      fontFamily: "var(--font-body)",
                    }}
                  >
                    No words on this page yet. Switch to <strong>Write / Add Note</strong> to
                    jot down today&apos;s memories!
                    <div style={{ marginTop: 14 }}>
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => setExampleOpen(true)}
                      >
                        <Sparkles size={13} /> See an example spread
                      </button>
                    </div>
                  </div>
                ) : (
                  visibleParagraphs.map((p) => {
                    const linkedStickers = stickersByParagraph[p.id] || [];
                    const isHighlighted =
                      selectedItem?.source_paragraph_id === p.id;
                    const isEditingThis = editingParaId === p.id;
                    return (
                      <div
                        key={p.id}
                        ref={(el) => {
                          paraRefs.current[p.id] = el;
                        }}
                        tabIndex={linkedStickers.length > 0 && !isEditingThis ? 0 : undefined}
                        className={`paragraph-card ${
                          p.role === "assistant" ? "assistant" : ""
                        } ${linkedStickers.length > 0 ? "has-sticker" : ""} ${
                          isHighlighted ? "highlighted" : ""
                        } ${isEditingThis ? "editing" : ""}`}
                        onClick={() => !isEditingThis && handleParagraphClick(p)}
                        onKeyDown={(e) => {
                          if (e.target !== e.currentTarget) return;
                          if (
                            !isEditingThis &&
                            linkedStickers.length > 0 &&
                            (e.key === "Enter" || e.key === " ")
                          ) {
                            e.preventDefault();
                            handleParagraphClick(p);
                          }
                        }}
                      >
                        <div className="paragraph-meta">
                          <span>
                            {p.role === "assistant" ? "Maya" : p.source === "local" ? "Note" : "You"}{" "}
                            · {p.time_label}
                            {p.is_edited ? " · edited" : ""}
                          </span>
                          <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                            {linkedStickers.length > 0 && (
                              <span className="paragraph-sticker-chips">
                                {linkedStickers.map((stk) => (
                                  <span key={stk.id} className="sticker-link-chip">
                                    ✦ {stk.label}
                                  </span>
                                ))}
                              </span>
                            )}
                            {!isEditingThis && (
                              <span className="paragraph-actions">
                                <button
                                  className="para-action-btn"
                                  onClick={(e) => handleStartEditParagraph(e, p)}
                                  title="Edit this paragraph locally"
                                >
                                  <Pencil size={11} /> Edit
                                </button>
                                {p.is_edited && (
                                  <button
                                    className="para-action-btn"
                                    onClick={(e) => handleResetParagraph(e, p)}
                                    title="Restore original Maya text"
                                  >
                                    <RotateCcw size={11} />
                                  </button>
                                )}
                                <button
                                  className="para-action-btn"
                                  onClick={(e) => openStickerForParagraph(e, p)}
                                  title="Paint a custom die-cut sticker for this memory"
                                >
                                  <Sparkles size={11} /> Make sticker
                                </button>
                                <button
                                  className="para-action-btn"
                                  onClick={(e) => openDrawerPickerForParagraph(e, p)}
                                  title="Pick a reusable sticker from the drawer for this memory"
                                >
                                  <Sticker size={11} /> From drawer
                                </button>
                              </span>
                            )}
                          </div>
                        </div>

                        {textSelection?.paragraphId === p.id && !isEditingThis && (
                          <div
                            className="selection-action-bar"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <span className="selection-action-quote">
                              “{textSelection.quote.length > 48
                                ? `${textSelection.quote.slice(0, 48)}…`
                                : textSelection.quote}”
                            </span>
                            <div className="selection-action-btns">
                              {selectedItem &&
                                (selectedItem.kind === "sticker" ||
                                  selectedItem.kind === "photo") && (
                                  <button
                                    type="button"
                                    className="btn btn-primary btn-sm"
                                    onClick={() => {
                                      handleLinkSelectedToParagraph(p.id, textSelection.quote);
                                      setTextSelection(null);
                                      window.getSelection()?.removeAllRanges();
                                    }}
                                  >
                                    <Link2 size={12} /> Link “{selectedItem.label || "sticker"}”
                                  </button>
                                )}
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={(e) =>
                                  openStickerForParagraph(e, p, textSelection.quote)
                                }
                              >
                                <Sparkles size={12} /> Make sticker
                              </button>
                              <button
                                type="button"
                                className="btn btn-sm"
                                onClick={(e) =>
                                  openDrawerPickerForParagraph(e, p, textSelection.quote)
                                }
                              >
                                <Sticker size={12} /> Pick from drawer
                              </button>
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                style={{ padding: "2px 6px" }}
                                aria-label="Dismiss selection actions"
                                onClick={() => setTextSelection(null)}
                              >
                                <X size={12} />
                              </button>
                            </div>
                          </div>
                        )}

                        {isEditingThis ? (
                          <div
                            style={{ display: "flex", flexDirection: "column", gap: 6 }}
                            onClick={(e) => e.stopPropagation()}
                          >
                            <textarea
                              className="inline-para-editor"
                              autoFocus
                              value={editingParaText}
                              onChange={(e) => setEditingParaText(e.target.value)}
                              onKeyDown={(e) => {
                                if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                                  handleSaveParagraph(p);
                                }
                                if (e.key === "Escape") setEditingParaId(null);
                              }}
                            />
                            <div style={{ display: "flex", justifyContent: "flex-end", gap: 6 }}>
                              <button
                                className="btn btn-sm"
                                onClick={() => setEditingParaId(null)}
                              >
                                <X size={12} /> Cancel
                              </button>
                              <button
                                className="btn btn-sage btn-sm"
                                onClick={() => handleSaveParagraph(p)}
                              >
                                <Check size={12} /> Save Edit
                              </button>
                            </div>
                          </div>
                        ) : (
                          <div
                            style={{ whiteSpace: "pre-wrap" }}
                            onMouseUp={() => handleParagraphTextMouseUp(p)}
                          >
                            {renderHighlightedText(
                              p.text,
                              selectedItem?.source_quote,
                              isHighlighted
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}

                {journalTab === "entries" && (
                  <div className="quick-add-box">
                    {quickNoteOpen ? (
                      <>
                        <textarea
                          className="inline-para-editor"
                          autoFocus
                          placeholder="Add a new thought, update, or memory to this day..."
                          value={quickNoteText}
                          onChange={(e) => setQuickNoteText(e.target.value)}
                          onKeyDown={(e) => {
                            if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                              handleQuickAddNote();
                            }
                          }}
                        />
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                          <span style={{ fontSize: "0.72rem", color: "var(--ink-muted)" }}>
                            Ctrl+Enter to save · stored locally in Keepsake
                          </span>
                          <div style={{ display: "flex", gap: 6 }}>
                            <button
                              className="btn btn-sm"
                              onClick={() => {
                                setQuickNoteOpen(false);
                                setQuickNoteText("");
                              }}
                            >
                              Cancel
                            </button>
                            <button
                              className="btn btn-sage btn-sm"
                              disabled={!quickNoteText.trim()}
                              onClick={handleQuickAddNote}
                            >
                              <Plus size={13} /> Add Note
                            </button>
                          </div>
                        </div>
                      </>
                    ) : (
                      <button
                        className="btn btn-ghost btn-sm"
                        style={{ justifyContent: "flex-start" }}
                        onClick={() => setQuickNoteOpen(true)}
                      >
                        <Plus size={14} /> Add a note or update to this day...
                      </button>
                    )}
                  </div>
                )}
              </div>
            )}
          </section>

          {/* RIGHT PAGE: Interactive Freeform Scrapbook Canvas */}
          <section
            className={`page page-right ${paperClass} ${
              mobilePane !== "collage" ? "mobile-pane-hidden" : ""
            }`}
          >
            <div className="canvas-header">
              <div className="canvas-title">
                Scrapbook Collage · {day.items.length}{" "}
                {day.items.length === 1 ? "piece" : "pieces"}
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
                <button
                  className="btn btn-sm"
                  onClick={() => {
                    setCustomSourceParaId(null);
                    setCustomSourceQuote(null);
                    setCustomLabel("");
                    setCustomPrompt("");
                    setCustomStickerOpen(true);
                  }}
                  title="Generate a custom AI sticker"
                >
                  <Wand2 size={13} /> + Sticker
                </button>
                <button
                  className="btn btn-sm"
                  onClick={() => fileInputRef.current?.click()}
                  title="Drop in a real photo as a Polaroid"
                >
                  <ImagePlus size={13} /> + Polaroid
                </button>
                <button
                  className="btn btn-sm"
                  onClick={() => {
                    const next = !stickerDrawerOpen;
                    setStickerDrawerOpen(next);
                    if (next) {
                      setDecorOpen(false);
                      onRefreshStickers();
                    }
                  }}
                  title="Place a reusable sticker from your Sticker Drawer"
                >
                  <Sticker size={13} /> Drawer
                </button>
                <button
                  className="btn btn-sm"
                  onClick={() => {
                    const next = !decorOpen;
                    setDecorOpen(next);
                    if (next) setStickerDrawerOpen(false);
                  }}
                  title="Add free decorative washi tape & ink stamps"
                >
                  <Stamp size={13} /> Tape &amp; Stamps
                </button>
                <button
                  className="btn btn-sm"
                  onClick={onAddStickyNote}
                  title="Add a handwritten sticky note"
                >
                  <StickyNote size={13} />
                </button>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/*"
                  style={{ display: "none" }}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) onUploadPhotoFile(f);
                    e.target.value = "";
                  }}
                />
              </div>
            </div>

            {stickerDrawerOpen && (
              <div className="decor-drawer">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                  <span style={{ fontSize: "0.73rem", fontWeight: 700, color: "var(--ink-soft)" }}>
                    Reusable Sticker Drawer (click to place a fresh copy on this page)
                  </span>
                  <button
                    type="button"
                    className="btn btn-ghost btn-sm"
                    style={{ padding: "2px 6px" }}
                    onClick={() => setStickerDrawerOpen(false)}
                    aria-label="Close sticker drawer tray"
                  >
                    <X size={13} />
                  </button>
                </div>
                {stickerAssets.length === 0 ? (
                  <div style={{ fontSize: "0.76rem", color: "var(--ink-muted)", padding: "8px 0" }}>
                    No reusable stickers yet — paint one with Illustrate or + Sticker!
                  </div>
                ) : (
                  <div className="inline-drawer-grid">
                    {stickerAssets.map((asset) => {
                      const label = asset.label || (asset.kind === "photo" ? "Snapshot" : "Sticker");
                      return (
                        <button
                          type="button"
                          key={asset.id}
                          className="inline-drawer-chip"
                          title={`Place "${label}" on ${day.date}`}
                          onClick={async () => {
                            const placed = await onPlaceStickerAsset(asset);
                            if (placed) {
                              setSelectedItemId(placed.id);
                              setPulsingItemId(placed.id);
                              setTimeout(() => setPulsingItemId(null), 650);
                            }
                          }}
                        >
                          <img src={assetUrl(asset.image_url)} alt={label} />
                          <span>{label}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {decorOpen && (
              <div className="decor-drawer">
                <div style={{ fontSize: "0.73rem", fontWeight: 700, color: "var(--ink-soft)" }}>
                  Washi Tape Strips (free · click to place)
                </div>
                <div className="decor-row">
                  {WASHI_PATTERNS.map((pat) => (
                    <button
                      key={pat.id}
                      className="washi-chip"
                      title={pat.name}
                      style={{
                        background: pat.cssBackground,
                        backgroundSize:
                          pat.id.includes("honey") || pat.id.includes("indigo")
                            ? "10px 10px"
                            : undefined,
                      }}
                      onClick={() => onAddWashiTape(pat.id, pat.name)}
                    />
                  ))}
                </div>
                <div style={{ fontSize: "0.73rem", fontWeight: 700, color: "var(--ink-soft)" }}>
                  Cozy Rubber Ink Stamps
                </div>
                <div className="decor-row">
                  {INK_STAMPS.map((st) => (
                    <button
                      key={st.id}
                      className="stamp-chip"
                      title={st.name}
                      onClick={() => onAddInkStamp(st.id, st.name)}
                    >
                      <svg
                        viewBox="0 0 64 64"
                        width="22"
                        height="22"
                        fill="none"
                        stroke={st.color}
                        strokeWidth="3"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <path d={st.svgPath} />
                      </svg>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {day.maya_attachments.length > 0 && (
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: 8,
                  padding: "6px 10px",
                  marginBottom: 8,
                  borderRadius: 10,
                  background: "rgba(94, 130, 107, 0.1)",
                  fontSize: "0.75rem",
                  flexWrap: "wrap",
                }}
              >
                <span style={{ fontWeight: 600, color: "#3d5f49" }}>
                  Maya photos from this day:
                </span>
                {day.maya_attachments.map((att) => (
                  <button
                    key={att.id}
                    className="btn btn-sm"
                    style={{ padding: "3px 8px", fontSize: "0.72rem" }}
                    onClick={() => onPlaceMayaAttachment(att.id)}
                  >
                    <Plus size={12} /> {att.name.slice(0, 26)}
                  </button>
                ))}
              </div>
            )}

            <ScrapbookCanvas
              items={day.items}
              selectedItemId={selectedItemId}
              pulsingItemId={pulsingItemId}
              heroItemId={day.meta.hero_item_id}
              isIllustrating={isIllustrating}
              onSelectItem={handleSelectItem}
              onUpdateItemLocal={onUpdateItemLocal}
              onCommitItem={onCommitItem}
              onIllustrate={onIllustrateDay}
              onDropFiles={(files) => {
                Array.from(files).forEach((f) => {
                  if (f.type.startsWith("image/")) onUploadPhotoFile(f);
                });
              }}
            />
          </section>
        </div>
      </div>

      {/* Selected Item Floating Inspector */}
      {selectedItem && (
        <div className="inspector-bar">
          <div className="inspector-quote">
            <strong style={{ color: "var(--ink)" }}>{selectedItem.label}</strong>
            {selectedItem.source_quote && (
              <span style={{ fontStyle: "italic" }}>
                — “{selectedItem.source_quote}”
              </span>
            )}
          </div>

          <div className="inspector-actions">
            {selectedItem.source_paragraph_id && (
              <button
                className="btn btn-sm mobile-only-btn"
                onClick={() => {
                  setMobilePane("journal");
                  setJournalTab("entries");
                  setTimeout(() => {
                    paraRefs.current[selectedItem.source_paragraph_id!]?.scrollIntoView({
                      behavior: "smooth",
                      block: "center",
                    });
                  }, 60);
                }}
              >
                View memory →
              </button>
            )}
            {(selectedItem.kind === "sticker" || selectedItem.kind === "photo") && (
              <div className="inspector-link-control">
                <Link2 size={13} color="var(--ink-muted)" aria-hidden="true" />
                <select
                  className="vibe-select"
                  style={{ maxWidth: 230, fontSize: "0.76rem", padding: "4px 8px" }}
                  aria-label="Link placed sticker to a journal message or paragraph"
                  title="Associate this placed sticker with a message or paragraph from this day"
                  value={selectedItem.source_paragraph_id || ""}
                  disabled={linkableEntries.length === 0 && !selectedItem.source_paragraph_id}
                  onChange={(e) => handleLinkSelectedToParagraph(e.target.value)}
                >
                  <option value="">
                    {linkableEntries.length === 0 && !selectedItem.source_paragraph_id
                      ? "No journal messages today"
                      : "Unlinked (no message)"}
                  </option>
                  {selectedItem.source_paragraph_id &&
                    !linkableEntries.some((p) => p.id === selectedItem.source_paragraph_id) && (
                      <option value={selectedItem.source_paragraph_id}>
                        Linked: {selectedItem.source_quote || selectedItem.source_paragraph_id}
                      </option>
                    )}
                  {linkableEntries.map((p) => {
                    const who =
                      p.role === "assistant"
                        ? "Maya"
                        : p.source === "local"
                        ? "Note"
                        : "You";
                    const snippet = p.text.replace(/\s+/g, " ").trim();
                    const clipped = snippet.length > 44 ? `${snippet.slice(0, 44)}…` : snippet;
                    return (
                      <option key={p.id} value={p.id}>
                        {who} · {p.time_label} — {clipped}
                      </option>
                    );
                  })}
                </select>
                {linkableEntries.length > 0 && (
                  <button
                    type="button"
                    className={`btn btn-sm ${linkingByHighlight ? "btn-primary" : ""}`}
                    onClick={() => {
                      const next = !linkingByHighlight;
                      setLinkingByHighlight(next);
                      if (next) {
                        setMobilePane("journal");
                        if (journalTab === "write") setJournalTab("entries");
                      }
                    }}
                    title="Select this sticker, then highlight text on the left page to link it"
                  >
                    <Highlighter size={13} />
                    {linkingByHighlight
                      ? "Highlighting…"
                      : selectedItem.source_paragraph_id
                      ? "Relink text"
                      : "Highlight to link"}
                  </button>
                )}
                {selectedItem.source_paragraph_id && (
                  <button
                    type="button"
                    className="btn btn-icon btn-sm"
                    onClick={() => handleLinkSelectedToParagraph("")}
                    title="Remove message link"
                    aria-label="Remove message link"
                  >
                    <Unlink size={13} />
                  </button>
                )}
              </div>
            )}

            {selectedItem.kind === "sticker" && (
              <button
                className="btn btn-sm"
                onClick={openRegenModal}
                disabled={isRegenerating}
              >
                {isRegenerating ? (
                  <Loader2 size={13} className="spin" />
                ) : (
                  <RefreshCw size={13} />
                )}
                Regenerate Vibe
              </button>
            )}

            {selectedItem.kind !== "note" && (
              <button className="btn btn-sm" onClick={cycleFrameStyle}>
                Frame: {selectedItem.frame_style}
              </button>
            )}

            {(selectedItem.frame_style === "polaroid" ||
              selectedItem.kind === "note") && (
              <input
                className="field-input"
                style={{ width: 170, padding: "5px 9px", fontSize: "0.78rem" }}
                placeholder="Handwritten caption..."
                value={selectedItem.caption}
                onChange={(e) =>
                  onUpdateItemLocal(selectedItem.id, { caption: e.target.value })
                }
                onBlur={(e) =>
                  onCommitItem(selectedItem.id, { caption: e.target.value })
                }
              />
            )}

            {selectedItem.kind !== "note" && (
              <button
                className={`btn btn-sm ${
                  day.meta.hero_item_id === selectedItem.id ? "btn-primary" : ""
                }`}
                onClick={() => onSetHeroItem(selectedItem.id)}
                title="Show this sticker on the monthly calendar"
              >
                <Star size={13} /> Calendar Hero
              </button>
            )}

            <button
              className="btn btn-icon btn-sm"
              onClick={() => shiftZ(1)}
              title="Bring forward"
            >
              <ArrowUp size={13} />
            </button>
            <button
              className="btn btn-icon btn-sm"
              onClick={() => shiftZ(-1)}
              title="Send back"
            >
              <ArrowDown size={13} />
            </button>
            <button
              className="btn btn-icon btn-sm"
              style={{ color: "#b53e2e" }}
              onClick={() => {
                onDeleteItem(selectedItem.id);
                setSelectedItemId(null);
              }}
              title="Remove from page"
            >
              <Trash2 size={13} />
            </button>
          </div>
        </div>
      )}

      {/* Regenerate Sticker Modal */}
      {regenModalOpen && selectedItem && (
        <Modal titleId="regen-modal-title" onClose={() => setRegenModalOpen(false)}>
            <h2 id="regen-modal-title">Regenerate Sticker</h2>
            <label className="field-label">
              Sticker Label
              <input
                className="field-input"
                value={regenLabel}
                onChange={(e) => setRegenLabel(e.target.value)}
              />
            </label>
            <label className="field-label">
              Illustration Vibe
              <select
                className="field-input"
                value={regenVibe}
                onChange={(e) => setRegenVibe(e.target.value)}
              >
                {Object.entries(vibes).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v.name} — {v.desc}
                  </option>
                ))}
              </select>
            </label>
            <label className="field-label">
              Art Prompt
              <textarea
                className="field-textarea"
                style={{ minHeight: 95 }}
                value={regenPrompt}
                onChange={(e) => setRegenPrompt(e.target.value)}
              />
            </label>
            <div className="cost-estimate-box">
              <span>Illustrator: <strong>{pricing?.image_model || "gemini-nano-banana-2.1"}</strong></span>
              <span>
                Est. cost:{" "}
                <strong>
                  {pricing && pricing.image_1k_usd === 0
                    ? "Included in plan"
                    : `~$${(pricing?.image_1k_usd ?? 0.0336).toFixed(4)}`}
                </strong>
              </span>
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button className="btn" onClick={() => setRegenModalOpen(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                onClick={() => {
                  setRegenModalOpen(false);
                  onRegenerateItem(selectedItem.id, regenPrompt, regenVibe, regenLabel);
                }}
              >
                <RefreshCw size={14} /> Paint New Sticker (
                {pricing && pricing.image_1k_usd === 0
                  ? "plan"
                  : `~$${(pricing?.image_1k_usd ?? 0.0336).toFixed(4)}`}
                )
              </button>
            </div>
        </Modal>
      )}

      {/* Custom Single Sticker Modal */}
      {customStickerOpen && (
        <Modal titleId="custom-sticker-title" onClose={() => setCustomStickerOpen(false)}>
            <h2 id="custom-sticker-title">Paint a Custom Die-Cut Sticker</h2>
            <label className="field-label">
              Short Label
              <input
                className="field-input"
                placeholder="e.g. Morning Espresso"
                value={customLabel}
                onChange={(e) => setCustomLabel(e.target.value)}
              />
            </label>
            <label className="field-label">
              What should the illustrator draw?
              <textarea
                className="field-textarea"
                style={{ minHeight: 95 }}
                placeholder="e.g. A cozy ceramic speckled mug with gentle steam curling up next to a golden autumn maple leaf"
                value={customPrompt}
                onChange={(e) => setCustomPrompt(e.target.value)}
              />
            </label>
            <div className="cost-estimate-box">
              <span>Illustrator: <strong>{pricing?.image_model || "gemini-nano-banana-2.1"}</strong></span>
              <span>
                Est. cost:{" "}
                <strong>
                  {pricing && pricing.image_1k_usd === 0
                    ? "Included in plan"
                    : `~$${(pricing?.image_1k_usd ?? 0.0336).toFixed(4)}`}
                </strong>
              </span>
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button className="btn" onClick={() => setCustomStickerOpen(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                disabled={!customPrompt.trim()}
                onClick={() => {
                  const p = customPrompt.trim();
                  const l = customLabel.trim() || "Custom Sticker";
                  const pid = customSourceParaId;
                  const quote = customSourceQuote;
                  setCustomStickerOpen(false);
                  setCustomPrompt("");
                  setCustomLabel("");
                  setCustomSourceParaId(null);
                  setCustomSourceQuote(null);
                  onCreateCustomSticker(p, l, selectedVibe, pid, quote);
                }}
              >
                <Sparkles size={14} /> Generate Sticker (
                {pricing && pricing.image_1k_usd === 0
                  ? "plan"
                  : `~$${(pricing?.image_1k_usd ?? 0.0336).toFixed(4)}`}
                )
              </button>
            </div>
        </Modal>
      )}

      {/* Pick a Reusable Sticker from Drawer for Highlighted Text / Paragraph */}
      {drawerPickTarget && (
        <Modal
          titleId="drawer-pick-modal-title"
          onClose={() => setDrawerPickTarget(null)}
        >
          <h2 id="drawer-pick-modal-title">Pick a Sticker from Your Drawer</h2>
          <p
            style={{
              margin: 0,
              fontSize: "0.82rem",
              color: "var(--ink-soft)",
              fontStyle: "italic",
            }}
          >
            Linking to: “{drawerPickTarget.quote}”
          </p>
          {stickerAssets.length === 0 ? (
            <div
              style={{
                padding: "28px 12px",
                textAlign: "center",
                fontSize: "0.84rem",
                color: "var(--ink-muted)",
              }}
            >
              Your sticker drawer is empty — use <strong>Make sticker</strong> to paint your first one!
            </div>
          ) : (
            <div className="inline-drawer-grid" style={{ maxHeight: 320 }}>
              {stickerAssets.map((asset) => {
                const label =
                  asset.label || (asset.kind === "photo" ? "Snapshot" : "Sticker");
                return (
                  <button
                    type="button"
                    key={asset.id}
                    className="inline-drawer-chip"
                    title={`Place "${label}" linked to this text`}
                    onClick={async () => {
                      const target = drawerPickTarget;
                      setDrawerPickTarget(null);
                      const placed = await onPlaceStickerAsset(asset, {
                        source_paragraph_id: target.paragraphId,
                        source_quote: target.quote,
                      });
                      if (placed) {
                        setSelectedItemId(placed.id);
                        setPulsingItemId(placed.id);
                        setTimeout(() => setPulsingItemId(null), 650);
                      }
                    }}
                  >
                    <img src={assetUrl(asset.image_url)} alt={label} />
                    <span>{label}</span>
                  </button>
                );
              })}
            </div>
          )}
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <button className="btn" onClick={() => setDrawerPickTarget(null)}>
              Cancel
            </button>
          </div>
        </Modal>
      )}

      {/* First-Run Example Spread Preview Modal */}
      {exampleOpen && (
        <Modal titleId="example-spread-title" onClose={() => setExampleOpen(false)}>
          <h2 id="example-spread-title">How a Keepsake Spread Works</h2>
          <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--ink-soft)", lineHeight: 1.55 }}>
            Write a few lines in Maya (or right here on the left page), then click{" "}
            <strong>Illustrate</strong> or <strong>Make sticker</strong> on any paragraph.
          </p>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "1fr 1fr",
              gap: 12,
              padding: 14,
              borderRadius: 12,
              background: "var(--paper-warm)",
              border: "1px solid var(--border-warm)",
            }}
          >
            <div style={{ fontFamily: "var(--font-body)", fontSize: "0.86rem", lineHeight: 1.55 }}>
              <div style={{ fontSize: "0.7rem", color: "var(--terracotta)", fontWeight: 700, marginBottom: 4 }}>
                LEFT PAGE · YOUR MEMORY
              </div>
              “Walked past the creek after the rain and floated a{" "}
              <mark className="quote-mark-highlight">tiny yellow paper boat</mark> under the footbridge.”
            </div>
            <div
              style={{
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                justifyContent: "center",
                gap: 6,
                textAlign: "center",
              }}
            >
              <div style={{ fontSize: "2.4rem", filter: "drop-shadow(0 4px 6px rgba(0,0,0,0.2))" }}>
                ⛵
              </div>
              <div style={{ fontFamily: "var(--font-hand)", fontSize: "1.05rem" }}>
                Yellow Paper Boat
              </div>
              <div style={{ fontSize: "0.7rem", color: "var(--ink-muted)" }}>
                Click any sticker to highlight its exact memory!
              </div>
            </div>
          </div>
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <button className="btn btn-primary" onClick={() => setExampleOpen(false)}>
              Got it — let&apos;s write
            </button>
          </div>
        </Modal>
      )}
    </div>
  );
};
