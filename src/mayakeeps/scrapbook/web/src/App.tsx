import { Connections } from "./Connections";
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
  ImageModelOption,
  PaperStyle,
  ProviderVerifyResult,
  ScrapbookItem,
  StickerAsset,
  StickerCountOption,
  TextModelOption,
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
      localStorage.getItem("keepsake_theme") || localStorage.getItem("mayakeeps_theme") || localStorage.getItem("maya_theme") || "paper";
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
    preview?: string;
  } | null>(null);
  const [isRegenerating, setIsRegenerating] = useState(false);
  const [importOpen, setImportOpen] = useState(location.hash === "#journal");
  const [modelsOpen, setModelsOpen] = useState(location.hash === "#models");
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
  const [verifyingProviders, setVerifyingProviders] = useState(false);
  const [verifyMap, setVerifyMap] = useState<Record<string, ProviderVerifyResult>>({});
  const [accountMsg, setAccountMsg] = useState<string>("");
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

        const h = await api.health();
        const dRes = await api.listDays();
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
      if (theme !== "botanical") localStorage.setItem("mayakeeps_theme", theme);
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
    refreshStickers();
    refreshDays();
    refreshUsage();
    showToast("Illustration stopped. The last saved page was kept.");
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
      setIllustrateProgress((prev) => ({
        message: d.message || "Working...",
        current: d.current ?? 0,
        total: d.total ?? 2,
        cost: d.cost_so_far_usd ?? 0,
        preview: prev?.preview,
      }));
    });

    es.addEventListener("sticker_ready", (ev) => {
      const d = JSON.parse((ev as MessageEvent).data);
      // The preview isn't an editable placement until the page commits.
      setIllustrateProgress((prev) => ({
        preview: d.item?.image_url,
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
      if (d.day) setDayDetail((cur) => cur?.date === d.day.date ? d.day : cur);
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
      refreshStickers();
      refreshUsage();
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

  const handleVerifyProviders = useCallback(async () => {
    if (!health) return;
    setVerifyingProviders(true);
    try {
      const targets: string[] = [];
      if (health.openai_configured) targets.push("openai");
      if (health.gemini_configured) targets.push("gemini");
      if (health.gemini_sub_configured) targets.push("gemini_sub");
      if (health.chatgpt_configured) targets.push("chatgpt");
      if (!targets.length) {
        showToast("Connect OpenAI, Gemini, or ChatGPT in MayaKeeps Models first.");
        return;
      }
      const results = await Promise.all(targets.map((p) => api.verifyProvider(p)));
      const nextMap: Record<string, ProviderVerifyResult> = {};
      for (const r of results) nextMap[r.provider] = r;
      setVerifyMap(nextMap);

      setHealth((cur) => {
        if (!cur?.providers) return cur;
        const verifiedProvs = new Set(results.filter((r) => r.ok).map((r) => r.provider));
        const keptText = cur.providers.text_models.filter((m) => !verifiedProvs.has(m.provider));
        const keptImg = cur.providers.image_models.filter((m) => !verifiedProvs.has(m.provider));
        const newText: TextModelOption[] = [...keptText];
        const newImg: ImageModelOption[] = [...keptImg];
        const seenT = new Set(newText.map((m) => `${m.provider}:${m.id}`));
        const seenI = new Set(newImg.map((m) => `${m.provider}:${m.id}`));
        for (const r of results) {
          if (!r.ok) continue;
          for (const tm of r.text_models) {
            const k = `${tm.provider}:${tm.id}`;
            if (!seenT.has(k)) {
              seenT.add(k);
              newText.push(tm);
            }
          }
          for (const im of r.image_models) {
            const k = `${im.provider}:${im.id}`;
            if (!seenI.has(k)) {
              seenI.add(k);
              newImg.push(im);
            }
          }
        }
        return { ...cur, providers: { text_models: newText, image_models: newImg } };
      });
      const okCount = results.filter((r) => r.ok).length;
      showToast(`Verified ${okCount}/${results.length} connected provider(s)`);
    } catch (err) {
      showToast(err instanceof Error ? err.message : "Verification failed");
    } finally {
      setVerifyingProviders(false);
    }
  }, [health, showToast]);

  const handleAccountLogin = useCallback(
    async (provider: "gemini" | "chatgpt") => {
      const label = provider === "gemini" ? "Google" : "ChatGPT";
      setAccountMsg(`Starting ${label} sign-in...`);
      try {
        const r = await api.loginProvider(provider);
        if (r.connected) {
          const fresh = await api.health();
          setHealth(fresh);
          setAccountMsg(`Connected to ${label} (${r.source || "account"}).`);
          showToast(`Connected to ${label}`);
          return;
        }
        if (r.needs_oauth_config) {
          setAccountMsg(
            r.message || `Open MayaKeeps Models → OAuth Setup to enter your ${label} OAuth Client ID.`
          );
          return;
        }
        if (r.pending) {
          setAccountMsg(`Complete ${label} sign-in in your browser...`);
        }
        if (r.url) {
          window.open(r.url, "_blank", "noopener");
          setAccountMsg(
            r.user_code
              ? `Enter code ${r.user_code} at ${r.url} to finish ${label} sign-in...`
              : `Complete ${label} sign-in in your browser...`
          );
        }
        if (r.url || r.pending) {
          let tries = 0;
          const timer = window.setInterval(async () => {
            tries += 1;
            if (tries > 155) {
              setAccountMsg("Sign-in timed out. Try again.");
              window.clearInterval(timer);
              return;
            }
            try {
              const fresh = await api.health();
              const info = fresh.provider_auth?.[provider === "gemini" ? "gemini_sub" : provider];
              if (info?.login?.state === "error" || info?.login?.state === "idle") {
                window.clearInterval(timer);
                setAccountMsg(info.login.message || "Sign-in timed out. Try again.");
                return;
              }
              if (info?.connected && info.login?.state !== "pending") {
                window.clearInterval(timer);
                setHealth(fresh);
                setAccountMsg(`Signed in to ${label}${info.email ? ` (${info.email})` : ""}!`);
                showToast(`Signed in to ${label}`);
              }
            } catch {
              // keep polling
            }
          }, 2000);
        }
      } catch (err) {
        setAccountMsg(err instanceof Error ? err.message : `${label} sign-in failed.`);
      }
    },
    [showToast]
  );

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
            title="Connections and models"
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
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 8 }}>
              <h2 id="models-modal-title" style={{ margin: 0 }}>AI settings</h2>
              <button
                className="btn"
                disabled={verifyingProviders}
                onClick={handleVerifyProviders}
                style={{ fontSize: "0.78rem", padding: "5px 10px" }}
              >
                {verifyingProviders ? "Verifying..." : "Refresh models"}
              </button>
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap", fontSize: "0.78rem" }}>
              {[
                { key: "gemini_sub", label: "Google account", ok: Boolean(health.gemini_sub_configured) },
                { key: "chatgpt", label: "ChatGPT Plan", ok: Boolean(health.chatgpt_configured) },
                { key: "openai", label: "OpenAI API", ok: Boolean(health.openai_configured) },
                { key: "gemini", label: "Gemini API", ok: Boolean(health.gemini_configured) },
              ].filter(p => p.ok || verifyMap[p.key]).map((p) => {
                const v = verifyMap[p.key];
                const auth = health.provider_auth?.[p.key];
                const modeTag = auth?.connected
                  ? auth.auth_mode === "oauth"
                    ? auth.email
                      ? `Account: ${auth.email}`
                      : "Account"
                    : ""
                  : "";
                const isErr = v && !v.ok;
                const isOk = v ? v.ok : p.ok;
                return (
                  <span
                    key={p.key}
                    className="source-pill"
                    title={v?.error || ""}
                    style={{
                      background: isErr
                        ? "rgba(180, 62, 46, 0.14)"
                        : isOk
                        ? "rgba(94, 130, 107, 0.16)"
                        : "rgba(180, 62, 46, 0.10)",
                      color: isErr ? "#9c3232" : isOk ? "#3d5f49" : "#9c3232",
                    }}
                  >
                    {v
                      ? v.ok
                        ? `✓ ${p.label} (${v.latency_ms ?? 0}ms)`
                        : `✕ ${p.label}: failed`
                      : p.ok
                      ? `✓ ${p.label}${modeTag ? ` · ${modeTag}` : ""}`
                      : `✕ ${p.label} not set`}
                  </span>
                );
              })}
            </div>

            {IS_EMBEDDED_IN_MAYA ? (
              <details>
                <summary style={{cursor:"pointer"}}>Manage connections</summary>
                <Connections onChange={async () => {
                  setVerifyMap({});
                  const fresh = await api.health();
                  setHealth(fresh);
                  if (fresh.settings) {setAiSettings(fresh.settings); setDraftAiSettings(fresh.settings);}
                }}/>
              </details>
            ) : (
            <div style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
              <button
                className="btn"
                style={{ fontSize: "0.75rem", padding: "4px 9px" }}
                onClick={() => handleAccountLogin("gemini")}
              >
                {health.gemini_sub_configured
                  ? "Reconnect Google (Gemini)"
                  : health.provider_auth?.gemini?.adc_available &&
                    !health.provider_auth?.gemini?.oauth_configured
                  ? "Connect Google (ADC)"
                  : "Sign in with Google (Gemini)"}
              </button>
              <button
                className="btn"
                style={{ fontSize: "0.75rem", padding: "4px 9px" }}
                onClick={() => handleAccountLogin("chatgpt")}
              >
                {health.chatgpt_configured ? "Reconnect ChatGPT" : "Sign in with ChatGPT"}
              </button>
            </div>)}
            {accountMsg && (
              <div style={{ fontSize: "0.76rem", color: "var(--ink-soft)" }}>{accountMsg}</div>
            )}

            {usage && (
              <div
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  gap: 10,
                  flexWrap: "wrap",
                  padding: "8px 10px",
                  borderRadius: 10,
                  background: "rgba(120, 100, 80, 0.08)",
                  fontSize: "0.78rem",
                }}
              >
                <span>
                  <strong>Today est. spend:</strong> $
                  {(usage.today?.estimated_cost_usd ?? 0).toFixed(4)} ({usage.today?.images_generated ?? 0} stickers)
                </span>
                <span>
                  <strong>All-time:</strong> $
                  {(usage.total?.estimated_cost_usd ?? 0).toFixed(4)} ({usage.total?.images_generated ?? 0} stickers)
                </span>
              </div>
            )}

            <label className="field-label">
              Journal reading and mood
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
                    key={`${m.provider}:${m.id}`}
                    value={m.id}
                    disabled={
                      (m.provider === "gemini" && !health.gemini_configured) ||
                      (m.provider === "gemini_sub" && !health.gemini_sub_configured) ||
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
              Sticker illustrations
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
                    key={`${m.provider}:${m.id}`}
                    value={m.id}
                    disabled={
                      (m.provider === "gemini" && !health.gemini_configured) ||
                      (m.provider === "gemini_sub" && !health.gemini_sub_configured) ||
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
              Prices are estimates. Google account access may incur API charges.
              Verify billing with your provider. The model choices here apply only to Keepsake.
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
