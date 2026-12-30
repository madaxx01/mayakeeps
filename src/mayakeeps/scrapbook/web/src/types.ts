export interface VibeOption {
  name: string;
  desc: string;
  prompt: string;
}

export type ScrapbookProvider = "gemini" | "gemini_sub" | "openai" | "chatgpt";

export interface TextModelOption {
  provider: ScrapbookProvider;
  id: string;
  name: string;
  desc: string;
  input_per_1m_usd: number;
  output_per_1m_usd: number;
  est_per_day_usd: number;
}

export interface ImageModelOption {
  provider: ScrapbookProvider;
  id: string;
  name: string;
  desc: string;
  per_image_usd: number;
}

export interface ProviderVerifyResult {
  ok: boolean;
  provider: string;
  latency_ms?: number;
  error?: string;
  text_models: TextModelOption[];
  image_models: ImageModelOption[];
}

export interface ProviderCatalog {
  text_models: TextModelOption[];
  image_models: ImageModelOption[];
}

export interface AISettings {
  text_provider: ScrapbookProvider;
  text_model: string;
  image_provider: ScrapbookProvider;
  image_model: string;
}

export interface PricingInfo {
  text_provider?: string;
  text_model: string;
  image_provider?: string;
  image_model: string;
  text_input_per_1m_usd: number;
  text_output_per_1m_usd: number;
  analysis_est_usd: number;
  image_1k_usd: number;
}

export interface UsageSummary {
  total: {
    calls?: number;
    input_tokens?: number;
    output_tokens?: number;
    images_generated?: number;
    estimated_cost_usd?: number;
  };
  today: {
    calls?: number;
    images_generated?: number;
    estimated_cost_usd?: number;
  };
}

export interface ProviderAuthInfo {
  connected: boolean;
  auth_mode: string;
  source: string;
  email?: string;
  login?: {state: string; message: string};
  oauth_configured?: boolean;
  adc_available?: boolean;
}

export interface HealthInfo {
  ok: boolean;
  maya_db_connected: boolean;
  gemini_configured: boolean;
  gemini_sub_configured?: boolean;
  openai_configured?: boolean;
  chatgpt_configured?: boolean;
  provider_auth?: Record<string, ProviderAuthInfo>;
  vibes: Record<string, VibeOption>;
  providers?: ProviderCatalog;
  settings?: AISettings;
  pricing?: PricingInfo;
  usage?: UsageSummary;
}

export type StickerCountOption = "auto" | "0" | "1" | "2" | "3" | "4";

export interface DaySummary {
  date: string;
  title: string | null;
  mood: string | null;
  mood_emoji: string | null;
  mood_color: string | null;
  palette: string[];
  paper_style: PaperStyle;
  preview: string;
  has_maya: boolean;
  has_local_entry: boolean;
  message_count: number;
  user_message_count: number;
  item_count: number;
  hero_item_id: string | null;
  hero_image_url: string | null;
  hero_label: string | null;
  illustrated: boolean;
  maya_image_count: number;
}

export type PaperStyle = "dotgrid" | "ruled" | "blank" | "graph";
export type FrameStyle = "diecut" | "polaroid" | "taped" | "clean" | "washi" | "stamp";

export interface JournalParagraph {
  id: string;
  role: "user" | "assistant";
  text: string;
  time_label: string;
  created_at: string;
  session_id: number | null;
  source: "maya" | "local";
  is_edited?: boolean;
  original_text?: string;
}

export interface MayaAttachment {
  id: string;
  name: string;
  media_type: string;
  size: number;
}

export interface StickerAsset {
  id: string;
  kind: "sticker" | "photo";
  label: string;
  prompt: string;
  vibe: string;
  image_url: string;
  created_at: string;
}

export interface ScrapbookItem {
  id: string;
  date: string;
  asset_id?: string | null;
  kind: "sticker" | "photo" | "tape" | "note";
  label: string;
  prompt: string;
  vibe: string;
  image_url: string;
  source_paragraph_id: string | null;
  source_quote: string | null;
  x: number;
  y: number;
  width: number;
  height: number;
  rotation: number;
  z_index: number;
  frame_style: FrameStyle;
  caption: string;
  tape_color: string;
  created_at: string;
}

export interface DayMeta {
  date: string;
  title: string | null;
  mood: string | null;
  mood_emoji: string | null;
  mood_color: string | null;
  palette: string[];
  paper_style: PaperStyle;
  custom_text: string | null;
  paragraph_overrides?: Record<string, string | null>;
  hero_item_id: string | null;
  illustrated_at: string | null;
  updated_at: string | null;
}

export interface DayDetail {
  date: string;
  meta: DayMeta;
  paragraphs: JournalParagraph[];
  maya_paragraphs: JournalParagraph[];
  custom_paragraphs: JournalParagraph[];
  all_messages: JournalParagraph[];
  summaries: string[];
  maya_attachments: MayaAttachment[];
  items: ScrapbookItem[];
  has_maya_source: boolean;
}
