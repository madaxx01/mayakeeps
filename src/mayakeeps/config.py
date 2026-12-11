"""Configuration for MayaKeeps. All personal settings are env-driven or UI-configurable."""
from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = Path(os.environ.get("MAYAKEEPS_DATA_DIR", str(PROJECT_ROOT)))
DB_PATH = Path(os.environ.get("MAYAKEEPS_DB_PATH", str(DATA_DIR / "mayakeeps.db")))
MEMORY_DB_PATH = Path(
    os.environ.get("MAYAKEEPS_MEMORY_DB_PATH", str(DATA_DIR / "mayakeeps_memory.db"))
)
PERSONA_PATH = Path(
    os.environ.get("MAYAKEEPS_PERSONA_PATH", str(PROJECT_ROOT / "persona" / "maya.md"))
)
MEMORY_NAMESPACE = os.environ.get("MAYAKEEPS_NAMESPACE", "mayakeeps:journal")


def state_root() -> Path:
    """Cross-platform per-user state directory for credentials and provider settings."""
    override = os.environ.get("MAYAKEEPS_STATE_DIR")
    if override:
        return Path(override)
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        return Path(local) / "MayaKeeps" if local else Path.home() / ".mayakeeps"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MayaKeeps"
    xdg = os.environ.get("XDG_DATA_HOME")
    return (Path(xdg) if xdg else Path.home() / ".local" / "share") / "mayakeeps"


# --- Provider & model defaults ------------------------------------------------
# OpenAI (ChatGPT subscription OAuth or OPENAI_API_KEY) is the zero-config default.
# Local Ollama / OpenAI-compatible servers and Gemini remain optional.

OPENAI_DEFAULT_MODEL = os.environ.get("MAYAKEEPS_OPENAI_MODEL", "gpt-4.1-mini")
OPENAI_EMBEDDING_MODEL = os.environ.get(
    "MAYAKEEPS_OPENAI_EMBEDDING_MODEL", "text-embedding-3-small"
)
OPENAI_EMBEDDING_DIM = int(os.environ.get("MAYAKEEPS_OPENAI_EMBEDDING_DIM", "768"))

CHAT_MODEL = os.environ.get("MAYAKEEPS_LOCAL_CHAT_MODEL", "gemma3:12b")
EXTRACTION_MODEL = os.environ.get("MAYAKEEPS_LOCAL_EXTRACTION_MODEL") or CHAT_MODEL
EMBEDDING_MODEL = os.environ.get("MAYAKEEPS_LOCAL_EMBEDDING_MODEL", "nomic-embed-text")
EMBEDDING_PROVIDER = os.environ.get("MAYAKEEPS_EMBEDDING_PROVIDER", "auto").lower()

_DEFAULT_OLLAMA_HOST = os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434"
CHAT_OPENAI_URL = os.environ.get("MAYAKEEPS_CHAT_OPENAI_URL", "")
CHAT_OLLAMA_HOST = os.environ.get("MAYAKEEPS_CHAT_OLLAMA_HOST", _DEFAULT_OLLAMA_HOST)
EXTRACTION_OLLAMA_HOST = os.environ.get(
    "MAYAKEEPS_EXTRACTION_OLLAMA_HOST", _DEFAULT_OLLAMA_HOST
)
EMBEDDING_OLLAMA_HOST = os.environ.get(
    "MAYAKEEPS_EMBEDDING_OLLAMA_HOST", _DEFAULT_OLLAMA_HOST
)

NUM_CTX = int(os.environ.get("MAYAKEEPS_NUM_CTX", "32768"))
EXTRACTION_NUM_PREDICT = int(os.environ.get("MAYAKEEPS_EXTRACTION_NUM_PREDICT", "4096"))

# --- Conversation & memory budgets -------------------------------------------
RECENT_WINDOW = int(os.environ.get("MAYAKEEPS_RECENT_WINDOW", "20"))
PAST_SUMMARIES = int(os.environ.get("MAYAKEEPS_PAST_SUMMARIES", "3"))
MEMORY_CONTEXT_BUDGET = int(os.environ.get("MAYAKEEPS_MEMORY_BUDGET", "3500"))
TOP_K_RELEVANT_FACTS = int(os.environ.get("MAYAKEEPS_TOP_K_FACTS", "12"))

# --- Web server & sessions ---------------------------------------------------
WEB_AUTH_TOKEN = os.environ.get("MAYAKEEPS_WEB_TOKEN", "")
WEB_SESSION_IDLE_MINUTES = int(os.environ.get("MAYAKEEPS_SESSION_IDLE_MINUTES", "240"))

# --- Reminders & habits ------------------------------------------------------
REMINDER_AUTO_MISS_DAYS = 2
REMINDER_UPCOMING_WINDOW_HOURS = 48
REMINDER_LIST_DEFAULT_DAYS = 7
HABIT_CRITICAL_CATEGORIES = {"medication"}

# --- Web search, weather & news (zero-config defaults) -----------------------
SEARCH_ENABLED = os.environ.get("MAYAKEEPS_SEARCH_ENABLED", "1") != "0"
# Empty by default -> uses DuckDuckGo (ddgs) with zero setup.
# Set MAYAKEEPS_SEARXNG_URL (e.g. http://127.0.0.1:8888) to prefer self-hosted SearXNG.
SEARXNG_URL = os.environ.get("MAYAKEEPS_SEARXNG_URL", "").strip()
SEARCH_MAX_RESULTS = int(os.environ.get("MAYAKEEPS_SEARCH_MAX_RESULTS", "5"))
SEARCH_TIMEOUT_S = float(os.environ.get("MAYAKEEPS_SEARCH_TIMEOUT_S", "10.0"))

# Optional home location for weather_today (e.g. "Seattle, Washington" or "London, UK").
# Leave empty so Maya asks the user or resolves whichever city they mention.
HOME_LOCATION = os.environ.get("MAYAKEEPS_HOME_LOCATION", "").strip()
# Optional comma-separated news interests (e.g. "us_world,ai,cybersecurity,tech").
NEWS_TOPICS = os.environ.get("MAYAKEEPS_NEWS_TOPICS", "us_world,ai,tech,science").strip()

# --- Native tools (approval-gated for mutating actions) ----------------------
TOOLS_ENABLED = os.environ.get("MAYAKEEPS_TOOLS_ENABLED", "1") != "0"
TOOL_DEFAULT_WORKSPACE = Path(
    os.environ.get("MAYAKEEPS_TOOL_WORKSPACE", str(Path.home() / "mayakeeps-workspace"))
)
TOOL_EXTRA_ROOTS = [
    Path(p) for p in os.environ.get("MAYAKEEPS_TOOL_ROOTS", "").split(os.pathsep) if p.strip()
]
TOOL_MAX_ROUNDS = int(os.environ.get("MAYAKEEPS_TOOL_MAX_ROUNDS", "25"))
TOOL_APPROVAL_TTL_S = 600
