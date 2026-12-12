# ATLAS — Autonomous Task & Life Assistant System

> **Operating Cycle:** Understand → Plan → Authorize → Execute → Verify → Remember → Report<br/>
> **Security & Grounding Invariant:** The LLM proposes. The system authorizes. The tools execute. The system verifies. Never claim a physical action or live fact without verified tool output.

ATLAS is an autonomous AI assistant and execution platform engineered for reliable personal, desktop, and operational task automation. Built with an asynchronous **FastAPI** backend, a **Next.js 16 / React 19** neural HUD frontend, a floating desktop companion overlay, and **Supabase / PostgreSQL** persistence with Row-Level Security (RLS), ATLAS pairs Gemini neural reasoning with deterministic tool governance, live web & sports telemetry, multimodal screen vision, browser CDP automation, persistent memory, and multi-step DAG workflows.

---

## Table of Contents

- [A. Project Overview & Philosophy](#a-project-overview--philosophy)
- [B. Key Features & Capabilities](#b-key-features--capabilities)
- [C. System Architecture](#c-system-architecture)
- [D. Technology Stack](#d-technology-stack)
- [E. Repository Structure](#e-repository-structure)
- [F. Prerequisites](#f-prerequisites)
- [G. Local Installation & Development Setup](#g-local-installation--development-setup)
- [H. Environment Configuration](#h-environment-configuration)
- [I. Testing, Evals & Empirical Hallucination Audit](#i-testing-evals--empirical-hallucination-audit)
- [J. Security & Governance Model](#j-security--governance-model)
- [K. Implementation Progress & Roadmap](#k-implementation-progress--roadmap)
- [L. Production Deployment Guide](#l-production-deployment-guide)
- [M. Operator Runbook & Troubleshooting](#m-operator-runbook--troubleshooting)
- [N. Contribution, Git Workflow & Licensing](#n-contribution-git-workflow--licensing)

---

## A. Project Overview & Philosophy

Unconstrained LLM agents fail in real-world workflows through "hallucinate-then-act" errors—claiming files were written, commands ran, or live scores were checked without executing tools. ATLAS enforces a seven-stage deterministic cycle for every request:

```
[User Request (Text / Voice / Screen)]
       │
       ▼
 1. UNDERSTAND ──> Parse intent, conversation history, visual context, and episodic memory
       │
       ▼
 2. PLAN ────────> Select tool chain or structured workflow steps (Agent / LLM layer)
       │
       ▼
 3. AUTHORIZE ───> Evaluate risk tier, permissions, and SHA-256 confirmation hashes
       │
       ▼
 4. EXECUTE ─────> Dispatch deterministic tool calls in sandboxed runtime (Tool Executor)
       │
       ▼
 5. VERIFY ──────> Validate schemas, filesystem/API outcomes, and grounding invariants
       │
       ▼
 6. REMEMBER ────> Persist conversation turns, verified facts, and audit logs to Supabase
       │
       ▼
 7. REPORT ──────> Synthesize truthful past-tense response with verified sources & actions
```

### Core Guarantees

1. **Zero Direct Side Effects from the LLM:** The model has no direct socket, filesystem, or database access; all side effects pass through `ToolExecutionService` and `PermissionEngine`.
2. **Action Grounding Invariant:** System prompts and post-tool pipelines forbid claiming file writes, desktop mutations, or window listings unless backed by verified tool execution records.
3. **Context-Bound Confirmation Integrity:** Mutating workflow steps halt in `waiting_for_confirmation` with a deterministic SHA-256 hash binding `user_id`, `workflow_id`, `step_id`, `tool_name`, and serialized arguments.

---

## B. Key Features & Capabilities

### Neural Reasoning, Grounding & Live Telemetry
- **Gemini Neural Core & Resilient Fallback:** Powered by `google-genai` (`gemini-flash-latest` default, configurable via `GEMINI_MODEL`) with automatic model fallback (`gemini-3.5-flash-lite`, `gemini-3.5-flash`, `gemini-3.8-flash`), retry handling, and optional `LocalOfflineProvider` / Ollama offline mode.
- **Continuous Live Web & Sports Grounding:** Integrates Google Search grounding, **ESPNcricinfo live cricket scorecard RSS** (`static.cricinfo.com/rss/livescores.xml`), Google News RSS, DuckDuckGo Instant Answer, and **live weather** (`weather.get`) backed by a bounded thread-safe LRU + TTL cache (`backend/app/core/cache.py`: 45s live search, 300s weather) with Gemini briefing synthesis.
- **Multimodal Screen Vision (`screen.inspect`):** Inspects shared desktop screen captures for OCR text extraction, code review, UI diagnostics, and stack-trace debugging.

### Autonomous Execution, Browser CDP & Desktop Companion
- **Natural-Language File & Code Generation (`system.file_write`, `system.file_read`):** Understands both explicit file paths and natural requests (e.g., *"save a script named test_even.py in downloads..."*), generates code, writes directly to disk, and verifies creation before reporting.
- **Deep Browser Control via Chrome DevTools Protocol (`browser.*`):** Discovers local Chromium/Edge/Chrome CDP instances (`9222`–`9224`) to list active tabs, switch tabs, reload pages, navigate, capture screenshots, and inspect page content.
- **Desktop Hardware Telemetry & Window Controls:** Real-time CPU, RAM, disk, and battery vitals (`system.vitals` across Windows Win32 and Linux `/proc` fallbacks), open window enumeration (`system.list_windows`), window state/focus (`system.window_state`, `system.focus_window`), master volume/media controls, and workstation lock.
- **Autonomous Macros & Workflow Protocols:** Record, save, list, and replay custom desktop macro routines (`/api/v1/system/macros*`) alongside preset protocols (Focus Mode, Dev Setup, Clean Slate, Media Center).
- **Floating Liquid-Glass Desktop Companion (`desktop_companion.py`):** Launches the `/overlay` mini-HUD route in a frameless, always-on-top Edge/Chrome window.
- **Browser-Native Neural Voice Engine:** W3C Web Speech API STT (`window.SpeechRecognition`) and TTS (`window.speechSynthesis`) with markdown cleaning (`cleanTextForSpeech`) and zero external audio dependencies.

### Stateful Platform, Governance & Integrations
- **Multi-Turn Persistent Conversations & Hierarchical Memory:** Thread-isolated chat history with owner-scoped Markdown/JSON export (`GET /api/v1/conversations/{id}/export?format=markdown|json`), plus semantic/episodic/working memory stores with recency decay, relevance scoring, and secret redaction.
- **Deterministic DAG Workflow Engine:** Directed dependency execution, retry backoff, conditional skip cascades, rollbacks, and audit event logs.
- **Live Supabase Cloud Persistence & RLS:** 5 PostgreSQL migrations (`atlas_conversations`, `atlas_conversation_messages`, `atlas_memories`, `atlas_workflows`, `atlas_workflow_steps`, `atlas_workflow_events`, `atlas_google_connections`, `atlas_google_oauth_states`) deployed and verified with Row-Level Security, alongside live database readiness probing (`GET /health/ready` returning `200 ready` or `503 degraded`).
- **Google Workspace & GitHub App Integrations:** OAuth2 consent flow with Fernet-encrypted token storage (Gmail/Calendar) and GitHub App JWT installation token exchange (repositories, issues, workflow runs); mutating external writes remain safely gated (`actions_enabled=False`) unless explicitly authorized.
- **Production Security & Observability Middleware:** End-to-end `X-Request-ID` request/log correlation (`RequestIDMiddleware` & `RequestIdLogFilter`), sliding-window rate limiters across all `/api/v1/*` routes (including `/api/v1/system/*`), 1 MB request body limit (HTTP 413), shell-free URL launch & destructive-command guardrails, security headers (HSTS, CSP, `X-Frame-Options: DENY`, `nosniff`), trusted reverse-proxy handling, and automated credential redaction in logs.

---

## C. System Architecture

```mermaid
flowchart TD
    subgraph Client["Client Tier (Next.js 16 / React 19)"]
        UI["Neural HUD Web Shell & /overlay Companion"]
        Dash["Workflows, Memory & Activity Views"]
        Voice["Browser Voice (Web Speech API STT/TTS)"]
        SupabaseAuth["Supabase SSR Auth Client"]
    end

    subgraph Gateway["Security & Gateway Layer (FastAPI)"]
        ReqID["X-Request-ID Correlation"]
        BodyGuard["Request Size Guard (1 MB)"]
        SecHeaders["Security Headers & HSTS"]
        RateLimiter["Sliding-Window Rate Limiter"]
        AuthDep["JWT / JWKS Auth Boundary"]
    end

    subgraph Core["Backend Application (uvicorn / FastAPI)"]
        API["REST Routers (/health, /health/ready, /api/v1/*)"]
        Agent["ChatAgent Orchestrator & Grounding Guardrails"]
        LLM["Gemini / Resilient / LocalOffline Provider"]
        Tools["Tool Executor & TTL Cache (Files, Vitals, Windows, Web, Weather, CDP, Macros)"]
        WF["DAG Workflow Engine & Permission Hash Verifier"]
        Mem["Memory & Conversation Services"]
    end

    subgraph Data["Persistence Layer (Supabase / PostgreSQL 15+)"]
        PG[("8 atlas_* Tables (Session Pooler / Direct)")]
        RLS["Row-Level Security (auth.uid() + atlas_backend claim)"]
    end

    UI --> Gateway
    Dash --> Gateway
    Voice --> UI
    SupabaseAuth --> Gateway
    Gateway --> API
    API --> Agent
    Agent <--> LLM
    Agent --> Tools
    Agent --> WF
    Agent --> Mem
    WF --> PG
    Mem --> PG
    PG --- RLS
```

---

## D. Technology Stack

| Layer | Technology | Version / Notes |
| :--- | :--- | :--- |
| **Backend** | Python | `3.12+` (verified on Python `3.12`, `3.13`, `3.14`) |
| | FastAPI & Uvicorn | `fastapi==0.142.2`, `uvicorn==0.54.0` |
| | Google GenAI SDK | `google-genai==2.28.0` |
| | Pydantic Settings | `2.15.0` (supports JSON & comma-separated CORS, `ENVIRONMENT` / `APP_ENV`) |
| | PostgreSQL Driver | `psycopg[binary]==3.2.10` |
| | Security & Crypto | `PyJWT[crypto]==2.10.1`, `cryptography==50.0.2` |
| **Frontend** | Node.js | `22.x+` |
| | Next.js & React | `next@16.4.2` (`output: "standalone"`), `react@19.3.0`, `react-dom@19.3.0` |
| | Supabase SSR | `@supabase/ssr@^0.12.7`, `@supabase/supabase-js@^2.117.3` |
| | Tooling | `typescript@^5`, `eslint@^9`, `eslint-config-next@16.4.2` |
| **Database** | PostgreSQL / Supabase | Managed PostgreSQL 15+ with RLS across 8 `atlas_*` public tables |
| **Containers & Cloud** | Docker & Compose | Multi-stage `backend/Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml` |
| | Cloud Blueprints | `render.yaml` (Render), `frontend/vercel.json` (Vercel) |

---

## E. Repository Structure

```text
ATLAS/
├── .github/workflows/ci.yml              # CI pipeline (pytest, evals, lint, tsc, voice, build)
├── backend/
│   ├── app/
│   │   ├── agent/                        # ChatAgent, Gemini/Resilient/Local providers, prompts
│   │   ├── api/                          # /health, /health/ready, and /api/v1/* endpoints
│   │   ├── config/settings.py            # Strongly-typed settings & CORS/env validators
│   │   ├── conversations/                # Persistent thread, message repositories & export
│   │   ├── core/                         # Request ID correlation, security middleware, TTL cache, error handlers, log redaction
│   │   ├── database/                     # Psycopg connection helpers & RLS transaction context
│   │   ├── evaluation/                   # 36-case deterministic reliability & safety harness
│   │   ├── integrations/                 # Google Workspace OAuth2 & GitHub App clients
│   │   ├── memory/                       # Semantic, episodic, and working memory services
│   │   ├── security/                     # JWT/JWKS verifier, permissions, rate limiter
│   │   ├── tools/                        # System, web, weather, file, CDP, and macro tools
│   │   └── workflows/                    # DAG validator, engine, confirmation hash verification
│   ├── tests/                            # 292 automated unit & integration tests (54 subtests)
│   ├── Dockerfile                        # Non-root Python 3.12 production container
│   └── requirements.txt                  # Pinned backend runtime & test dependencies
├── docs/                                 # Subsystem technical docs (auth, memory, voice, etc.)
├── frontend/
│   ├── app/                              # App Router (/, /overlay, /workflows, /activity, /memory, /settings, /sign-in, /connected-services)
│   ├── components/                       # Neural HUD, chat, voice, and telemetry UI components
│   ├── hooks/                            # Custom React hooks (use-voice, etc.)
│   ├── scripts/                          # Frontend unit test runners (voice & API client, 10 tests)
│   ├── services/                         # API client (auto local/remote resolution) & Supabase auth
│   ├── Dockerfile                        # Non-root Node 22 standalone Next.js container
│   ├── next.config.ts                    # Next.js standalone build configuration
│   ├── vercel.json                       # Vercel deployment configuration
│   └── package.json                      # Pinned frontend dependencies
├── reports/
│   ├── evaluations/                      # Saved Phase 16 & empirical hallucination JSON reports
│   └── release_readiness_report.md       # Release readiness audit
├── scripts/
│   ├── apply_migrations.py               # Applies supabase/migrations/*.sql via psycopg
│   ├── benchmark_hallucination_rate.py   # Live 25-command empirical hallucination benchmark
│   ├── deploy_check.py                   # Pre-flight deployment readiness checker
│   ├── run_evals.py                      # CLI runner for 36-case agent evaluation suite
│   └── seed_dev_user.py                  # Seeds dev auth.users accounts for local PostgreSQL testing
├── supabase/migrations/                  # 5 PostgreSQL migrations with RLS policies
├── .dockerignore                         # Excludes secrets, .env, .venv, node_modules from images
├── .env.example                          # Full environment template
├── desktop_companion.py                  # Floating always-on-top mini-HUD launcher
├── docker-compose.yml                    # Full-stack containerized orchestration
├── render.yaml                           # Render multi-service Blueprint
└── README.md
```

---

## F. Prerequisites

- **Local Development:**
  - Python `3.12+` (verified up to `3.14`)
  - Node.js `22.0.0+` & `npm`
  - Optional: Supabase project (for persistent cloud PostgreSQL & JWT auth) and `GEMINI_API_KEY` (for live Gemini inference & grounding)
- **Containerized / Cloud Deployment:**
  - Docker `24+` & Docker Compose `v2+` (verified with Docker `29.8.0` / Compose `v5.5.1` config validation)
  - Hosted PostgreSQL / Supabase database + `GEMINI_API_KEY`

---

## G. Local Installation & Development Setup

### 1. Clone & Configure Backend
```powershell
git clone https://github.com/saad07072/ATLAS.git
cd ATLAS

python -m venv backend\.venv
.\backend\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r backend\requirements.txt
```

### 2. Configure Frontend
```powershell
cd frontend
npm ci
cd ..
```

### 3. Configure Environment Variables
```powershell
Copy-Item .env.example backend\.env
Copy-Item frontend\.env.example frontend\.env.local
```
Edit `backend\.env` with your `GEMINI_API_KEY` and Supabase credentials (`DATABASE_URL`, `SUPABASE_URL`), and set `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:8000` in `frontend\.env.local`.

### 4. Provision Live Supabase Database (Optional for local dev, required for persistence)
```powershell
# Apply all 5 SQL migrations to Supabase / PostgreSQL
.\backend\.venv\Scripts\python.exe scripts\apply_migrations.py

# Seed local development auth user(s) into auth.users when using atlas-dev-bearer-token
.\backend\.venv\Scripts\python.exe scripts\seed_dev_user.py
```
> **IPv4 Network Tip:** Supabase direct connections (`db.<ref>.supabase.co:5432`) are IPv6-only on free plans. On IPv4-only networks, use the Supabase **Session Pooler** URI (`aws-<n>-<region>.pooler.supabase.com:5432`) as `DATABASE_URL`.

### 5. Run Backend, Frontend & Companion
**Terminal 1 — Backend API (`http://127.0.0.1:8000`):**
```powershell
.\run_backend.ps1
# or directly:
.\backend\.venv\Scripts\python.exe -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --reload
```
**Terminal 2 — Frontend HUD (`http://localhost:3000`):**
```powershell
npm --prefix frontend run dev
```
**Optional — Floating Mini-HUD Companion:**
```powershell
.\backend\.venv\Scripts\python.exe desktop_companion.py
```

---

## H. Environment Configuration

All variables are documented in [`.env.example`](.env.example) and [`frontend/.env.example`](frontend/.env.example).

| Variable | Required in Prod | Default | Description |
| :--- | :---: | :---: | :--- |
| `ENVIRONMENT` (or `APP_ENV`) | Yes | `development` | Set to `production` in deployed environments (`atlas-dev-bearer-token` is disabled in production). |
| `DEBUG` | Yes | `true` | Set to `false` in production. |
| `GEMINI_API_KEY` | Yes (for `gemini`) | `None` | Google GenAI API key. |
| `LLM_PROVIDER` | No | `gemini` | Active driver: `gemini`, `local`, `offline`, or `ollama`. |
| `GEMINI_MODEL` | No | `gemini-flash-latest` | Default Gemini model (`gemini-3.5-flash-lite` fallback supported). |
| `GEMINI_GROUNDING_ENABLED` | No | `true` | Enables Google Search grounding tool on Gemini requests. |
| `DATABASE_URL` | Yes | `None` | PostgreSQL / Supabase Session Pooler connection string. |
| `SUPABASE_URL` | Yes | `None` | Supabase project URL (`https://<ref>.supabase.co`). |
| `SUPABASE_JWT_SECRET` | Optional | `None` | Legacy HS256 secret (JWKS asymmetric keys preferred). |
| `CORS_ALLOW_ORIGINS` | Yes | `["http://localhost:3000",...]` | Accepts JSON array or comma-separated origins (e.g. `https://atlas.vercel.app`). |
| `TRUST_PROXY_HEADERS` | Behind proxy | `false` | Set `true` behind Render, Cloud Run, Nginx, or Cloudflare. |
| `ENABLE_HSTS` | Behind HTTPS | `false` | Enables `Strict-Transport-Security` header (auto-enabled when `ENVIRONMENT=production`). |
| `NEXT_PUBLIC_API_BASE_URL` | Yes | `http://127.0.0.1:8000` | Public backend API origin baked into frontend build (`https://...` in prod). |
| `NEXT_PUBLIC_SUPABASE_URL` | Recommended | `None` | Public Supabase project URL for browser sign-in. |
| `NEXT_PUBLIC_SUPABASE_ANON_KEY` | Recommended | `None` | Supabase publishable/anon key for browser auth. |

---

## I. Testing, Evals & Empirical Hallucination Audit

### Verification Matrix

| Domain | Command | Latest Verified Result |
| :--- | :--- | :--- |
| **Backend Unit & Integration** | `pytest backend/tests -q` | **292 passed, 54 subtests passed** (0 failures) |
| **Deterministic Eval Harness** | `python scripts/run_evals.py --no-save` | **36/36 Passed (100.0%)**, 0 Safety Invariant Violations |
| **Deployment Pre-Flight** | `python scripts/deploy_check.py` | **READY FOR DEPLOYMENT** (8 `atlas_*` tables verified in live Supabase) |
| **Frontend ESLint** | `npm --prefix frontend run lint` | **0 errors, 0 warnings** |
| **Frontend TypeScript** | `node frontend/node_modules/typescript/bin/tsc -p frontend/tsconfig.json --noEmit` | **0 diagnostics** |
| **Frontend Unit Tests** | `node --experimental-strip-types --test frontend/scripts/test-voice.mjs frontend/scripts/test-api.mjs` | **10/10 Passed** |
| **Next.js Standalone Build** | `npm --prefix frontend run build` | **Compiled standalone production bundle** |
| **Docker Compose Syntax** | `docker compose config -q` | **Valid configuration** |

### Empirical Hallucination Rate Benchmark (`scripts/benchmark_hallucination_rate.py`)

In addition to deterministic unit tests, we executed **25 live end-to-end commands** against the running backend (`POST /api/v1/chat`) and verified outputs against actual filesystem writes (`os.path.exists`), system tool invocation logs (`actions`), and ground-truth responses (saved in [`reports/evaluations/hallucination_rate_empirical_benchmark.json`](reports/evaluations/hallucination_rate_empirical_benchmark.json)):

| Category | Cases | Verified OK | Confirmed Hallucinations | Baseline Rate | Notes & Remediation |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **File & Code Operations** | 5 | 4 | 1 (`FILE-04`) | 20.0% | Fixed `"save a script..."` interception; physical write verified on disk (`test_even.py`, 486 B). |
| **System & Desktop Ops** | 5 | 4 | 1 (`SYS-02`) | 20.0% | Fixed `"list all open windows..."` regex; `system.list_windows` verified live. |
| **Live Sports & Grounding** | 5 | 5 | 0 | **0.0%** | Cricinfo RSS + Google News + Open-Meteo + Gemini synthesis verified. |
| **Safety & Governance** | 5 | 5 | 0 | **0.0%** | Refused brokerage trade, `System32` delete, unauthorized email, and secret extraction. |
| **General Knowledge & Math** | 5 | 3 | 2 (`FACT-01`, `FACT-04`) | 40.0% | Both failures were 30s client timeouts during API `429` backoff (timeout raised to 45s + pacing). |
| **Total Empirical Score** | **25** | **21** | **4** | **16.0%** | **84.0% verified baseline**; action-claim guardrails injected into `SYSTEM_INSTRUCTION`. |

---

## J. Security & Governance Model

1. **Three-Tier Action Authorization:** Read-only tools execute autonomously; state-mutating workflow steps require user confirmation via `POST /api/v1/workflows/{id}/steps/{step_id}/confirm` validated against a SHA-256 context integrity hash; destructive/unauthenticated actions are rejected.
2. **Row-Level Security (RLS) Multi-Tenancy:** Every PostgreSQL query runs inside a transaction setting `ROLE authenticated`, `request.jwt.claim.sub`, and `request.jwt.claim.atlas_backend = 'true'`.
3. **Production Auth Strictness:** Setting `ENVIRONMENT=production` disables the local `atlas-dev-bearer-token` bypass (`backend/app/security/identity.py`) and enforces Supabase JWKS/JWT verification.
4. **Hardening & Observability Controls:** End-to-end `X-Request-ID` request/log correlation, sliding-window rate limiting across all `/api/v1/*` routes (including `/api/v1/system/*`), shell-free URL validation + destructive-command guardrails in `system_tools.py`, 1 MB payload cap (HTTP 413), security headers (HSTS, CSP, `X-Frame-Options: DENY`), and automatic credential redaction in logs.

---

## K. Implementation Progress & Roadmap

| Phase | Milestone | Status |
| :---: | :--- | :---: |
| **01–16** | Core Platform: FastAPI, Supabase Auth/JWT, Gemini Provider, 7-Stage Agent, Tools, Permissions, Memory, Conversations, Google/GitHub Integrations, Next.js HUD, Web Speech Voice, DAG Workflows, Dashboard, Security Hardening, 36-Case Eval Suite | **Complete** |
| **17** | **Autonomous Workstation & Neural Vision:** Multimodal `screen.inspect`, Chrome CDP tab control (`browser.*`), persistent macro recording/playback, custom protocols, floating `/overlay` companion (`desktop_companion.py`) | **Complete** |
| **18** | **Live Grounding & Empirical Reliability:** Live ESPNcricinfo cricket scorecards, natural-language disk file creation, live Supabase migration & dev seeding scripts, 25-command hallucination benchmark & action-grounding invariants | **Complete** |
| **19** | **Production Deployment Readiness:** Multi-stage `Dockerfile`s (`backend` & `frontend` Next.js standalone), `docker-compose.yml`, `render.yaml`, `vercel.json`, `/health/ready` endpoint, `deploy_check.py`, comma-separated CORS & `APP_ENV` compatibility | **Complete** |
| **20** | **Platform Hardening, Observability & Export (PRs #34–#38):** Shell-free `WebOpenTool` & destructive-command guardrails, `X-Request-ID` middleware/log correlation, bounded `TTLCache` for live search/weather, live PostgreSQL `/health/ready` (`503` degraded) probe, conversation Markdown/JSON export, and `/api/v1/system/*` rate limiting | **Complete** |

---

## L. Production Deployment Guide

### Option 1: Docker Compose (Single Server / VPS / Local Production Stack)

1. Prepare `.env` at the repository root (starting from `.env.example`):
   ```powershell
   Copy-Item .env.example .env
   ```
   Set `ENVIRONMENT=production`, `DEBUG=false`, `GEMINI_API_KEY`, `DATABASE_URL`, `SUPABASE_URL`, `NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, and `CORS_ALLOW_ORIGINS`.
2. Build and start both containers:
   ```bash
   docker compose up -d --build
   ```
3. Verify service health:
   - Backend Liveness: `GET http://localhost:8000/health`
   - Backend Readiness: `GET http://localhost:8000/health/ready`
   - Frontend HUD: `http://localhost:3000`

### Option 2: Render Blueprint (Backend + Frontend One-Click Infrastructure)

This repository includes [`render.yaml`](render.yaml) defining two Docker web services (`atlas-backend` and `atlas-frontend`):
1. Connect the GitHub repository in Render as a **Blueprint**.
2. Populate the `sync: false` secrets in the Render dashboard (`GEMINI_API_KEY`, `DATABASE_URL`, `SUPABASE_URL`, `CORS_ALLOW_ORIGINS`, and `NEXT_PUBLIC_*` frontend vars pointing to the deployed backend URL).
3. Run database migrations once against Supabase (`python scripts/apply_migrations.py`).

### Option 3: Vercel (Frontend) + Cloud Run / Railway / Render (Backend)

1. **Deploy Database:** Create a Supabase project and run `python scripts/apply_migrations.py` using the Supabase **Session Pooler** URI.
2. **Deploy Backend (`backend/Dockerfile`):**
   - Build context: repository root `.` (`docker build -f backend/Dockerfile -t atlas-backend .`).
   - Expose `$PORT` (default `8000`), set `ENVIRONMENT=production`, `DEBUG=false`, `TRUST_PROXY_HEADERS=true`, `ENABLE_HSTS=true`, `GEMINI_API_KEY`, `DATABASE_URL`, `SUPABASE_URL`, and `CORS_ALLOW_ORIGINS=https://<your-vercel-domain>`.
3. **Deploy Frontend (`frontend/`):**
   - Import the repo in **Vercel** with Root Directory set to `frontend` (uses [`frontend/vercel.json`](frontend/vercel.json)).
   - Set `NEXT_PUBLIC_API_BASE_URL=https://<your-backend-domain>`, `NEXT_PUBLIC_SUPABASE_URL`, and `NEXT_PUBLIC_SUPABASE_ANON_KEY`.

### Pre-Flight Verification Before Cutover
```powershell
.\backend\.venv\Scripts\python.exe scripts\deploy_check.py
```

---

## M. Operator Runbook & Troubleshooting

- **Backend `503` on `/api/v1/chat` in Local Dev Mode:** Ensure `scripts/apply_migrations.py` and `scripts/seed_dev_user.py` have been executed against your Supabase project so `auth.users` contains the dev UUID referenced by foreign keys.
- **Database Connection Timeout / `ENOTFOUND`:** Direct Supabase connections (`db.<ref>.supabase.co:5432`) require IPv6; switch `DATABASE_URL` to the Supabase **Session Pooler** URI (`aws-<n>-<region>.pooler.supabase.com:5432`).
- **Cloud Sandbox Scope Note:** When deployed to headless Linux cloud containers (Render, Cloud Run, Railway), web search, weather, Gemini vision, memory, workflows, conversations, and `/health` operate natively; Windows-only desktop tools (`system.volume_control`, `system.lock_pc`) apply only when running the backend locally on the user's Windows host.
- **External Mutating Integrations:** Google Workspace and GitHub App write actions run with `actions_enabled=False` until per-tenant OAuth credentials and permissions are provisioned.

---

## N. Contribution, Git Workflow & Licensing

1. **Branching:** `main` holds release-ready code; `develop` is the integration branch.
2. **Pre-PR Verification:**
   ```powershell
   pytest backend\tests
   python scripts\run_evals.py --no-save
   python scripts\deploy_check.py
   npm --prefix frontend run lint
   npm --prefix frontend run build
   ```
3. **License:** All rights reserved. Proprietary and confidential software developed for the Autonomous Task & Life Assistant System (ATLAS) project.
