<div align="center">

<img src="docs/media/social-preview.png" alt="MayaKeeps — AI Journal, Realtime Voice, Desktop Widget, and Illustrated Scrapbook powered by CiteMem" width="100%" />

# MayaKeeps

**A local-first AI journaling companion, cross-platform floating desktop widget, voice partner, and illustrated keepsake scrapbook — powered by [CiteMem](https://github.com/madaxx01/citemem).**

[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776ab.svg)](pyproject.toml)
[![Memory Engine](https://img.shields.io/badge/memory-CiteMem%200.2-4fd6be.svg)](https://pypi.org/project/citemem/)
[![Platforms](https://img.shields.io/badge/platforms-macOS%20%7C%20Windows%20%7C%20Linux-7aa2f7.svg)](#step-by-step-setup)

[Demo](#live-demo) · [Step-by-Step Setup](#step-by-step-setup) · [Feature Tour](#feature-tour) · [Desktop Widget](#1-cross-platform-floating-desktop-widget) · [CiteMem](#4-citemem-memory-inspector--direct-file-upload) · [Configuration](#configuration) · [Security & Tests](#security-privacy--tests)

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

**MayaKeeps** is the flagship reference application for **[CiteMem](https://github.com/madaxx01/citemem)** — every memory Maya keeps about you is backed by an **exact verbatim quote**, tracked across **immutable revisions**, and **automatically invalidates derived profiles** the instant you correct or forget something. All fonts and full-color emojis are bundled locally for true offline-first privacy.

---

## Step-by-Step Setup

### Prerequisites
- **Python 3.11+** (required for Web UI, CLI, CiteMem, and Keepsake backend)
- **Node.js 18+** (required for the Electron Desktop Widget and optional Keepsake frontend rebuilds)

### Step 1 — Clone & Install the Python Package

**macOS / Linux:**
```bash
git clone https://github.com/madaxx01/mayakeeps.git
cd mayakeeps

uv venv && uv pip install -e .
# or with standard venv:
# python3 -m venv .venv && .venv/bin/pip install -e .
```

**Windows (PowerShell):**
```powershell
git clone https://github.com/madaxx01/mayakeeps.git
cd mayakeeps

uv venv; uv pip install -e .
# or with standard venv:
# py -3 -m venv .venv; .venv\Scripts\pip.exe install -e .
```

### Step 2 — Run the Web App (or CLI)

**macOS / Linux:**
```bash
.venv/bin/mayakeeps-web
# Or terminal CLI mode:
.venv/bin/mayakeeps
```

**Windows (PowerShell):**
```powershell
.venv\Scripts\mayakeeps-web.exe
# Or terminal CLI mode:
.venv\Scripts\mayakeeps.exe
```

Open **http://127.0.0.1:8765** in your browser. Keepsake Scrapbook is automatically mounted at **http://127.0.0.1:8765/scrapbook/**.

### Step 3 — Connect an AI Provider (First-Run Setup)

Choose **Settings → AI providers** or **Choose an AI provider** on first launch. You can also start with **Write a journal entry** before connecting AI.

- Expand **ChatGPT** for browser sign-in.
- Expand **OpenAI API** to add a key for chat, voice, embeddings and illustrations.
- Expand **Google Gemini** for account sign-in or a key. If required, add your registered desktop OAuth client under **Advanced sign-in**. Google Cloud credentials and an existing Gemini CLI session are opt-in. The CLI connection expires with its current access token.
- For **Local server**, install `pip install -e ".[local-llm]"` and start Ollama or your compatible server.

**Test connection** checks model discovery. **Test and use** switches the selected credential for a provider. Sign-in does not establish subscription coverage or guarantee inference access. Google calls can incur API charges. Keepsake displays estimates based on the underlying model, and its text and image choices are independent of chat.

Choose **Settings → Models** to set the chat and memory models. **Settings → Voice** controls the live voice and model. Change theme or persona in **Appearance**.

### Privacy and memory

- **Private** starts a text-only conversation in the current browser tab. MayaKeeps skips storage, memory retrieval, tools, and local usage logging. Leaving private mode clears the transcript. Your selected provider still receives messages and can retain or bill for them.
- **Settings → Memory & privacy** lets you start in private mode on this browser, use local keyword search without embeddings, and opt into sending text to another connected provider when memory extraction hits a rate limit.
- **Memories** shows a dated timeline. Edit your personal profile, review sources, or refute a memory. Undoing a newly remembered detail refutes that revision. The original journal and revision history remain available.

### Step 4 — Install & Launch the Floating Desktop Widget

**macOS / Linux:**
```bash
cd desktop && npm install && cd ..
.venv/bin/mayakeeps-widget
```

**Windows (PowerShell):**
```powershell
cd desktop; npm install; cd ..
.venv\Scripts\mayakeeps-widget.exe
```

The desktop widget automatically attaches to an already-running `mayakeeps-web` server (or starts one in the background and cleans it up on quit). You can also preview the widget UI directly in any browser at **http://127.0.0.1:8765/widget**.

### Step 5 — Build Native Desktop Installers (Optional)

Package the desktop widget as a standalone installer (`.dmg`/`.zip` on macOS, `.exe` on Windows, `.AppImage`/`.deb` on Linux):

```bash
cd desktop
npm install
npm run dist        # builds for your current OS (or dist:mac / dist:win / dist:linux)
```

Installers are written to `desktop/dist/`. GitHub Actions CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) also automatically builds and uploads native installer artifacts (`mayakeeps-widget-macos`, `mayakeeps-widget-windows`, `mayakeeps-widget-linux`) on every passing push to `main`.

---

## Feature Tour

### 1. Cross-Platform Floating Desktop Widget

<table>
  <tr>
    <td width="46%" valign="top">
      <img src="docs/media/widget-preview.png" alt="MayaKeeps Floating Desktop Widget with expressive orb, quick chips, and decluttered chat drawer" />
    </td>
    <td width="54%" valign="top">
      <p><strong>Always-on-top companion for macOS, Windows, and Linux:</strong></p>
      <ul>
        <li><strong>Expressive Floating Maya Orb:</strong> Frameless, transparent, click-through orb with blinking/cursor-tracking eyes, status rings (<code>idle</code>, <code>thinking</code>, <code>speaking</code>, <code>listening</code>), and speech bubbles for replies, due reminders, and morning/evening check-ins.</li>
        <li><strong>Decluttered Header &amp; Quick Chips:</strong> 5 primary controls (<code>✓</code> Tasks &amp; Streaks, <code>⚡</code> Models/Persona/Cost, <code>🎙️</code> Voice, <code>⋯</code> More, <code>—</code> Collapse) plus one-click chips (<code>+ Todo</code>, <code>📋 Clip</code>, <code>Digest</code>, OS Commands, <code>Illustrate</code>).</li>
        <li><strong>Clipboard &amp; Drag-and-Drop:</strong> Click <code>📋</code> (or <code>/clip</code>) to capture clipboard text from any app, or drop PDFs/DOCX/images directly onto the orb or drawer.</li>
        <li><strong>Tray / Menu Bar &amp; Hotkey:</strong> Summon from anywhere with <strong><code>Cmd+Shift+M</code></strong> (macOS) or <strong><code>Ctrl+Shift+M</code></strong> (Windows/Linux); includes <strong>Launch at Login</strong> and <strong>Reset Widget Position</strong>.</li>
      </ul>
    </td>
  </tr>
</table>

**Widget Slash Commands:** `/todo <text>` · `/remind <title> | <when>` · `/clip [prompt]` · `/os [macos|windows|linux]` · `/digest` · `/illustrate` · `/search <query>` · `/help`

---

### 2. Multi-Provider Verification, Account Sign-In & Estimated Costs

<p align="center">
  <img src="docs/media/models-drawer.png" alt="MayaKeeps Settings with Google Gemini connection options" width="100%" />
</p>

- **Test connection** checks access to the selected provider’s model list. Choose chat and memory models in **Settings → Models**.
- **Account Sign-In + API Keys:** Supports ChatGPT OAuth and Google OAuth 2.0 / `gcloud` ADC / Gemini CLI alongside `OPENAI_API_KEY` and `GEMINI_API_KEY`.
- **Rate limits** trigger one retry on the chosen memory provider. Switching to another connected provider requires opt-in under **Memory & privacy**.
- **Estimated Costs & Weekly Budget Guardrails:** Tracks per-model USD cost (marking subscription plans & local models `$0.00`), shows live session cost in the header pill, and alerts when weekly spend approaches or reaches your configured cap.
- **Best Value Presets:** One-click presets pair a flagship chat model with a fast, low-cost extraction & Keepsake model.

---

### 3. Decluttered Web App, OS-Aware `⌘K` Command Palette & Themes

<table>
  <tr>
    <td width="50%">
      <img src="docs/media/palette-preview.png" alt="OS-aware Cmd+K / Ctrl+K Command Palette in MayaKeeps" />
      <br /><sub><strong>Command Palette (<code>⌘K</code> macOS / <code>Ctrl+K</code> Windows &amp; Linux)</strong> — instant jump to tools, OS commands &amp; full search</sub>
    </td>
    <td width="50%">
      <img src="docs/media/hero-chat.png" alt="MayaKeeps Chat in Antigravity theme" />
      <br /><sub><strong>Chat &amp; Streaming</strong> (Antigravity theme + styled code blocks with Copy)</sub>
    </td>
  </tr>
  <tr>
    <td width="50%">
      <img src="docs/media/theme-paper.png" alt="MayaKeeps Paper light theme" />
      <br /><sub><strong>Four Built-In Themes</strong> — Antigravity, Warm, Midnight &amp; Paper</sub>
    </td>
    <td width="50%">
      <img src="docs/media/scrapbook.png" alt="Keepsake Illustrated Scrapbook" />
      <br /><sub><strong>Keepsake Scrapbook</strong> — daily illustrated spreads, die-cut stickers &amp; PNG export</sub>
    </td>
  </tr>
</table>

- **Navigation** keeps chat, search, memories, tasks, journal, scrapbook and settings together. Open **Tools** for the weekly digest, OS commands, usage, backup and session controls.
- **Two Voice Modes:** **OpenAI Realtime Voice ("Dots")** over WebRTC with read-only tools + **$0 Free Push-to-Talk Voice (`🗣️`)** via Web Speech API that works with any provider.
- **OS-Aware Command Suggestions:** Automatically detects macOS (`zsh`), Windows (`PowerShell`), or Linux (`bash`), tailors Maya's system prompt to your OS, and provides categorized OS commands with **Copy** and **Ask Maya** actions.
- **Daily Companion Workflows:** Live Persona Switcher (`maya`, `coach`, `thinking-partner`, `journal-minimal`), Habit Streaks (`🔥 Nd`), 7-Day **Weekly Reflection Digest & Mood Timeline**, unified **Journal / CiteMem / Scrapbook Search**, and **One-Click Local ZIP Backup** (Markdown journals + CiteMem JSON + tasks + Keepsake metadata).

---

### 4. Memory timeline and file import

<p align="center">
  <img src="docs/media/memory-drawer.png" alt="CiteMem Memory Inspector with Upload Files Directly to Memory dropzone, Subject Profiles, and quote-backed memories" width="100%" />
</p>

MayaKeeps separates application state (`mayakeeps.db`) from long-term memory (`mayakeeps_memory.db`, managed by **[CiteMem](https://github.com/madaxx01/citemem)**):

```mermaid
flowchart LR
    U[Chat / Voice / Uploaded Docs] --> DB[(mayakeeps.db<br/>sessions, tasks, attachments)]
    U --> CM[CiteMem Store<br/>mayakeeps_memory.db]
    CM --> EX[Incremental Extractor<br/>verbatim quote check]
    EX --> REV[Versioned Revisions<br/>asserted / verified / refuted]
    REV --> PROF[Derived Subject Profiles<br/>auto-invalidated on change]
    REV --> RET[Lexical or OpenAI Hybrid Retrieval]
    PROF --> PROMPT[Next Turn Prompt +<br/>Memory Inspector UI]
    RET --> PROMPT
    DB --> SB[Keepsake Scrapbook<br/>/scrapbook/]
```

- **Direct File Upload to Memory (`POST /memory/upload`):** Drop or select **PDF, DOCX, TXT, MD, CSV, or JSON** files under **Memories → Memory details and file import** — MayaKeeps parses them in a memory-bounded subprocess, chunks them cleanly, ingests quote-backed sources into CiteMem, and syncs automatically.
- **Verify, Inspect History & Refute:** Click **Verify** to promote asserted facts, **History** to inspect `rev 1 → rev 2 → ...`, or **Forget / Refute** to record a correction and immediately mark dependent Subject Profiles `STALE`.

#### Try the CiteMem Workflow Yourself
1. Chat a couple turns in MayaKeeps (mention your city, a project, or a favorite routine) — or drop a `.txt`/`.md`/`.pdf` note under **Memories → Memory details and file import**.
2. Click **Memories → Sync now**.
3. Expand **History**, click **Verify** to run CiteMem's verification policy, or click **Forget / Refute** to watch the **Subject Profile** flip immediately from `FRESH` to `STALE`.

---

### 5. Keepsake Illustrated Scrapbook (`/scrapbook/`)

<p align="center">
  <img src="docs/media/sticker-calendar.png" alt="Keepsake Sticker Calendar — a full month of illustrated daily journal stickers" width="100%" />
  <br /><sub><strong>Keepsake Sticker Calendar</strong> — watch a whole month of journal entries come alive as daily illustrated stickers</sub>
</p>

<p align="center">
  <img src="docs/media/sticker-drawer.png" alt="Keepsake Sticker &amp; Snapshot Drawer — reusable library of AI-illustrated die-cut gouache stickers" width="100%" />
  <br /><sub><strong>Keepsake Sticker Drawer</strong> — reusable hand-illustrated die-cut sticker collection</sub>
</p>

- **Manage connections** uses the same React provider controls as MayaKeeps. Separate text and image selectors keep journal analysis and illustrations independent.
- **AI settings** displays estimated daily and per-sticker costs and spending totals.

---

### 6. Bidirectional MCP Agent Bridge (`mayakeeps-mcp` & `POST /mcp`)

Connect MayaKeeps with **Claude Desktop**, **Claude Code**, **Cursor**, **VS Code / GitHub Copilot**, **Windsurf**, **Codex**, and external MCP tool servers via the open **Model Context Protocol (MCP)**:

- **Settings → Integrations** controls access. New installations start disabled. Enable the server, expand Cursor, Google Antigravity, Claude Desktop or VS Code and choose permissions. Grant access and merge the copied entry into that client’s MCP configuration. The JSON contains a private token. Replacing or revoking a grant invalidates the old token.
- **Permissions** cover tasks, memories and profile, recent user messages, and adding tasks or notes. Writes also require the server-wide write switch. Pausing the server retains grants. The audit log identifies the client for tool and resource requests.
- **Existing installations** must reconnect any tokenless clients. For manual access set `MAYAKEEPS_CLIENT_TOKEN` on the stdio process or send an HTTP bearer token to `http://127.0.0.1:8765/mcp`. The manual token grants tasks and memories, plus writes when enabled. Recent journal access requires a named grant. Set `MAYAKEEPS_MCP_TOKEN` to override the manual server token. The web token is separate.
- **Control External MCP Servers Safely:** Add any external stdio or HTTP MCP server—or use built-in one-click presets (**Filesystem**, **GitHub**, **Web Fetch**, **Notion**, **Obsidian**)—discover its tools, and let Maya call them through MayaKeeps' approval gate (`needs_approval=True`) with sanitized child environments.

---

## Customizing Maya's Persona

Switch personas live from the top bar in the Web App or the `⚡` panel in the Desktop Widget — no restart required. You can also edit [`persona/maya.md`](persona/maya.md) directly or point `MAYAKEEPS_PERSONA_PATH` at one of the included templates in [`persona/examples/`](persona/examples/):
- [`persona/examples/coach.md`](persona/examples/coach.md) — grounded accountability & habits coach
- [`persona/examples/thinking-partner.md`](persona/examples/thinking-partner.md) — direct intellectual sparring partner
- [`persona/examples/journal-minimal.md`](persona/examples/journal-minimal.md) — quiet, short-reply evening journal

---

## Troubleshooting Desktop Widget (Electron)

If `mayakeeps-widget` reports `Electron failed to install correctly`:

1. **npm blocked postinstall scripts (`allowScripts`):** Newer npm versions may skip Electron's `postinstall` binary download. Run the installer directly:
   ```bash
   cd desktop
   node node_modules/electron/install.js
   ```
2. **Incomplete extraction under newer Node.js versions (e.g. Node 26+ on macOS):** If `install.js` finishes without creating `desktop/node_modules/electron/path.txt` or `Electron Framework.framework`, extract the cached Electron zip with `unzip`:
   ```bash
   cd desktop/node_modules/electron
   rm -rf dist path.txt && mkdir -p dist
   unzip -q "$(find ~/Library/Caches/electron -name 'electron-v*.zip' | head -n 1)" -d dist
   printf 'Electron.app/Contents/MacOS/Electron' > path.txt
   ```

---

## Configuration

All environment variables are optional (see [`.env.example`](.env.example)):

| Variable | Default | Purpose |
|---|---|---|
| `OPENAI_API_KEY` | *(optional)* | Enables OpenAI API chat, Realtime Voice ("Dots"), Scrapbook stickers, and hybrid embeddings |
| `GEMINI_API_KEY` | *(optional)* | Enables Google Gemini provider and Gemini scrapbook illustration |
| `MAYAKEEPS_GOOGLE_OAUTH_CLIENT_ID` | *(optional)* | Google Cloud OAuth 2.0 Desktop Client ID for **Sign in with Google** (or use `gcloud auth application-default login` ADC) |
| `MAYAKEEPS_HOME_LOCATION` | *(unset)* | Default city for `weather_today` (e.g. `"Portland, Oregon"`) |
| `MAYAKEEPS_TIMEZONE` | *(system local)* | Explicit IANA timezone (e.g. `America/Los_Angeles`) |
| `MAYAKEEPS_WEB_TOKEN` | *(unset)* | Shared bearer token required to bind non-loopback (`MAYAKEEPS_HOST=0.0.0.0`) |
| `MAYAKEEPS_SEARXNG_URL` | *(unset)* | Optional self-hosted SearXNG URL (overrides zero-config DuckDuckGo search) |
| `MAYAKEEPS_EMBEDDING_PROVIDER` | `auto` | `auto` (OpenAI if key set, else lexical), `openai`, `ollama`, or `lexical` |
| `MAYAKEEPS_DATA_DIR` | project root | Directory for `mayakeeps.db`, `mayakeeps_memory.db`, and `scrapbook_data/` |
| `MAYAKEEPS_PERSONA_PATH` | `persona/maya.md` | Path to custom persona markdown (switchable live in the UI) |
| `MAYAKEEPS_WIDGET_HOTKEY` | `CommandOrControl+Shift+M` | Global keyboard shortcut to toggle the desktop widget chat drawer |
| `MAYAKEEPS_WIDGET_URL` | `http://127.0.0.1:8765` | Base URL the desktop widget connects to (overrides `MAYAKEEPS_HOST` / `MAYAKEEPS_PORT`) |

### Optional Local LLMs (Ollama / LM Studio)

```bash
pip install -e ".[local-llm]"
```

Select **Local** in the **Settings → Models** panel (optionally set `OLLAMA_HOST` or `MAYAKEEPS_CHAT_OPENAI_URL`).

---

## Security, Privacy & Tests

- **Local-first & offline typography:** All journals, CiteMem memories, Keepsake data, UI fonts (`Spectral`, `Instrument Sans`, `Caveat`, `Fraunces`, `Lora`, `Plus Jakarta Sans`), and full-color emojis (`Noto Color Emoji`) are bundled and served locally — zero external font requests.
- **Hardened networking & Electron shell:** Loopback-only binding unless `MAYAKEEPS_WEB_TOKEN` is set; loopback-only Keepsake CORS; baseline HTTP security headers (`nosniff`, `SAMEORIGIN`, `no-referrer`); GZip compression; Electron `sandbox: true`, `contextIsolation: true`, `will-navigate` lock, and origin-scoped microphone permissions. See [SECURITY.md](SECURITY.md).
- **Credential security:** UI-saved tokens/keys use Windows DPAPI on Windows and `0o600` per-user files on macOS/Linux, and are never exported in ZIP backups.
- **Run the test suite**
  ```bash
  pip install -e ".[dev]"
  pytest -v
  ```

## Credits

Floating desktop widget, live persona switcher, Google OAuth/ADC/CLI connection, and bidirectional MCP Agent Bridge originally built by [@W1zord](https://github.com/W1zord) in [W1zord/mayakeeps](https://github.com/W1zord/mayakeeps).

## License

Apache-2.0 — see [LICENSE](LICENSE). Built to showcase **[CiteMem](https://github.com/madaxx01/citemem)**.
