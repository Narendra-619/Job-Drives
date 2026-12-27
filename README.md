# Personal Job & Recruitment Drive Monitor (India — 2027 Batch)

A lightweight, free-to-run Python AI agent built with **LangGraph**, **Gemini (free tier)**, **Pydantic**, **JSON storage**, **Telegram alerts**, **GitHub Pages**, and **GitHub Actions** (every 6 hours).

## Features

- **Part 1 — Job Monitor** (`src/collectors/jobs.py`, `scripts/verify_companies.py`)
  - Reads companies from `companies.csv` (High priority first).
  - Probes live public ATS APIs only: **Greenhouse, Lever, Ashby, SmartRecruiters** (plus Workday support). Never guesses endpoints — unconfirmed companies are logged in `data/unconfirmed_companies.json`.
  - No LinkedIn or Naukri scraping.
  - Deterministic code filters drop senior roles and duplicates, keeping fresher/intern India tech roles (SDE, Software Engineer, Full Stack, MERN, DevOps, Cloud).
- **Part 2 — Drive & News Tracker** (`src/collectors/drives_news.py`, `src/verifier.py`)
  - Monitors official fresher pages, Google News RSS, and public placement news RSS feeds (starting with TCS, Infosys, Wipro, Cognizant, Accenture).
  - Captures drive announcements, registration open/close, test dates, admit cards, results, delays/changes.
  - Extracts structured data via Gemini + Pydantic: company, drive name, event type, dates, eligible batch, eligibility, apply link, sources.
  - Labels each drive **`Official`**, **`Reported`**, or **`Expected`** (never invents or estimates dates; vague wording is preserved verbatim).
  - Merges duplicate drives across sources, detects added/changed dates on rechecks, and flags any wording mentioning payment/fees.
- **LangGraph Flow** (`src/graph.py`): `collect → filter → parse_llm → verify → save → alert`
- **Telegram Alerts** (`src/telegram_notifier.py`)
  - Instant alerts for new matching jobs, new drives, and changed dates.
  - Reminders **7, 3, and 1 days** before confirmed exact dates.
  - Daily summary with optional dashboard link.
  - Deduplication persisted in `data/alerts_sent.json` so the same alert is never sent twice.
- **Dashboard** (`dashboard/index.html`)
  - Static page for GitHub Pages with tabs for **Drives**, **Jobs**, **Upcoming Timeline**, **News**, and **Unconfirmed Companies**.
  - Search, company filter, trust-label filter, hide-applied toggle, hide-payment-flagged toggle.
  - **"Applied" checkbox** saved in browser `localStorage`.

## Local Setup

1. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```
2. **Configure `.env`** (copy `.env.example` if needed)
   ```env
   API_KEY=your_gemini_api_key
   GEMINI_MODEL=gemini-3.5-flash-lite
   GEMINI_MAX_CALLS_PER_RUN=15
   TARGET_BATCH=2027
   TELEGRAM_BOT_TOKEN=
   TELEGRAM_CHAT_ID=
   TELEGRAM_DRY_RUN=true
   DASHBOARD_URL=https://YOUR_USERNAME.github.io/YOUR_REPO/
   ```
   > Both `API_KEY` and `GEMINI_API_KEY` are supported.
3. **Run Stage 1 — Drive & News Tracker (5 companies)**
   ```bash
   python scripts/run_agent.py --mode drives --companies "TCS,Infosys,Wipro,Cognizant,Accenture"
   ```
4. **Verify High-priority company ATS APIs**
   ```bash
   python scripts/verify_companies.py
   ```
5. **Run Full Agent (drives + jobs + alerts)**
   ```bash
   python scripts/run_agent.py --mode all
   ```
6. **Test Telegram Summary (dry-run or live)**
   ```bash
   python scripts/run_agent.py --mode test-telegram
   ```
7. **View Dashboard Locally**
   Serve the repo root with a simple local HTTP server:
   ```bash
   python -m http.server 8000
   ```
   Then open `http://localhost:8000/dashboard/index.html`.

## Setting Up Telegram Alerts

1. Open Telegram and message **`@BotFather`** → send `/newbot` → copy the **Bot Token**.
2. Start a chat with your new bot and send any message (e.g., `hi`).
3. Get your **Chat ID** from `@userinfobot` or by visiting `https://api.telegram.org/bot<TOKEN>/getUpdates`.
4. Add `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` to your local `.env` (with `TELEGRAM_DRY_RUN=false`) or to GitHub Secrets.

## GitHub Actions & GitHub Pages Setup

1. Push this repo to GitHub (**do not commit `.env`** — it is gitignored).
2. Go to **Settings → Secrets and variables → Actions**:
   - **Secrets**:
     - `GEMINI_API_KEY` — your Gemini API key
     - `TELEGRAM_BOT_TOKEN` — your Telegram bot token
     - `TELEGRAM_CHAT_ID` — your Telegram chat ID
   - **Variables** (optional):
     - `GEMINI_MODEL` (default: `gemini-3.5-flash-lite`)
     - `GEMINI_MAX_CALLS_PER_RUN` (default: `15`)
     - `TARGET_BATCH` (default: `2027`)
     - `DASHBOARD_URL` — e.g. `https://<username>.github.io/<repo>/`
3. Enable **GitHub Pages**: **Settings → Pages → Build and deployment → Deploy from branch (`main`, `/ (root)`)**.
4. The workflow `.github/workflows/monitor.yml` runs automatically **every 6 hours** (and can be triggered manually from the **Actions** tab). It commits updated `data/*.json` files back to the repo so both the dashboard and deduplication log stay in sync.
