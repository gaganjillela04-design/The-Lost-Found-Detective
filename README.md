# The Lost & Found Detective

**An AI-powered multi-agent campus platform that autonomously connects lost-item reports with found-item submissions using Google Gemini image intelligence, semantic embeddings, ownership verification questions, notifications, and coordinated recovery.**

- **Domain:** Campus Life | Automation | Image Intelligence | Multi-Agent Collaboration
- **Live URL:** https://thelostfounddetective.vercel.app
- **Live Stack:** Vercel (FastAPI + Jinja2) · Supabase (Postgres + Private Storage) · Google Gemini API (`gemini-3.5-flash` vision + `gemini-embedding-001`)

---

## The Problem

Educational institutions, public spaces, and large events frequently experience cases of lost and misplaced belongings, such as identification cards, electronic devices, wallets, books, and personal accessories. Identifying and returning these items to their rightful owners is often a manual and time-consuming process, as lost and found reports are maintained separately and matching information is difficult.

## The Solution

**The Lost & Found Detective** replaces fragmented spreadsheets and manual desk lookups with a coordinated **five-agent workflow** built on FastAPI and powered at its core by **Google Gemini**. Whenever a lost or found report is submitted with a photo, description, timestamp, and campus location, the system automatically extracts structured attributes, protects personal IDs via Gaussian blur, computes semantic embeddings once, pre-filters and scores candidates across time and haversine campus distance, verifies ownership through 3 non-leaking questions generated from hidden item details, notifies both parties, and schedules a secure pickup at a staffed campus desk with a one-time code.

The live production deployment runs on **Vercel + Supabase + Google Gemini API**, while **Google Cloud Run + Firestore + Cloud Storage + Secret Manager + Vertex AI** is fully supported and tested in the repository as an alternative Google Cloud deployment.

---

## Architecture Diagram

```mermaid
flowchart TD
    User["Campus User (Browser / API)"] -->|HTTPS + Upload| Web["FastAPI + Jinja2 (Live: Vercel Serverless)"]
    Web --> Orch["AgentOrchestrator (app/agents/orchestrator.py)"]

    Orch --> A1["1. Intake Agent (intake_agent.py)"]
    Orch --> A2["2. Matching Agent (matching_agent.py)"]
    Orch --> A3["3. Verification Agent (verification_agent.py)"]
    Orch --> A4["4. Notification Agent (notification_agent.py)"]
    Orch --> A5["5. Recovery Coordinator Agent (recovery_agent.py)"]

    A1 -->|Multimodal Vision Extraction + Embeddings| Gemini["Google Gemini API (google-genai: gemini-3.5-flash & gemini-embedding-001)"]
    A3 -->|Question Generation + Answer Eval| Gemini

    A1 -->|Live Storage: Sanitized & Blurred Images| SBStore["Supabase Private Storage (item-images)"]
    Orch -->|Live DB: Items, Matches, Claims, Notifications, Logs| SBDB["Supabase Postgres (RLS Enabled)"]

    Web -.->|Alternative Deployment| CR["Google Cloud Run + Secret Manager + Cloud Logging"]
    Gemini -.->|Alternative AI Auth| VAI["Vertex AI (IAM / WIF)"]
    SBDB -.->|Alternative DB| FS["Google Cloud Firestore"]
    SBStore -.->|Alternative Storage| GCS["Google Cloud Storage (Private Bucket)"]
```

---

## Coordinated Multi-Agent Workflow (Step by Step)

1. **Intake Agent (`app/agents/intake_agent.py`)**
   - Validates uploads (JPEG/PNG/WebP magic bytes, configurable `MAX_UPLOAD_MB`—`4 MB` on Vercel, `5 MB` default), strips EXIF/GPS metadata with Pillow, and resizes/compresses images.
   - Calls **Google Gemini** (`GEMINI_MODEL`, default `gemini-3.5-flash`) with structured JSON output and an explicit 20-second timeout to extract public attributes (`category`, `sub_type`, `colours`, `brand`, `material`, `distinguishing_marks`, `visible_text`, `normalised_description`) and split hidden details (`private_details`) for found items.
   - Detects personal IDs (`contains_personal_id`) and generates a Gaussian-blurred public thumbnail while keeping the original private.
   - Computes and stores a 768-dimensional embedding (`EMBEDDING_MODEL`, default `gemini-embedding-001`, one text per request) once per item.
2. **Matching Agent (`app/agents/matching_agent.py`)**
   - Runs **autonomously and synchronously** on every new report submission before the response returns (safe under both Vercel serverless functions and Cloud Run request CPU allocation).
   - Applies a cheap pre-filter first: opposite report type, compatible category (`COMPATIBLE_CATEGORIES`), found timestamp after lost timestamp within 14 days, and haversine distance <= 1,500 m across the 11 campus coordinates.
   - Scores surviving candidates using a pure, unit-tested weighted formula (`0.45` embedding cosine similarity + `0.25` attribute overlap + `0.15` time proximity + `0.15` location proximity) and generates a human-readable explanation.
3. **Verification Agent (`app/agents/verification_agent.py`)**
   - Generates 3 non-leaking ownership verification questions from the found item's private details using **Google Gemini** structured JSON output (with deterministic offline fallback on timeout or outage).
   - Evaluates answers with **Google Gemini** combined with deterministic completeness checks, approving only above confidence threshold (`0.65`) and >= 2/3 verdicts.
   - Enforces a strict **3-attempt limit** per match before locking the claim for manual review at the Campus Security Desk.
4. **Notification Agent (`app/agents/notification_agent.py`)**
   - Dispatches in-app notifications (`match_found`, `verification_waiting`, `verified`, `pickup_arranged`, `returned`, `manual_review`) behind a pluggable `NotificationChannel` interface, persisted in the active database (Supabase Postgres in the live deployment, or Firestore/in-memory) and keyed to each user's private management link.
5. **Recovery Coordinator Agent (`app/agents/recovery_agent.py`)**
   - Assigns the Campus Security Desk (mandatory for ID cards) or the nearest staffed campus desk, issues a one-time `LFD-XXXXXX` pickup code, and enforces the strict item lifecycle state machine (`reported -> matched -> claimed -> verified -> pickup_scheduled -> returned`, plus `closed`/`expired`).

Every agent action appends an entry to the item's **Agent Activity Log** displayed as an accessible timeline on the report detail page.

---

## Problem-Statement-to-Feature Mapping

| Problem Statement Sentence | Implementing Feature | Primary Files |
|---|---|---|
| *"Educational institutions, public spaces, and large events frequently experience cases of lost and misplaced belongings, such as identification cards, electronic devices, wallets, books, and personal accessories."* | 9 campus item categories (`ID Card`, `Electronics`, `Wallet / Purse`, `Books & Notes`, `Bags`, `Keys`, `Bottles`, `Accessories`, `Other`), 11 campus locations with coordinates, and 10 seeded campus demo reports. | [app/models/enums.py](app/models/enums.py), [app/config.py](app/config.py), [app/services/seed_service.py](app/services/seed_service.py) |
| *"Identifying and returning these items to their rightful owners is often a manual and time-consuming process, as lost and found reports are maintained separately and matching information is difficult."* | Unified database linking lost and found reports with searchable public browse filters, private owner management links, and automatic counterpart linking. | [app/repositories/base.py](app/repositories/base.py), [app/api/routes_reports.py](app/api/routes_reports.py), [app/templates/browse.html](app/templates/browse.html) |
| *"Develop an AI-powered Lost & Found platform that intelligently connects lost-item reports with found-item submissions by analysing images, descriptions, timestamps, and locations."* | Multimodal Gemini Intake extraction on uploaded photos + descriptions, pre-filtering on timestamps (14-day window) and haversine coordinates, and semantic embedding + attribute scoring. | [app/agents/intake_agent.py](app/agents/intake_agent.py), [app/agents/matching_agent.py](app/agents/matching_agent.py), [app/services/gemini_client.py](app/services/gemini_client.py) |
| *"The system should autonomously identify potential matches, verify ownership through relevant questions, notify users about possible matches, and facilitate the recovery of belongings through a coordinated agentic workflow."* | Synchronous autonomous matching on submit, 3-question ownership verification (max 3 attempts), in-app notifications per party, staffed pickup scheduling with one-time code, and 5-agent `AgentOrchestrator` with activity timeline. | [app/agents/orchestrator.py](app/agents/orchestrator.py), [app/agents/verification_agent.py](app/agents/verification_agent.py), [app/agents/notification_agent.py](app/agents/notification_agent.py), [app/agents/recovery_agent.py](app/agents/recovery_agent.py) |

---

## Core AI & Cloud Stack

### Live Production Stack (Vercel + Supabase + Google Gemini)

| Component | Why It Is Used | Implementation |
|---|---|---|
| **Google Gemini API (`google-genai`)** | Core AI engine: multimodal vision attribute extraction + public/private split (`gemini-3.5-flash`), 768-dim semantic embeddings (`gemini-embedding-001`), 3-question generation, and structured answer evaluation with 20 s timeouts and deterministic fallback. | [app/services/gemini_client.py](app/services/gemini_client.py) |
| **Supabase Postgres** | Persistent relational database for `items`, `matches`, `claims`, and `notifications` with Row Level Security (RLS) enabled and accessed server-side via `service_role`. | [app/repositories/supabase_repo.py](app/repositories/supabase_repo.py), [supabase/schema.sql](supabase/schema.sql) |
| **Supabase Private Storage** | Private `item-images` bucket storing sanitized uploads and Gaussian-blurred ID thumbnails behind `ImageStorage`, streamed safely through `/api/reports/{item_id}/image`. | [app/repositories/supabase_storage.py](app/repositories/supabase_storage.py) |
| **Vercel Serverless** | Hosts the live FastAPI + Jinja2 application at https://thelostfounddetective.vercel.app via `[tool.vercel] entrypoint = "app.main:app"`. | [pyproject.toml](pyproject.toml) |

### Alternative Google Cloud Deployment (Fully Supported & Tested)

| Google Cloud Service | Role in Alternative GCP Deployment | Implementation |
|---|---|---|
| **Vertex AI** | Authenticates Google Gemini calls on Cloud Run (via attached IAM `roles/aiplatform.user`) or via Vercel OIDC Workload Identity Federation with zero long-lived API keys. | [app/services/gemini_client.py](app/services/gemini_client.py), [app/services/gcp_auth.py](app/services/gcp_auth.py) |
| **Google Cloud Firestore** | Serverless NoSQL document store behind `DataRepository` (`STORAGE_BACKEND=gcp`). | [app/repositories/firestore_repo.py](app/repositories/firestore_repo.py) |
| **Google Cloud Storage** | Private bucket storing sanitized uploads and Gaussian-blurred ID thumbnails behind `ImageStorage` (served via signed URLs or authenticated backend route). | [app/repositories/gcs_storage.py](app/repositories/gcs_storage.py) |
| **Google Secret Manager** | Stores `TOKEN_PEPPER` securely and mounts it into Cloud Run as an environment variable. | [app/config.py](app/config.py) |
| **Google Cloud Logging** | Captures structured JSON logs from stdout (`severity`, `timestamp`, `logger`, redacted `context`) with automatic redaction of tokens and query strings. | [app/logging_config.py](app/logging_config.py) |
| **Google Cloud Run** | Hosts the containerized non-root Python 3.12 FastAPI service on `$PORT` (8080) with `/healthz` probes. | [Dockerfile](Dockerfile) |

---

## Security Measures

- **Strict Pydantic v2 Validation:** Enforces field lengths, category/location enums, email format (`EmailStr`), and rejects future timestamps with clean HTTP 422 JSON responses.
- **Upload Hardening (`app/services/image_service.py`):** Validates JPEG/PNG/WebP via magic bytes (ignoring file extensions), enforces `MAX_UPLOAD_MB` (`4 MB` on Vercel, `5 MB` default, returning `413` above limit), re-encodes via Pillow to strip all EXIF/GPS metadata, resizes images, and applies a radius-18 Gaussian blur for ID cards.
- **Hashed Management Tokens:** Generates `secrets.token_urlsafe(32)` per report and stores only `SHA-256(pepper:token)`. JSON API endpoints strictly require the `X-Report-Token` header; query-string tokens are permitted only on HTML page links and are never logged.
- **Zero Private-Data Leaks:** Public projections (`ItemPublicResponse`, `MatchPublicView`) strip emails, token hashes, private notes, hidden verification details, and unblurred ID images.
- **HTTP Hardening & Rate Limiting:** Jinja2 HTML autoescaping, `Referrer-Policy: no-referrer`, strict `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, restricted CORS, and sliding-window per-IP rate limiting on report creation and claim verification.
- **Prompt Injection Defense:** Wraps untrusted user text inside delimited `BEGIN_UNTRUSTED_USER_DATA` / `END_UNTRUSTED_USER_DATA` JSON blocks and validates every Gemini response against Pydantic schemas.

---

## Accessibility Measures

- Semantic HTML5 landmarks (`<header>`, `<nav aria-label="Primary">`, `<main id="main-content">`, `<footer>`) with `<html lang="en">` and sequential heading hierarchy.
- Skip-to-content link visible on keyboard focus and high-visibility `:focus-visible` outlines.
- Explicit `<label for="...">` on every form control, `aria-describedby` hints and inline validation error spans, `aria-live="polite"` status and agent timeline regions, and meaningful `alt` text on every image.
- Responsive single-file CSS (`app/static/styles.css`) tested down to 360 px width, WCAG AA colour contrast, dark/light theme toggle, and `@media (prefers-reduced-motion: reduce)` support.

---

## Testing

All **66 automated tests** run completely offline with zero cloud credentials and zero network calls (Gemini, Supabase, and GCP clients are mocked or exercised through offline fallbacks):

- `tests/test_models_config.py` — Pydantic bounds, future-timestamp rejection, location coords, matching weight sums, public redaction, log redaction, default settings.
- `tests/test_repositories_services.py` — In-memory CRUD/pagination/stats, magic-byte/oversize/EXIF-strip/Gaussian-blur image checks, token verification, rate limiting, prompt framing, Gemini fallback.
- `tests/test_matching.py` — Haversine distance, cosine similarity, pre-filter rules (14-day window, found-after-lost, category compatibility), pure weighted scoring & explanation ranking.
- `tests/test_state_machine.py` — All valid and invalid `ItemStatus` transitions.
- `tests/test_agents.py` — Intake photo/blur rules, orchestrator E2E flow, 3-attempt verification lock, Recovery Coordinator desk selection, startup demo seeding.
- `tests/test_validation_security.py` — Security headers, API `X-Report-Token` enforcement, ID image redaction, HTTP 429 rate limiting, HTTP 422 validation responses.
- `tests/test_pages_accessibility.py` — HTML landmark/label/alt/lang checks, IST display vs UTC storage, XSS escaping across Jinja2 pages.
- `tests/test_api.py` — Full FastAPI `TestClient` end-to-end API and HTML claim/pickup flows + mocked `google-genai` structured output, timeout fallback, and outage fallback.
- `tests/test_vercel_features.py` — Vercel `DEPLOY_TARGET`, `MAX_UPLOAD_MB=4`, WIF/JSON GCP auth, `DELETE` cleanup, idempotent zero-Gemini seeding.
- `tests/test_supabase_storage.py` — Supabase Postgres + private Storage repository CRUD, idempotent upsert seeding, RLS/fallback resilience.

Run lint and tests locally:

```bash
ruff check .
pytest -v
```

---

## Local Setup (No Cloud Credentials Required)

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# macOS/Linux: source .venv/bin/activate

pip install -e ".[dev]"
cp .env.example .env
uvicorn app.main:app --reload --port 8080
```

Open `http://127.0.0.1:8080`. The app runs in memory (`STORAGE_BACKEND=memory`) and seeds 10 realistic demo reports (including matching pairs) automatically.

---

## Deploy on Vercel + Supabase (Live Production Stack)

The live deployment runs on **Vercel** (`DEPLOY_TARGET=vercel`) with **Supabase** (`STORAGE_BACKEND=supabase`) for persistent Postgres tables (`items`, `matches`, `claims`, `notifications`) and a private Storage bucket (`item-images`), powered by **Google Gemini API** (`USE_VERTEX_AI=false`, `GEMINI_MODEL=gemini-3.5-flash`, `EMBEDDING_MODEL=gemini-embedding-001`). It includes `[tool.vercel] entrypoint = "app.main:app"` in [pyproject.toml](pyproject.toml), `.vercelignore`, zero disk writes, idempotent `seed-001`..`seed-010` startup seeding, client-side 1600 px JPEG resizing in [app/static/app.js](app/static/app.js), and `MAX_UPLOAD_MB=4`.

### 1. Supabase Setup (Postgres + Private Storage)

1. Create a free Supabase project and open the **SQL Editor**.
2. Run [`supabase/schema.sql`](supabase/schema.sql). This creates:
   - Tables `items`, `matches`, `claims`, and `notifications` with indexes on `report_type`, `category`, `status`, and `created_at`.
   - Row Level Security (**RLS**) enabled on all 4 tables with **no public policies**, so only the server-side `service_role` key can access data.
   - Private Storage bucket `item-images` (`public = false`), streamed only through `/api/reports/{item_id}/image`.
3. Copy your **Project URL** (`SUPABASE_URL`) and **`service_role` secret key** (`SUPABASE_SERVICE_ROLE_KEY`) from **Project Settings → API** (server-side only; never expose to the browser).

### 2. Import Repo on `vercel.com/new` & Add Environment Variables

1. Import the repo on [`vercel.com/new`](https://vercel.com/new) (branch `main`), keeping the auto-detected **FastAPI** preset.
2. Add these **Production** environment variables (matching [`.env.vercel.example`](.env.vercel.example)):

| Variable | Value | Purpose |
|---|---|---|
| `APP_ENV` | `production` | Production runtime mode |
| `DEPLOY_TARGET` | `vercel` | Reported in `/healthz` |
| `STORAGE_BACKEND` | `supabase` | Enables Supabase Postgres + private Storage |
| `SUPABASE_URL` | `https://<project-ref>.supabase.co` | Supabase project URL |
| `SUPABASE_SERVICE_ROLE_KEY` | `<your-service-role-key>` | Server-only Supabase secret (bypasses RLS) |
| `SUPABASE_STORAGE_BUCKET` | `item-images` | Private bucket for originals & blurred ID thumbnails |
| `USE_VERTEX_AI` | `false` | Uses `GEMINI_API_KEY` directly (or `true` with GCP creds) |
| `GEMINI_API_KEY` | `<your-gemini-api-key>` | Google Gemini API key for multimodal intake & verification |
| `GEMINI_MODEL` | `gemini-3.5-flash` | Multimodal extraction & verification |
| `EMBEDDING_MODEL` | `gemini-embedding-001` | 768-dim semantic embeddings |
| `SEED_DEMO_DATA` | `true` | Idempotent `seed-001`..`seed-010` demo data |
| `MAX_UPLOAD_MB` | `4` | Fits Vercel's ~4.5 MB request body limit |
| `TOKEN_PEPPER` | `<random-secret-string>` | Shared token hashing secret |

*(If Supabase is unreachable or paused, the app logs an `ERROR` and falls back safely to in-memory storage, reporting `"storage_backend": "memory"` in `/healthz`. Running `STORAGE_BACKEND=gcp` on Vercel via [app/services/gcp_auth.py](app/services/gcp_auth.py) is also supported.)*

3. Deploy and verify `/healthz`:

```bash
curl -s https://thelostfounddetective.vercel.app/healthz
# Expected: {"status":"ok","deploy_target":"vercel","storage_backend":"supabase","ai_mode":"gemini"}
```

---

## Alternative Deployment: Google Cloud Run

As an alternative to Vercel + Supabase, you can deploy the exact same application to **Google Cloud Run** with **Vertex AI**, **Cloud Firestore**, **Cloud Storage**, and **Secret Manager**. Set your project ID and bucket name, then run:

```bash
export PROJECT_ID="your-gcp-project-id"
export REGION="asia-south1"
export BUCKET_NAME="${PROJECT_ID}-lost-found-private"
export SA_NAME="lost-found-sa"
export SA_EMAIL="${SA_NAME}@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud config set project "${PROJECT_ID}"

# 1. Enable required Google Cloud APIs
gcloud services enable \
  run.googleapis.com \
  firestore.googleapis.com \
  storage.googleapis.com \
  secretmanager.googleapis.com \
  aiplatform.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com

# 2. Create Firestore Native database
gcloud firestore databases create \
  --location="${REGION}" \
  --type=firestore-native

# 3. Create private Cloud Storage bucket
gcloud storage buckets create "gs://${BUCKET_NAME}" \
  --location="${REGION}" \
  --uniform-bucket-level-access \
  --public-access-prevention

# 4. Create Secret Manager secret for token pepper
openssl rand -hex 32 | tr -d '\n' | \
  gcloud secrets create TOKEN_PEPPER --data-file=-

# 5. Create least-privilege service account and bind scoped IAM roles
gcloud iam service-accounts create "${SA_NAME}" \
  --display-name="Lost and Found Detective Cloud Run SA"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/datastore.user"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/aiplatform.user"

gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/storage.objectAdmin"

gcloud secrets add-iam-policy-binding TOKEN_PEPPER \
  --member="serviceAccount:${SA_EMAIL}" \
  --role="roles/secretmanager.secretAccessor"

# 6. Deploy publicly to Google Cloud Run (with --no-cpu-throttling)
gcloud run deploy lost-found-detective \
  --source . \
  --region asia-south1 \
  --allow-unauthenticated \
  --no-cpu-throttling \
  --service-account "${SA_EMAIL}" \
  --set-env-vars "APP_ENV=production,STORAGE_BACKEND=gcp,GOOGLE_CLOUD_PROJECT=${PROJECT_ID},GOOGLE_CLOUD_LOCATION=global,GCS_BUCKET_NAME=${BUCKET_NAME},USE_VERTEX_AI=true,GEMINI_MODEL=gemini-3.5-flash,EMBEDDING_MODEL=gemini-embedding-001,SEED_DEMO_DATA=true" \
  --set-secrets "TOKEN_PEPPER=TOKEN_PEPPER:latest"
```

---

## Future Improvements

- Pluggable email/SMS delivery via the existing `NotificationChannel` interface.
- Campus SSO / OIDC integration for verified university email pre-fill.
- Security Desk operator dashboard for reviewing locked 3-attempt claims.
