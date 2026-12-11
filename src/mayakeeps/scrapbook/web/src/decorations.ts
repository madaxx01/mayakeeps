export interface WashiPattern {
  id: string;
  name: string;
  bg: string;
  cssBackground: string;
}

export interface InkStamp {
  id: string;
  name: string;
  color: string;
  svgPath: string;
}

export const WASHI_PATTERNS: WashiPattern[] = [
  {
    id: "washi-terracotta",
    name: "Terracotta Stripe",
    bg: "#d9886a",
    cssBackground:
      "repeating-linear-gradient(45deg, rgba(217,136,106,0.82) 0px, rgba(217,136,106,0.82) 7px, rgba(247,225,212,0.82) 7px, rgba(247,225,212,0.82) 14px)",
  },
  {
    id: "washi-sage",
    name: "Sage Gingham",
    bg: "#98b39b",
    cssBackground:
      "repeating-linear-gradient(90deg, rgba(142,172,146,0.45) 0 10px, transparent 10px 20px), repeating-linear-gradient(0deg, rgba(142,172,146,0.45) 0 10px, rgba(226,236,224,0.75) 10px 20px)",
  },
  {
    id: "washi-honey",
    name: "Honey Polka",
    bg: "#ebd194",
    cssBackground:
      "radial-gradient(rgba(196,133,44,0.52) 2.2px, transparent 2.2px), rgba(245,224,168,0.82)",
  },
  {
    id: "washi-kraft",
    name: "Kraft Paper",
    bg: "#c9ae8c",
    cssBackground:
      "repeating-linear-gradient(-30deg, rgba(182,150,113,0.72) 0 2px, rgba(208,181,146,0.78) 2px 6px)",
  },
  {
    id: "washi-blush",
    name: "Blush Linen",
    bg: "#e5b9b4",
    cssBackground:
      "repeating-linear-gradient(90deg, rgba(229,185,180,0.8) 0 4px, rgba(245,221,218,0.8) 4px 8px)",
  },
  {
    id: "washi-indigo",
    name: "Midnight Stars",
    bg: "#586882",
    cssBackground:
      "radial-gradient(rgba(255,244,204,0.8) 1.5px, transparent 1.5px), rgba(82,98,124,0.82)",
  },
];

export const INK_STAMPS: InkStamp[] = [
  {
    id: "stamp-coffee",
    name: "Coffee Cup",
    color: "#7c4a32",
    svgPath:
      "M16 26h28v16a10 10 0 0 1-10 10H26a10 10 0 0 1-10-10V26zm28 4h5a5 5 0 0 1 0 10h-5M22 18c0-3 3-4 3-7M30 18c0-3 3-4 3-7M38 18c0-3 3-4 3-7M12 54h38",
  },
  {
    id: "stamp-sun",
    name: "Warm Sun",
    color: "#c9852c",
    svgPath:
      "M32 22a10 10 0 1 0 0 20 10 10 0 1 0 0-20zM32 10v6M32 48v6M10 32h6M48 32h6M16.5 16.5l4.2 4.2M43.3 43.3l4.2 4.2M47.5 16.5l-4.2 4.2M20.7 43.3l-4.2 4.2",
  },
  {
    id: "stamp-moon",
    name: "Crescent Moon",
    color: "#4d5d7a",
    svgPath:
      "M42 38a14 14 0 0 1-18-18 15 15 0 1 0 18 18zM44 16l1.5 3.5L49 21l-3.5 1.5L44 26l-1.5-3.5L39 21l3.5-1.5z",
  },
  {
    id: "stamp-heart",
    name: "Ink Heart",
    color: "#b85042",
    svgPath:
      "M32 50S13 38.5 13 24.5a9.5 9.5 0 0 1 19-1.5 9.5 9.5 0 0 1 19 1.5C51 38.5 32 50 32 50z",
  },
  {
    id: "stamp-sparkle",
    name: "Sparkles",
    color: "#c47d2b",
    svgPath:
      "M32 10l4 14 14 4-14 4-4 14-4-14-14-4 14-4 4-14zM49 40l2 6 6 2-6 2-2 6-2-6-6-2 6-2 2-6z",
  },
  {
    id: "stamp-leaf",
    name: "Botanical Leaf",
    color: "#52785d",
    svgPath:
      "M16 48C16 28 30 14 48 14c0 18-14 34-32 34zm0 0L44 20M26 38l-2-9M34 30l-9-2",
  },
  {
    id: "stamp-bike",
    name: "Bicycle",
    color: "#5b6c7a",
    svgPath:
      "M18 44a8 8 0 1 0 0-16 8 8 0 0 0 0 16zm28 0a8 8 0 1 0 0-16 8 8 0 0 0 0 16zM18 36l10-14h10l8 14M28 22l4 14h14M25 18h7",
  },
  {
    id: "stamp-pine",
    name: "Forest Pine",
    color: "#436850",
    svgPath:
      "M32 10L19 27h8L16 42h32L37 27h8L32 10zM32 42v12",
  },
  {
    id: "stamp-book",
    name: "Open Journal",
    color: "#7a5846",
    svgPath:
      "M12 18c7 0 14 2 20 6 6-4 13-6 20-6v28c-7 0-14 2-20 6-6-4-13-6-20-6V18zm20 6v28",
  },
  {
    id: "stamp-star",
    name: "Postmark Star",
    color: "#a85a3a",
    svgPath:
      "M32 12l5.8 11.8 13 1.9-9.4 9.2 2.2 12.9L32 41.7l-11.6 6.1 2.2-12.9-9.4-9.2 13-1.9L32 12z",
  },
];

export function getWashiPattern(id: string): WashiPattern {
  return WASHI_PATTERNS.find((w) => w.id === id) || WASHI_PATTERNS[0];
}

export function getInkStamp(id: string): InkStamp {
  return INK_STAMPS.find((s) => s.id === id) || INK_STAMPS[0];
}
