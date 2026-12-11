import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  BookOpen,
  CalendarDays,
  Loader2,
  PenLine,
  SlidersHorizontal,
  Sparkles,
  Sticker,
} from "lucide-react";
import { api, IS_EMBEDDED_IN_MAYA } from "./api";
import type {
  AISettings,
  DayDetail,
  DaySummary,
  HealthInfo,
  PaperStyle,
  ScrapbookItem,
  StickerAsset,
  StickerCountOption,
  UsageSummary,
} from "./types";
import { JournalSpread } from "./components/JournalSpread";
import { Modal } from "./components/Modal";
import { StickerCalendar } from "./components/StickerCalendar";
import { StickerGallery } from "./components/StickerGallery";
import { ImportModal } from "./components/ImportModal";

type ViewMode = "spread" | "calendar" | "gallery";
type ThemeName = "paper" | "botanical" | "warm" | "antigravity" | "midnight";

const VALID_THEMES: ThemeName[] = ["paper", "botanical", "warm", "antigravity", "midnight"];

function getInitialTheme(): ThemeName {
  try {
    const saved =
      localStorage.getItem("keepsake_theme") || localStorage.getItem("maya_theme") || "paper";
    if (VALID_THEMES.includes(saved as ThemeName)) return saved as ThemeName;
  } catch {
    // ignore
  }
  return "paper";
}

function todayLocalISO(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(
    now.getDate()
  ).padStart(2, "0")}`;
}

function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Could not read file"));
    reader.readAsDataURL(file);
  });
}

export default function App() {
  const [view, setView] = useState<ViewMode>("spread");
  const [theme, setTheme] = useState<ThemeName>(getInitialTheme);
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [days, setDays] = useState<DaySummary[]>([]);
  const [activeDate, setActiveDate] = useState<string>("");
  const [calendarMonth, setCalendarMonth] = useState<string>(todayLocalISO().slice(0, 7));
  const [focusedItemId, setFocusedItemId] = useState<string | null>(null);
  const [dayDetail, setDayDetail] = useState<DayDetail | null>(null);
  const [allStickers, setAllStickers] = useState<StickerAsset[]>([]);
  const pendingGalleryScrollRef = useRef<number | null>(null);
  const [selectedVibe, setSelectedVibe] = useState<string>("gouache");
  const [stickerCount, setStickerCount] = useState<StickerCountOption>("auto");
  const [flipDir, setFlipDir] = useState<"next" | "prev" | null>(null);
  const [isIllustrating, setIsIllustrating] = useState(false);
  const [illustrateProgress, setIllustrateProgress] = useState<{
    message: string;
    current: number;
    total: number;
    cost: number;
  } | null>(null);
  const [isRegenerating, setIsRegenerating] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const [modelsOpen, setModelsOpen] = useState(false);
  const [aiSettings, setAiSettings] = useState<AISettings>({
    text_provider: "gemini",
    text_model: "gemini-4-hydrogen",
    image_provider: "gemini",
    image_model: "gemini-nano-banana-2.1",
  });
  const [draftAiSettings, setDraftAiSettings] = useState<AISettings>({
    text_provider: "gemini",
    text_model: "gemini-4-hydrogen",
    image_provider: "gemini",
    image_model: "gemini-nano-banana-2.1",
  });
  const [toast, setToast] = useState<string | null>(null);
  const esRef = useRef<EventSource | null>(null);

  const showToast = useCallback((msg: string) => {
    setToast(msg);
    setTimeout(() => {
      setToast((cur) => (cur === msg ? null : cur));
    }, 3600);
  }, []);

  const refreshDays = useCallback(async () => {
    const res = await api.listDays();
    setDays(res.days);
  }, []);

  const refreshUsage = useCallback(() => {
    api
      .usage()
      .then((r) => setUsage(r.usage))
      .catch(() => {});
  }, []);

  const refreshStickers = useCallback(() => {
    api
      .listAllStickers()
      .then((r) => setAllStickers(r.items))
      .catch(() => {});
  }, []);

  const pushHistory = useCallback(
    (
      nextView: ViewMode,
      nextDate?: string,
      nextItem?: string | null,
      nextMonth?: string
    ) => {
      // Snapshot scroll position onto the outgoing history entry (especially for Sticker Drawer)
      const curState = (window.history.state || {}) as Record<string, unknown>;
      window.history.replaceState(
        { ...curState, scrollY: window.scrollY },
        "",
        window.location.href
      );

      const url = new URL(window.location.href);
      url.searchParams.set("view", nextView);
      if (nextDate) url.searchParams.set("date", nextDate);
      if (nextItem) url.searchParams.set("item", nextItem);
      else url.searchParams.delete("item");
      const m = nextMonth || calendarMonth;
      if (nextView === "calendar" && m) url.searchParams.set("month", m);
      else url.searchParams.delete("month");

      window.history.pushState(
        {
          view: nextView,
          date: nextDate || "",
          item: nextItem || null,
          month: m,
          scrollY: 0,
        },
        "",
        url.toString()
      );
    },
    [calendarMonth]
  );

  const loadDay = useCallback(
    async (
      dateStr: string,
      dir?: "next" | "prev",
      opts?: { itemId?: string | null; skipHistory?: boolean; targetView?: ViewMode }
    ) => {
      setFlipDir(dir || null);
      setActiveDate(dateStr);
      setFocusedItemId(opts?.itemId ?? null);
      const detail = await api.getDay(dateStr);
      setDayDetail(detail);
      if (!opts?.skipHistory) {
        pushHistory(opts?.targetView || "spread", dateStr, opts?.itemId ?? null);
      }
    },
    [pushHistory]
  );

  const switchView = useCallback(
    (nextView: ViewMode) => {
      setView(nextView);
      if (nextView !== "spread") setFocusedItemId(null);
      pushHistory(nextView, activeDate, null, calendarMonth);
    },
    [activeDate, calendarMonth, pushHistory]
  );

  const handleChangeCalendarMonth = useCallback(
    (nextMonth: string) => {
      setCalendarMonth(nextMonth);
      const url = new URL(window.location.href);
      url.searchParams.set("view", "calendar");
      url.searchParams.set("month", nextMonth);
      window.history.replaceState(
        {
          ...(window.history.state || {}),
          view: "calendar",
          date: activeDate,
          month: nextMonth,
        },
        "",
        url.toString()
      );
    },
    [activeDate]
  );

  useEffect(() => {
    (async () => {
      try {
        const params = new URLSearchParams(window.location.search);
        const paramView = params.get("view");
        const paramDate = params.get("date");
        const paramItem = params.get("item");
        const paramMonth = params.get("month");
        const initView: ViewMode =
          paramView === "calendar" || paramView === "gallery" || paramView === "spread"
            ? paramView
            : "spread";
        setView(initView);

        const [h, dRes] = await Promise.all([api.health(), api.listDays()]);
        setHealth(h);
        if (h.settings) {
          setAiSettings(h.settings);
          setDraftAiSettings(h.settings);
        }
        if (h.usage) setUsage(h.usage);
        setDays(dRes.days);

        const initial =
          (paramDate && /^\d{4}-\d{2}-\d{2}$/.test(paramDate) ? paramDate : null) ||
          dRes.days.find((d) => d.illustrated)?.date ||
          dRes.days[0]?.date ||
          todayLocalISO();
        const initMonth =
          paramMonth && /^\d{4}-\d{2}$/.test(paramMonth)
            ? paramMonth
            : initial.slice(0, 7);
        setCalendarMonth(initMonth);

        await loadDay(initial, undefined, {
          itemId: paramItem,
          skipHistory: true,
        });
        window.history.replaceState(
          {
            view: initView,
            date: initial,
            item: paramItem || null,
            month: initMonth,
            scrollY: 0,
          },
          ""
        );
      } catch (err) {
        showToast(err instanceof Error ? err.message : "Failed to connect to Keepsake server");
      }
    })();
  }, [loadDay, showToast]);

  // Browser Back / Forward retraces Keepsake views, calendar month, scroll position & dates
  useEffect(() => {
    const onPopState = (e: PopStateEvent) => {
      const st = e.state as {
        view?: ViewMode;
        date?: string;
        item?: string | null;
        month?: string;
        scrollY?: number;
      } | null;
      const params = new URLSearchParams(window.location.search);
      const nextView = (st?.view || params.get("view") || "spread") as ViewMode;
      const nextDate = st?.date || params.get("date") || "";
      const nextItem = st?.item ?? params.get("item");
      const nextMonth = st?.month || params.get("month");
      if (nextMonth && /^\d{4}-\d{2}$/.test(nextMonth)) {
        setCalendarMonth(nextMonth);
      }
      if (nextView === "gallery" && typeof st?.scrollY === "number") {
        pendingGalleryScrollRef.current = st.scrollY;
      }
      setView(nextView);
      if (nextDate && /^\d{4}-\d{2}-\d{2}$/.test(nextDate)) {
        loadDay(nextDate, undefined, { itemId: nextItem, skipHistory: true });
      }
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, [loadDay]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("keepsake_theme", theme);
    } catch {
      // ignore
    }
  }, [theme]);

  useEffect(() => {
    if (view === "gallery") {
      api
        .listAllStickers()
        .then((r) => {
          setAllStickers(r.items);
          const targetY = pendingGalleryScrollRef.current;
          if (targetY !== null) {
            pendingGalleryScrollRef.current = null;
            requestAnimationFrame(() => {
              requestAnimationFrame(() => window.scrollTo(0, targetY));
            });
          }
        })
        .catch(() => {});
    }
  }, [view]);

  const handleOpenDayFromNav = async (dateStr: string, itemId?: string) => {
    setView("spread");
    await loadDay(dateStr, undefined, { itemId: itemId ?? null, targetView: "spread" });
  };

  const handleCancelIllustrate = () => {
    esRef.current?.close();
    esRef.current = null;
    setIsIllustrating(false);
    setIllustrateProgress(null);
    if (activeDate) loadDay(activeDate);
    refreshDays();
    refreshUsage();
    showToast("Illustration stopped — finished stickers were kept.");
  };

  const handleIllustrateDay = () => {
    if (!activeDate) return;
    esRef.current?.close();
    setIsIllustrating(true);
    setIllustrateProgress({
      message: "Reading today's memories...",
      current: 0,
      total: 2,
      cost: 0,
    });

    const url = api.illustrateDayStreamUrl(activeDate, {
      vibe: selectedVibe,
      sticker_count: stickerCount,
      replace_existing: true,
    });
    const es = new EventSource(url);
    esRef.current = es;

    es.addEventListener("progress", (ev) => {
      const d = JSON.parse((ev as MessageEvent).data);
      setIllustrateProgress({
        message: d.message || "Working...",
        current: d.current ?? 0,
        total: d.total ?? 2,
        cost: d.cost_so_far_usd ?? 0,
      });
      if (d.stage === "analyzed" && stickerCount !== "0") {
        // Clear previous AI stickers in UI as fresh ones arrive
        setDayDetail((cur) =>
          cur ? { ...cur, items: cur.items.filter((i) => i.kind !== "sticker") } : cur
        );
      }
    });

    es.addEventListener("sticker_ready", (ev) => {
      const d = JSON.parse((ev as MessageEvent).data);
      if (d.item) {
        setDayDetail((cur) =>
          cur ? { ...cur, items: [...cur.items, d.item] } : cur
        );
      }
      setIllustrateProgress((prev) => ({
        message: prev?.message || "Painting next sticker...",
        current: d.current ?? (prev?.current || 1),
        total: d.total ?? (prev?.total || 2),
        cost: d.cost_so_far_usd ?? (prev?.cost || 0),
      }));
    });

    es.addEventListener("done", (ev) => {
      const d = JSON.parse((ev as MessageEvent).data);
      es.close();
      esRef.current = null;
      setIsIllustrating(false);
      setIllustrateProgress(null);
      if (d.day) setDayDetail(d.day);
      if (d.usage) setUsage(d.usage);
      refreshDays();
      refreshStickers();
      showToast(
        `Done! Estimated API cost: $${Number(d.cost_usd || 0).toFixed(3)}`
      );
    });

    es.addEventListener("error", (ev) => {
      let msg = "Could not illustrate day";
      try {
        const d = JSON.parse((ev as MessageEvent).data);
        if (d?.message) msg = d.message;
      } catch {
        // connection closed
      }
      es.close();
      esRef.current = null;
      setIsIllustrating(false);
      setIllustrateProgress(null);
      showToast(msg);
    });
  };

  const handleSaveCustomText = async (text: string) => {
    if (!activeDate) return;
    const updated = await api.updateDay(activeDate, { custom_text: text });
    setDayDetail(updated);
    await refreshDays();
    showToast("Journal note saved locally");
  };

  const handleUpdateDayPatch = async (
    patch: Record<string, unknown>,
    toastMsg = "Journal entry updated"
  ) => {
    if (!activeDate) return;
    const updated = await api.updateDay(activeDate, patch);
    setDayDetail(updated);
    await refreshDays();
    if (toastMsg) showToast(toastMsg);
  };

  const handleChangePaperStyle = async (paper_style: PaperStyle) => {
    if (!activeDate || !dayDetail) return;
    setDayDetail({ ...dayDetail, meta: { ...dayDetail.meta, paper_style } });
    await api.updateDay(activeDate, { paper_style });
  };

  const handleUpdateItemLocal = (itemId: string, patch: Partial<ScrapbookItem>) => {
    setDayDetail((cur) => {
      if (!cur) return cur;
      return {
        ...cur,
        items: cur.items.map((it) => (it.id === itemId ? { ...it, ...patch } : it)),
      };
    });
  };

  const handleCommitItem = async (itemId: string, patch: Partial<ScrapbookItem>) => {
    try {
      await api.updateItem(itemId, patch);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Could not save item layout");
    }
  };

  const handleDeleteItem = async (itemId: string) => {
    setDayDetail((cur) =>
      cur ? { ...cur, items: cur.items.filter((i) => i.id !== itemId) } : cur
    );
    await api.deleteItem(itemId);
    await refreshDays();
    showToast("Removed from page");
  };

  const handleSetHeroItem = async (itemId: string) => {
    if (!activeDate) return;
    const updated = await api.updateDay(activeDate, { hero_item_id: itemId });
    setDayDetail(updated);
    await refreshDays();
    showToast("Updated monthly calendar hero sticker");
  };

  const handleRegenerateItem = async (
    itemId: string,
    prompt: string,
    vibe: string,
    label: string
  ) => {
    setIsRegenerating(true);
    showToast("Repainting sticker (~$0.04)...");
    try {
      const updated = await api.regenerateSticker(itemId, { prompt, vibe, label });
      setDayDetail((cur) =>
        cur
          ? {
              ...cur,
              items: cur.items.map((it) => (it.id === itemId ? updated : it)),
            }
          : cur
      );
      await refreshDays();
      refreshUsage();
      refreshStickers();
      showToast("New sticker painted!");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Regeneration failed");
    } finally {
      setIsRegenerating(false);
    }
  };

  const handleCreateCustomSticker = async (
    prompt: string,
    label: string,
    vibe: string,
    sourceParagraphId?: string | null,
    sourceQuote?: string | null
  ) => {
    if (!activeDate) return;
    setIsIllustrating(true);
    showToast(`Painting "${label}" (~$0.04)...`);
    try {
      const item = await api.generateSingleSticker(activeDate, {
        prompt,
        label,
        vibe,
        source_paragraph_id: sourceParagraphId ?? null,
        source_quote: sourceQuote ?? null,
      });
      setDayDetail((cur) => (cur ? { ...cur, items: [...cur.items, item] } : cur));
      await refreshDays();
      refreshUsage();
      refreshStickers();
      showToast(`Added "${label}" sticker!`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Could not generate sticker");
    } finally {
      setIsIllustrating(false);
    }
  };

  const handlePlaceStickerAsset = async (
    asset: StickerAsset,
    opts?: Partial<ScrapbookItem>
  ): Promise<ScrapbookItem | null> => {
    const targetDate = activeDate || todayLocalISO();
    try {
      const placed = await api.placeStickerAsset(targetDate, asset.id, opts);
      setDayDetail((cur) =>
        cur && cur.date === targetDate ? { ...cur, items: [...cur.items, placed] } : cur
      );
      await refreshDays();
      showToast(
        opts?.source_paragraph_id
          ? `Placed & linked "${placed.label || "sticker"}"`
          : `Placed "${placed.label || "sticker"}" on ${targetDate}`
      );
      return placed;
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Could not place sticker");
      return null;
    }
  };

  const handlePlaceStickerFromGallery = async (asset: StickerAsset) => {
    const targetDate = activeDate || todayLocalISO();
    const placed = await handlePlaceStickerAsset(asset);
    if (!placed) return;
    setView("spread");
    await loadDay(targetDate, undefined, { itemId: placed.id, targetView: "spread" });
  };

  const handleAddStickyNote = async () => {
    if (!activeDate) return;
    const item = await api.addItem(activeDate, {
      kind: "note",
      label: "Sticky Note",
      caption: "Little memory to keep...",
      x: 150,
      y: 220,
      width: 175,
      height: 155,
      rotation: -2.5,
      frame_style: "clean",
      tape_color: "#fff2b2",
    });
    setDayDetail((cur) => (cur ? { ...cur, items: [...cur.items, item] } : cur));
  };

  const handleAddWashiTape = async (patternId: string, name: string) => {
    if (!activeDate) return;
    const item = await api.addItem(activeDate, {
      kind: "tape",
      label: name,
      x: 160,
      y: 90,
      width: 165,
      height: 30,
      rotation: -4,
      frame_style: "washi",
      tape_color: patternId,
    });
    setDayDetail((cur) => (cur ? { ...cur, items: [...cur.items, item] } : cur));
  };

  const handleAddInkStamp = async (stampId: string, name: string) => {
    if (!activeDate) return;
    const item = await api.addItem(activeDate, {
      kind: "tape",
      label: name,
      x: 210,
      y: 260,
      width: 90,
      height: 90,
      rotation: -6,
      frame_style: "stamp",
      tape_color: stampId,
    });
    setDayDetail((cur) => (cur ? { ...cur, items: [...cur.items, item] } : cur));
  };

  const handleUploadPhotoFile = async (file: File) => {
    if (!activeDate) return;
    showToast("Developing Polaroid snapshot...");
    try {
      const dataUrl = await fileToDataUrl(file);
      const item = await api.uploadPhoto(activeDate, {
        data_url: dataUrl,
        filename: file.name,
        caption: file.name.replace(/\.[^.]+$/, "").slice(0, 32),
        frame_style: "polaroid",
      });
      setDayDetail((cur) => (cur ? { ...cur, items: [...cur.items, item] } : cur));
      await refreshDays();
      showToast("Polaroid taped to your scrapbook!");
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Photo upload failed");
    }
  };

  const handlePlaceMayaAttachment = async (attachmentId: string) => {
    if (!activeDate) return;
    const item = await api.placeMayaAttachment(activeDate, attachmentId);
    setDayDetail((cur) => (cur ? { ...cur, items: [...cur.items, item] } : cur));
    await refreshDays();
    showToast("Placed Maya photo as a Polaroid!");
  };

  const handleImportSubmit = async (payload: {
    date: string;
    title: string;
    text: string;
    auto_illustrate: boolean;
    vibe: string;
  }) => {
    const detail = await api.importEntry(payload);
    setActiveDate(detail.date);
    setDayDetail(detail);
    await refreshDays();
    refreshUsage();
    setView("spread");
    showToast(
      payload.auto_illustrate
        ? "Entry imported & illustrated!"
        : "Entry saved to your scrapbook!"
    );
  };

  const handleSaveAISettings = async (next: AISettings) => {
    try {
      const res = await api.updateSettings(next);
      setAiSettings(res.settings);
      setHealth((cur) => (cur ? { ...cur, settings: res.settings, pricing: res.pricing } : cur));
      setModelsOpen(false);
      showToast(`Switched illustrator to ${res.settings.image_model}`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Could not save model settings");
    }
  };

  const totalCost = usage?.total?.estimated_cost_usd ?? 0;
  const totalImages = usage?.total?.images_generated ?? 0;
  const activeImageLabel =
    health?.providers?.image_models.find((m) => m.id === aiSettings.image_model)?.name ||
    aiSettings.image_model;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
          {IS_EMBEDDED_IN_MAYA && (
            <a
              href="/"
              className="btn btn-sm"
              style={{ textDecoration: "none" }}
              title="Return to Maya chat"
            >
              <ArrowLeft size={14} /> Back to Maya
            </a>
          )}
          <div className="brand" onClick={() => switchView("spread")}>
            <div className="brand-mark">
              <Sparkles size={18} />
            </div>
            <div>
              <div className="brand-title">Keepsake</div>
              <div className="brand-sub">Living AI Scrapbook Journal</div>
            </div>
          </div>
        </div>

        <nav className="nav-pills" aria-label="Views">
          <button
            className={`nav-pill ${view === "spread" ? "active" : ""}`}
            onClick={() => switchView("spread")}
          >
            <BookOpen size={15} /> Flipbook Spread
          </button>
          <button
            className={`nav-pill ${view === "calendar" ? "active" : ""}`}
            onClick={() => switchView("calendar")}
          >
            <CalendarDays size={15} /> Sticker Calendar
          </button>
          <button
            className={`nav-pill ${view === "gallery" ? "active" : ""}`}
            onClick={() => switchView("gallery")}
          >
            <Sticker size={15} /> Sticker Drawer
          </button>
        </nav>

        <div className="topbar-actions">
          <select
            className="vibe-select"
            value={theme}
            onChange={(e) => setTheme(e.target.value as ThemeName)}
            aria-label="Color theme"
            title="Color theme"
          >
            <option value="paper">Paper (Light)</option>
            <option value="botanical">Botanical (Light)</option>
            <option value="warm">Warm (Dark)</option>
            <option value="antigravity">Antigravity (Dark)</option>
            <option value="midnight">Midnight (Dark)</option>
          </select>
          <button
            className="btn btn-sm"
            onClick={() => {
              setDraftAiSettings(aiSettings);
              setModelsOpen(true);
            }}
            title="Switch AI provider & models (Gemini / OpenAI)"
          >
            <SlidersHorizontal size={13} /> {activeImageLabel}
          </button>
          <div
            className="source-pill"
            style={{ background: "rgba(226, 167, 67, 0.16)", color: "#7a5315" }}
            title={`Estimated API spend across ${totalImages} stickers generated in Keepsake`}
          >
            Est. ${totalCost.toFixed(2)}
          </div>
          <button className="btn btn-sm" onClick={() => setImportOpen(true)}>
            <PenLine size={14} /> Write / Import
          </button>
        </div>
      </header>

      <main className="desk-main">
        {view === "spread" && dayDetail ? (
          <JournalSpread
            day={dayDetail}
            allDays={days}
            initialSelectedItemId={focusedItemId}
            vibes={health?.vibes || {}}
            pricing={health?.pricing}
            selectedVibe={selectedVibe}
            onChangeVibe={setSelectedVibe}
            stickerCount={stickerCount}
            onChangeStickerCount={setStickerCount}
            flipDir={flipDir}
            isIllustrating={isIllustrating}
            illustrateProgress={illustrateProgress}
            onCancelIllustrate={handleCancelIllustrate}
            isRegenerating={isRegenerating}
            onSelectDate={loadDay}
            onIllustrateDay={handleIllustrateDay}
            onSaveCustomText={handleSaveCustomText}
            onUpdateDayPatch={handleUpdateDayPatch}
            onChangePaperStyle={handleChangePaperStyle}
            onUpdateItemLocal={handleUpdateItemLocal}
            onCommitItem={handleCommitItem}
            onDeleteItem={handleDeleteItem}
            onSetHeroItem={handleSetHeroItem}
            onRegenerateItem={handleRegenerateItem}
            onCreateCustomSticker={handleCreateCustomSticker}
            onAddStickyNote={handleAddStickyNote}
            onAddWashiTape={handleAddWashiTape}
            onAddInkStamp={handleAddInkStamp}
            onUploadPhotoFile={handleUploadPhotoFile}
            onPlaceMayaAttachment={handlePlaceMayaAttachment}
            stickerAssets={allStickers}
            onRefreshStickers={refreshStickers}
            onPlaceStickerAsset={handlePlaceStickerAsset}
          />
        ) : view === "calendar" ? (
          <StickerCalendar
            days={days}
            yearMonth={calendarMonth}
            onChangeMonth={handleChangeCalendarMonth}
            vibes={health?.vibes || {}}
            pricing={health?.pricing}
            onOpenDay={handleOpenDayFromNav}
            onRefreshDays={refreshDays}
            onRefreshUsage={refreshUsage}
            onToast={showToast}
          />
        ) : view === "gallery" ? (
          <StickerGallery
            assets={allStickers}
            activeDate={activeDate || todayLocalISO()}
            onPlaceAsset={handlePlaceStickerFromGallery}
          />
        ) : (
          <div style={{ padding: 60, display: "flex", alignItems: "center", gap: 10 }}>
            <Loader2 size={20} className="spin" /> Opening your scrapbook...
          </div>
        )}
      </main>

      {importOpen && (
        <ImportModal
          defaultDate={activeDate || todayLocalISO()}
          vibes={health?.vibes || {}}
          defaultVibe={selectedVibe}
          onClose={() => setImportOpen(false)}
          onSubmit={handleImportSubmit}
        />
      )}

      {modelsOpen && health?.providers && (
        <Modal titleId="models-modal-title" onClose={() => setModelsOpen(false)}>
            <h2 id="models-modal-title">AI Providers &amp; Models</h2>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", fontSize: "0.78rem" }}>
              <span
                className="source-pill"
                style={{
                  background: health.gemini_configured
                    ? "rgba(94, 130, 107, 0.16)"
                    : "rgba(180, 62, 46, 0.12)",
                  color: health.gemini_configured ? "#3d5f49" : "#9c3232",
                }}
              >
                {health.gemini_configured ? "✓ Gemini API ready" : "✕ GEMINI_API_KEY missing"}
              </span>
              <span
                className="source-pill"
                style={{
                  background: health.openai_configured
                    ? "rgba(94, 130, 107, 0.16)"
                    : "rgba(180, 62, 46, 0.12)",
                  color: health.openai_configured ? "#3d5f49" : "#9c3232",
                }}
              >
                {health.openai_configured ? "✓ OpenAI API ready" : "✕ OPENAI_API_KEY missing"}
              </span>
              <span
                className="source-pill"
                style={{
                  background: health.chatgpt_configured
                    ? "rgba(94, 130, 107, 0.16)"
                    : "rgba(180, 62, 46, 0.12)",
                  color: health.chatgpt_configured ? "#3d5f49" : "#9c3232",
                }}
              >
                {health.chatgpt_configured
                  ? "✓ ChatGPT Plan connected (Maya)"
                  : "✕ ChatGPT Plan not signed in"}
              </span>
            </div>

            <label className="field-label">
              Journal Reader &amp; Mood Analysis Model
              <select
                className="field-input"
                value={draftAiSettings.text_model}
                onChange={(e) => {
                  const chosen = health.providers!.text_models.find(
                    (m) => m.id === e.target.value
                  );
                  if (chosen) {
                    setDraftAiSettings((cur) => ({
                      ...cur,
                      text_provider: chosen.provider,
                      text_model: chosen.id,
                    }));
                  }
                }}
              >
                {health.providers.text_models.map((m) => (
                  <option
                    key={m.id}
                    value={m.id}
                    disabled={
                      (m.provider === "gemini" && !health.gemini_configured) ||
                      (m.provider === "openai" && !health.openai_configured) ||
                      (m.provider === "chatgpt" && !health.chatgpt_configured)
                    }
                  >
                    {m.name} (
                    {m.est_per_day_usd === 0
                      ? "included in plan"
                      : `~$${m.est_per_day_usd.toFixed(4)}/day`}
                    ) — {m.desc}
                  </option>
                ))}
              </select>
            </label>

            <label className="field-label">
              Sticker Illustrator Model
              <select
                className="field-input"
                value={draftAiSettings.image_model}
                onChange={(e) => {
                  const chosen = health.providers!.image_models.find(
                    (m) => m.id === e.target.value
                  );
                  if (chosen) {
                    setDraftAiSettings((cur) => ({
                      ...cur,
                      image_provider: chosen.provider,
                      image_model: chosen.id,
                    }));
                  }
                }}
              >
                {health.providers.image_models.map((m) => (
                  <option
                    key={m.id}
                    value={m.id}
                    disabled={
                      (m.provider === "gemini" && !health.gemini_configured) ||
                      (m.provider === "openai" && !health.openai_configured) ||
                      (m.provider === "chatgpt" && !health.chatgpt_configured)
                    }
                  >
                    {m.name} (
                    {m.per_image_usd === 0
                      ? "included in plan"
                      : `~$${m.per_image_usd.toFixed(4)}/sticker`}
                    ) — {m.desc}
                  </option>
                ))}
              </select>
            </label>

            <p style={{ margin: 0, fontSize: "0.78rem", color: "var(--ink-soft)" }}>
              You can mix &amp; match freely. Image rates reflect published image-output pricing;
              prompt input tokens may add slightly.
            </p>

            <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button className="btn" onClick={() => setModelsOpen(false)}>
                Cancel
              </button>
              <button
                className="btn btn-primary"
                onClick={() => handleSaveAISettings(draftAiSettings)}
              >
                Save Model Choice
              </button>
            </div>
        </Modal>
      )}

      {toast && (
        <div className="toast">
          <Sparkles size={15} color="#f5c663" />
          <span>{toast}</span>
        </div>
      )}
    </div>
  );
}
