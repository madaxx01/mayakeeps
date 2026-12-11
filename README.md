<div align="center">

<img src="docs/media/social-preview.png" alt="MayaKeeps — AI Journal, Realtime Voice, and Illustrated Scrapbook powered by CiteMem" width="100%" />

# MayaKeeps

**A local-first AI journaling companion, OpenAI Realtime voice partner, and illustrated keepsake scrapbook — powered by [CiteMem](https://github.com/madaxx01/citemem).**

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776ab.svg)](pyproject.toml)
[![Memory Engine](https://img.shields.io/badge/memory-CiteMem%200.2-4fd6be.svg)](https://pypi.org/project/citemem/)

[Demo](#live-demo) · [Quickstart](#quickstart-3-steps) · [CiteMem Showcase](#powered-by-citemem) · [Screenshots](#screenshots) · [Configuration](#configuration)

</div>

---

## Live Demo

<p align="center">
  <img src="docs/media/mayakeeps-demo.gif" alt="MayaKeeps live walkthrough: Chat, CiteMem Memory Inspector, Verify &amp; Refute invalidation, Themes, and Keepsake Scrapbook" width="100%" />
</p>

> 🎬 **Watch the 16-second Launch Trailer (with audio):** [`mayakeeps-promo.mp4`](https://github.com/madaxx01/mayakeeps/releases/download/v0.1.0/mayakeeps-promo.mp4) · **Full UI Walkthrough MP4:** [`mayakeeps-demo.mp4`](https://github.com/madaxx01/mayakeeps/releases/download/v0.1.0/mayakeeps-demo.mp4)

---

## Why MayaKeeps?

Most AI companions either forget everything between sessions or stuff opaque, unverified summaries into a vector database you can't inspect or trust.

**MayaKeeps** is the flagship reference application for **[CiteMem](https://github.com/madaxx01/citemem)** — every memory Maya keeps about you is backed by an **exact verbatim quote**, tracked across **immutable revisions**, and **automatically invalidates derived profiles** the instant you correct or forget something.

### Key Features

- **Zero-Friction OpenAI Setup:** No Ollama, no Docker, no local voice dependencies required. Launch `mayakeeps-web` and click **Continue with ChatGPT** (auto-configures Chat + CiteMem extraction) or paste an **`OPENAI_API_KEY`** (unlocks Chat, Extraction, OpenAI Realtime Voice, Hybrid Embeddings, and Scrapbook Stickers in one step).
- **Inspectable, Quote-Backed Memory ([CiteMem](https://github.com/madaxx01/citemem)):**
  - Every fact cites its exact verbatim substring (`“We just moved to Portland last month”`) and source message ID.
  - **Verify** promotes asserted memories to `verified` through CiteMem's explicit verification policy.
  - **History** displays the complete revision timeline (`rev 1 → rev 2 → ...`).
  - **Forget / Refute** records a user correction source and immediately marks dependent Subject Profiles `STALE`.
  - Runs **zero-config lexical retrieval** out of the box and upgrades automatically to **OpenAI hybrid retrieval** (`text-embedding-3-small`) when `OPENAI_API_KEY` is configured.
- **OpenAI Realtime Voice ("Dots"):** Natural, interruptible WebRTC voice conversations right in the browser with read-only tool access and automatic CiteMem transcript ingestion.
- **Keepsake Illustrated Scrapbook (`/scrapbook/`):** Turns your daily journal entries into illustrated flipbook spreads with die-cut stickers, polaroids, and exportable PNGs.
- **Four Built-In Themes:** Switch instantly between **Antigravity**, **Warm**, **Midnight**, and **Paper**.
- **Everyday Companion Tools:** Approval-gated workspace file & command tools, zero-config web search (DuckDuckGo by default, optional SearXNG), weather (NWS / Open-Meteo), morning news RSS feeds, todos, habits, and reminders.
- **Optional Providers:** Also supports **Google Gemini** (`GEMINI_API_KEY`) and **local Ollama / OpenAI-compatible servers** (`pip install -e ".[local-llm]"`).

---

## Quickstart (3 Steps)

Requires **Python 3.11+**.

```bash
git clone https://github.com/madaxx01/mayakeeps.git
cd mayakeeps

# 1. Create a virtual environment and install
uv venv && uv pip install -e .
# or: python -m venv .venv && pip install -e .

# 2. Start MayaKeeps Web UI
mayakeeps-web
```

3. Open **http://127.0.0.1:8765** in your browser:
   - Click **Continue with ChatGPT** to connect your ChatGPT subscription (models auto-configure immediately), **or**
   - Paste an **`OPENAI_API_KEY`** (or export it in your shell) to unlock Chat, OpenAI Realtime Voice, Hybrid Embeddings, and Scrapbook Stickers in one step.

Prefer the terminal? Run `mayakeeps` for the CLI companion.

---

## Screenshots

<table>
  <tr>
    <td width="50%">
      <img src="docs/media/hero-chat.png" alt="MayaKeeps Chat in Antigravity theme" />
      <br /><sub><strong>Chat &amp; Streaming</strong> (Antigravity theme)</sub>
    </td>
    <td width="50%">
      <img src="docs/media/citemem-inspector.png" alt="CiteMem Memory Inspector" />
      <br /><sub><strong>CiteMem Memory Inspector</strong> — verbatim quotes, profiles &amp; revisions</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/media/theme-paper.png" alt="MayaKeeps Paper light theme" />
      <br /><sub><strong>Paper Theme</strong> (plus Warm, Midnight &amp; Antigravity)</sub>
    </td>
    <td width="50%">
      <img src="docs/media/scrapbook.png" alt="Keepsake Illustrated Scrapbook" />
      <br /><sub><strong>Keepsake Scrapbook</strong> — daily illustrated spreads &amp; stickers</sub>
    </td>
  </tr>
</table>

<p align="center">
  <img src="docs/media/sticker-calendar.png" alt="Keepsake Sticker Calendar — a full month of illustrated daily journal stickers" width="100%" />
  <br /><sub><strong>Keepsake Sticker Calendar</strong> — watch a whole month of journal entries come alive as daily illustrated stickers</sub>
</p>

<p align="center">
  <img src="docs/media/sticker-drawer.png" alt="Keepsake Sticker &amp; Snapshot Drawer — reusable library of AI-illustrated die-cut gouache stickers" width="100%" />
  <br /><sub><strong>Keepsake Sticker Drawer</strong> — every journal entry builds your reusable hand-illustrated die-cut sticker collection</sub>
</p>

---

## Powered by CiteMem

MayaKeeps cleanly separates application state (`mayakeeps.db`) from long-term memory (`mayakeeps_memory.db`, managed entirely by **[CiteMem](https://github.com/madaxx01/citemem)**):

```mermaid
flowchart LR
    U[Chat / Voice Turn] --> DB[(mayakeeps.db<br/>sessions, tasks, attachments)]
    U --> CM[CiteMem Store<br/>mayakeeps_memory.db]
    CM --> EX[Incremental Extractor<br/>verbatim quote check]
    EX --> REV[Versioned Revisions<br/>asserted / verified / refuted]
    REV --> PROF[Derived Subject Profiles<br/>auto-invalidated on change]
    REV --> RET[Lexical or OpenAI Hybrid Retrieval]
    PROF --> PROMPT[Next Turn Prompt +<br/>Memory Inspector UI]
    RET --> PROMPT
    DB --> SB[Keepsake Scrapbook<br/>/scrapbook/]
```

### Try the CiteMem Workflow Yourself
1. Chat a couple turns in MayaKeeps (mention your city, a project, or a favorite routine).
2. Click **Memory → Process Pending Now**.
3. Expand **History**, click **Verify** to run CiteMem's verification policy, or click **Forget / Refute** to watch the **Subject Profile** flip immediately from `FRESH` to `STALE`.

---

## Customizing Maya's Persona

Edit [`persona/maya.md`](persona/maya.md) directly, or point `MAYAKEEPS_PERSONA_PATH` at one of the included templates in [`persona/examples/`](persona/examples/):
- [`persona/examples/coach.md`](persona/examples/coach.md) — grounded accountability & habits coach
- [`persona/examples/thinking-partner.md`](persona/examples/thinking-partner.md) — direct intellectual sparring partner
- [`persona/examples/journal-minimal.md`](persona/examples/journal-minimal.md) — quiet, short-reply evening journal

---

## Configuration

All environment variables are optional (see [`.env.example`](.env.example)):

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | *(optional)* | Enables OpenAI API chat, Realtime Voice ("Dots"), Scrapbook stickers, and hybrid embeddings |
| `GEMINI_API_KEY` | *(optional)* | Enables Google Gemini provider and Gemini scrapbook illustration |
| `MAYAKEEPS_HOME_LOCATION` | *(unset)* | Default city for `weather_today` (e.g. `"Portland, Oregon"`) |
| `MAYAKEEPS_TIMEZONE` | *(system local)* | Explicit IANA timezone (e.g. `America/Los_Angeles`) |
| `MAYAKEEPS_WEB_TOKEN` | *(unset)* | Shared bearer token required to bind non-loopback (`MAYAKEEPS_HOST=0.0.0.0`) |
| `MAYAKEEPS_SEARXNG_URL` | *(unset)* | Optional self-hosted SearXNG URL (overrides zero-config DuckDuckGo search) |
| `MAYAKEEPS_EMBEDDING_PROVIDER` | `auto` | `auto` (OpenAI if key set, else lexical), `openai`, `ollama`, or `lexical` |
| `MAYAKEEPS_DATA_DIR` | project root | Directory for `mayakeeps.db`, `mayakeeps_memory.db`, and `scrapbook_data/` |
| `MAYAKEEPS_PERSONA_PATH` | `persona/maya.md` | Path to custom persona markdown |

### Optional Local LLMs (Ollama / LM Studio)

```bash
pip install -e ".[local-llm]"
```

Select **Local** in the **Models** drawer (optionally set `OLLAMA_HOST` or `MAYAKEEPS_CHAT_OPENAI_URL`).

---

## Security, Privacy & Tests

- **Local-first storage:** All journals, memories, and scrapbook data live locally on your machine.
- **Credential security:** UI-saved tokens/keys use Windows DPAPI on Windows and `0o600` per-user files on macOS/Linux.
- **Fail-closed networking & tool approvals:** Loopback-only unless `MAYAKEEPS_WEB_TOKEN` is set; file writes and shell commands always require explicit UI approval. See [SECURITY.md](SECURITY.md).
- **Run tests:**
  ```bash
  pip install -e ".[dev]"
  pytest -v
  ```

## License

Apache-2.0 — see [LICENSE](LICENSE). Built to showcase **[CiteMem](https://github.com/madaxx01/citemem)**.
