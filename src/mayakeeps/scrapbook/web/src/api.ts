import type {
  AISettings,
  DayDetail,
  DaySummary,
  HealthInfo,
  PricingInfo,
  ProviderVerifyResult,
  ScrapbookItem,
  StickerAsset,
  StickerCountOption,
  UsageSummary,
} from "./types";

/**
 * Automatically detects whether Keepsake is served at root ("/")
 * or mounted inside Maya ("/scrapbook").
 */
export const BASE_PREFIX = window.location.pathname.startsWith("/scrapbook")
  ? "/scrapbook"
  : "";

export const IS_EMBEDDED_IN_MAYA = BASE_PREFIX === "/scrapbook";

function getMayaToken(): string {
  try {
    return localStorage.getItem("mayakeeps_token") || "";
  } catch {
    return "";
  }
}

export function apiUrl(path: string): string {
  return `${BASE_PREFIX}${path}`;
}

export function assetUrl(url: string): string {
  if (!url) return "";
  if (url.startsWith("http://") || url.startsWith("https://") || url.startsWith("data:")) {
    return url;
  }
  return BASE_PREFIX && url.startsWith(BASE_PREFIX + "/")
    ? url
    : `${BASE_PREFIX}${url.startsWith("/") ? url : `/${url}`}`;
}

export function formatEstCost(
  count: StickerCountOption,
  days = 1,
  pricing?: PricingInfo
): string {
  const analysis = pricing?.analysis_est_usd ?? 0.002;
  const perImg = pricing?.image_1k_usd ?? 0.0336;
  if (count === "auto") {
    const lo = days * (analysis + 1 * perImg);
    const hi = days * (analysis + 3 * perImg);
    return `~$${lo.toFixed(2)}–$${hi.toFixed(2)}`;
  }
  const n = Number(count) || 0;
  const total = days * (analysis + n * perImg);
  return total < 0.01 ? `~$${total.toFixed(3)}` : `~$${total.toFixed(2)}`;
}

async function req<T>(url: string, init?: RequestInit): Promise<T> {
  const tok = IS_EMBEDDED_IN_MAYA ? getMayaToken() : "";
  const authHeaders: Record<string, string> = tok ? { Authorization: `Bearer ${tok}` } : {};
  const res = await fetch(apiUrl(url), {
    ...init,
    headers: { "Content-Type": "application/json", ...authHeaders, ...(init?.headers || {}) },
  });
  if (res.status === 401 && IS_EMBEDDED_IN_MAYA && url === "/api/health") {
    const entered = window.prompt("Enter MayaKeeps web access token:")?.trim();
    if (entered) {
      localStorage.setItem("mayakeeps_token", entered);
      return req<T>(url, init);
    }
  }
  if (!res.ok) {
    let msg = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) msg = String(data.detail);
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export const api = {
  health: () => req<HealthInfo>("/api/health"),

  updateSettings: (patch: Partial<AISettings>) =>
    req<{ settings: AISettings; pricing: PricingInfo }>("/api/settings", {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),

  verifyProvider: (provider: string) =>
    req<ProviderVerifyResult>("/api/providers/verify", {
      method: "POST",
      body: JSON.stringify({ provider }),
    }),

  loginProvider: (provider: "gemini" | "chatgpt") =>
    req<{ url?: string; user_code?: string; connected?: boolean; pending?: boolean; needs_oauth_config?: boolean; message?: string; source?: string }>(`/api/providers/${provider}/login`, {
      method: "POST",
    }),

  usage: () => req<{ pricing: PricingInfo; usage: UsageSummary }>("/api/usage"),

  listDays: () => req<{ days: DaySummary[]; total: number }>("/api/days"),

  getDay: (date: string) => req<DayDetail>(`/api/days/${date}`),

  updateDay: (date: string, patch: Record<string, unknown>) =>
    req<DayDetail>(`/api/days/${date}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),

  illustrateDay: (
    date: string,
    opts: { vibe: string; sticker_count?: StickerCountOption; replace_existing?: boolean }
  ) =>
    req<DayDetail>(`/api/days/${date}/illustrate`, {
      method: "POST",
      body: JSON.stringify({
        vibe: opts.vibe,
        sticker_count: opts.sticker_count ?? "auto",
        replace_existing: opts.replace_existing ?? true,
      }),
    }),

  illustrateDayStreamUrl: (
    date: string,
    opts: { vibe: string; sticker_count: StickerCountOption; replace_existing?: boolean }
  ) => {
    return apiUrl(
      `/api/days/${date}/illustrate/stream?vibe=${encodeURIComponent(
        opts.vibe
      )}&sticker_count=${encodeURIComponent(opts.sticker_count)}&replace_existing=${
        opts.replace_existing ?? true
      }`
    );
  },

  illustrateMonthStreamUrl: (
    yearMonth: string,
    opts: { vibe: string; sticker_count: StickerCountOption; only_unillustrated: boolean }
  ) => {
    return apiUrl(
      `/api/months/${yearMonth}/illustrate/stream?vibe=${encodeURIComponent(
        opts.vibe
      )}&sticker_count=${encodeURIComponent(opts.sticker_count)}&only_unillustrated=${
        opts.only_unillustrated
      }`
    );
  },

  generateSingleSticker: (
    date: string,
    payload: {
      prompt: string;
      label: string;
      vibe: string;
      source_paragraph_id?: string | null;
      source_quote?: string | null;
    }
  ) =>
    req<ScrapbookItem>(`/api/days/${date}/stickers/generate`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  addItem: (date: string, payload: Partial<ScrapbookItem>) =>
    req<ScrapbookItem>(`/api/days/${date}/items`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  placeStickerAsset: (
    date: string,
    assetId: string,
    opts?: Partial<ScrapbookItem>
  ) =>
    req<ScrapbookItem>(`/api/days/${date}/items`, {
      method: "POST",
      body: JSON.stringify({ asset_id: assetId, ...(opts || {}) }),
    }),

  updateItem: (itemId: string, patch: Partial<ScrapbookItem>) =>
    req<ScrapbookItem>(`/api/items/${itemId}`, {
      method: "PATCH",
      body: JSON.stringify(patch),
    }),

  deleteItem: (itemId: string) =>
    req<{ deleted: boolean }>(`/api/items/${itemId}`, { method: "DELETE" }),

  regenerateSticker: (
    itemId: string,
    payload: { prompt?: string; vibe?: string; label?: string }
  ) =>
    req<ScrapbookItem>(`/api/items/${itemId}/regenerate`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  uploadPhoto: (
    date: string,
    payload: { data_url: string; filename: string; caption?: string; frame_style?: string }
  ) =>
    req<ScrapbookItem>(`/api/days/${date}/photos`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  placeMayaAttachment: (date: string, attachmentId: string) =>
    req<ScrapbookItem>(`/api/days/${date}/maya-attachments/${attachmentId}/place`, {
      method: "POST",
    }),

  importEntry: (payload: {
    date: string;
    title?: string;
    text: string;
    auto_illustrate?: boolean;
    vibe?: string;
  }) =>
    req<DayDetail>("/api/import", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  listAllStickers: () => req<{ items: StickerAsset[] }>("/api/stickers"),
};
