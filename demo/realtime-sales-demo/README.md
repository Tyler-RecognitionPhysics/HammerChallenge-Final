# Hammer Realtime voice sales demo

One-page (no scroll) voice assistant using **OpenAI `gpt-realtime-2`** (WebRTC in the browser via [`@openai/agents`](https://openai.github.io/openai-agents-js/guides/voice-agents/quickstart)) and **wiki + Hammer markdown–grounded** `search_wiki` tool calls to your FastAPI backend.

## Prerequisites

- **Python 3.10+** with `pip`
- **Node 18+** and `npm`
- **This repo’s `wiki/` tree** (allowlisted files used by `server/wiki_retrieval.py`)
- **`raw/hammer-data/**/*.md`** when present (same retriever; optional via env)
- **OpenAI API key** with Realtime access, set on the machine running the API:

```powershell
$env:OPENAI_API_KEY = "sk-..."
```

## Run (development — two terminals)

**Terminal A — API (port 8780):**

```powershell
cd demo\realtime-sales-demo\server
py -3 -m pip install -r requirements.txt
py -3 -m uvicorn app:app --host 127.0.0.1 --port 8780 --reload --reload-include .env
```

**Terminal B — Vite (port 5173, proxies `/api` → 8780):**

```powershell
cd demo\realtime-sales-demo\web
npm install
npm run dev
```

Open **http://127.0.0.1:5173** in Chrome or Edge. Allow microphone access, then **Start call**.

## Run (single server after build)

```powershell
cd demo\realtime-sales-demo\web
npm run build
cd ..\server
py -3 -m uvicorn app:app --host 127.0.0.1 --port 8780
```

Then open **http://127.0.0.1:8780/** (API serves the Vite `dist/` folder).

## Environment variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `OPENAI_API_KEY` | (required) | Mint ephemeral client secrets |
| `REALTIME_SALES_MODEL` | `gpt-realtime-2` | Realtime model id |
| `REALTIME_SALES_WIKI_DIR` | `<repo>/wiki` | Wiki root for BM25 retrieval |
| `REALTIME_SALES_INCLUDE_HAMMER_RAW` | `1` | Set `0` to index wiki only (skip `raw/hammer-data/`) |
| `REALTIME_SALES_HAMMER_RAW_DIR` | `<repo>/raw/hammer-data` | Override path to the Hammer markdown tree |
| `REALTIME_SALES_CORS_ORIGINS` | `http://127.0.0.1:5173,...` | CORS for dev |
| `REALTIME_SALES_TOP_K` | `8` | Grounded chunks returned to the tool (max 12) |
| `REALTIME_SALES_KB_DB` | `<repo>/knowledge/data/company_kb.sqlite` | SQLite FTS index used by retrieval |

## Voice vs Platform playground (`gpt-realtime-2`)

OpenAI does **not** guarantee identical spoken output between your browser session and the **Platform playground**, even on the same model id. Perceived voice quality depends on the selected **voice** preset, **`audio.output.speed`**, **semantic VAD** timing, **instructions / persona** (sales prompting changes rhythm and phrasing), and **playback hardware** (Bluetooth vs wired, laptop speakers, and so on).

**Getting audibly closer:** use the **exact** playground voice name in `VITE_REALTIME_VOICE`, keep **`VITE_REALTIME_VOICE_SPEED=1`** as a baseline (raise slightly only if you hear awkward gaps), judge on **wired headphones** when possible, and use **`VITE_REALTIME_PLAYGROUND_PARITY`** (below) to A/B a neutral assistant prompt vs the full Hammer sales instructions.

### Recommended web `.env` (parity baseline)

Create `demo/realtime-sales-demo/web/.env`:

```bash
# Match the playground voice string exactly (e.g. verse).
VITE_REALTIME_VOICE=verse
# Playground-like pacing baseline (~1.0).
VITE_REALTIME_VOICE_SPEED=1
# 1 / true / yes = minimal prompt + softer VAD + no wiki tools (see table).
VITE_REALTIME_PLAYGROUND_PARITY=0
```

### Web client (`Vite`) variables

| Variable | Default | Purpose |
|----------|---------|---------|
| `VITE_REALTIME_VOICE` | `verse` | `audio.output.voice` |
| `VITE_REALTIME_VOICE_SPEED` | `1` | `audio.output.speed` (supports roughly `0.25`–`2`) |
| `VITE_REALTIME_PLAYGROUND_PARITY` | (unset / falsy) | When truthy: neutral minimal instructions, `semantic_vad` **eagerness `medium`**, omit `reasoning.effort`, empty tools (no `search_wiki`) — isolates persona/tool cadence vs production Hammer prompting |
| `VITE_SIGN_IN_URL` | Hammer dashboard URL | Sign-in destination link |

### Agents SDK version

The web client uses **`@openai/agents` ^0.11.x** (requires **`zod` ^4** as a peer dependency). Upgrading from older 0.2.x lines aligns with current Realtime session tooling in the SDK; see [openai-agents-js releases](https://github.com/openai/openai-agents-js/releases) for incremental fixes affecting realtime or audio.

## HTTPS note

Browsers require a **secure context** for microphone access. `localhost` / `127.0.0.1` work over HTTP; public deploys should use **HTTPS**.

## Deploy on Vercel (frontend + voice API)

Repo-root `vercel.json` deploys:

- **Static UI** — Vite build from `demo/realtime-sales-demo/web/` → `dist/`
- **Voice / chat API** — Python serverless `api/index.py` (FastAPI via Mangum) for `/api/*`

**Vercel project settings**

1. Import the GitHub repo.
2. **Root Directory:** leave **empty** (must include repo-root `api/` and `vercel.json`). Do **not** set Root Directory to `web/` only — the API will not deploy.
3. Clear any **Output Directory** override in Settings.
4. **Environment variables** (Project → Settings → Environment Variables):

| Variable | Required | Notes |
|----------|----------|--------|
| `OPENAI_API_KEY` | **Yes** | Realtime session + chat. Without it, **Start call** fails with HTTP 503. |
| `REALTIME_SALES_CORS_ORIGINS` | Optional | Extra origins (comma-separated). Vercel preview/production URLs are added automatically. |

   From a machine with `server/.env` and a [Vercel token](https://vercel.com/account/tokens):

   ```powershell
   $env:VERCEL_TOKEN = "..."
   .\scripts\push-openai-key-to-vercel.ps1 -ProjectName sellmeapen
   ```

5. **Redeploy** after env changes (required — env vars are not applied to old deployments).

**Build log check:** `vite build` + Python `api/index.py` bundled. Open `https://<your-deployment>/api/health` — should show `"ok": true` and **`"openai_configured": true`**.

**Start call** uses `POST /api/realtime/session` on the same host (no separate API URL in the browser).

**Limits:** Serverless cold starts can add a few seconds before the first wiki search; learning pipeline is disabled on Vercel (`HAMMER_LEARNING_ENABLED=0`).
