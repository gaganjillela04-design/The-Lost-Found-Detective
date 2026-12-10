# The Lost & Found Detective

**An AI-powered multi-agent campus platform that autonomously connects lost-item reports with found-item submissions using image intelligence, semantic embeddings, ownership verification questions, notifications, and coordinated recovery.**

- **Domain:** Campus Life | Automation | Image Intelligence | Multi-Agent Collaboration
- **Live Vercel URL:** https://thelostfounddetective.vercel.app
- **Live Cloud Run URL:** `https://lost-found-detective-<project-hash>-el.a.run.app` *(replace with deployed URL after running the Cloud Run command below)*

---

## The Problem

Educational institutions, public spaces, and large events frequently experience cases of lost and misplaced belongings, such as identification cards, electronic devices, wallets, books, and personal accessories. Identifying and returning these items to their rightful owners is often a manual and time-consuming process, as lost and found reports are maintained separately and matching information is difficult.

## The Solution

**The Lost & Found Detective** replaces fragmented spreadsheets and manual desk lookups with a coordinated **five-agent workflow** built on FastAPI and Google Cloud. Whenever a lost or found report is submitted with a photo, description, timestamp, and campus location, the system automatically extracts structured attributes, protects personal IDs via Gaussian blur, computes semantic embeddings once, pre-filters and scores candidates across time and haversine campus distance, verifies ownership through 3 non-leaking questions generated from hidden item details, notifies both parties, and schedules a secure pickup at a staffed campus desk with a one-time code.

---

## Architecture Diagram

```mermaid
flowchart TD
    User["Campus User (Browser / API)"] -->|HTTPS + Upload| CR["Google Cloud Run (FastAPI + Jinja2)"]
    CR --> Orch["AgentOrchestrator (app/agents/orchestrator.py)"]

    Orch --> A1["1. Intake Agent (intake_agent.py)"]
    Orch --> A2["2. Matching Agent (matching_agent.py)"]
    Orch --> A3["3. Verification Agent (verification_agent.py)"]
    Orch --> A4["4. Notification Agent (notification_agent.py)"]
    Orch --> A5["5. Recovery Coordinator Agent (recovery_agent.py)"]

    A1 -->|Multimodal Extraction + Embeddings| Gemini["Google Gemini via Vertex AI (google-genai)"]
    A3 -->|Question Generation + Answer Eval| Gemini
    A1 -->|Sanitized & Blurred Images| GCS["Google Cloud Storage (Private Bucket)"]
    Orch -->|Items, Matches, Claims, Notifications, Logs| FS["Google Cloud Firestore"]
    CR -->|TOKEN_PEPPER Secret| SM["Google Secret Manager"]
    CR -->|Structured JSON Logs| CL["Google Cloud Logging"]
```

---

## Coordinated Multi-Agent Workflow (Step by Step)

1. **Intake Agent (`app/agents/intake_agent.py`)**
   - Validates uploads (JPEG/PNG/WebP magic bytes, <= 5 MB), strips EXIF/GPS metadata with Pillow, and resizes/compresses images.
   - Calls Gemini (`GEMINI_MODEL`) with structured JSON output to extract public attributes (`category`, `sub_type`, `colours`, `brand`, `material`, `distinguishing_marks`, `visible_text`, `normalised_description`) and split hidden details (`private_details`) for found items.
   - Detects personal IDs (`contains_personal_id`) and generates a Gaussian-blurred public thumbnail while keeping the original private.
   - Computes and stores a 768-dimensional embedding (`EMBEDDING_MODEL`, one text per request) once per item.
2. **Matching Agent (`app/agents/matching_agent.py`)**
   - Runs **autonomously and synchronously** on every new report submission before the response returns (safe under Cloud Run request CPU allocation).
   - Applies a cheap pre-filter first: opposite report type, compatible category (`COMPATIBLE_CATEGORIES`), found timestamp after lost timestamp within 14 days, and haversine distance <= 1,500 m across the 11 campus coordinates.
   - Scores surviving candidates using a pure, unit-tested weighted formula (`0.45` embedding cosine similarity + `0.25` attribute overlap + `0.15` time proximity + `0.15` location proximity) and generates a human-readable explanation.
3. **Verification Agent (`app/agents/verification_agent.py`)**
   - Generates 3 non-leaking ownership verification questions from the found item's private details using Gemini structured JSON output.
   - Evaluates answers with Gemini combined with deterministic completeness checks, approving only above confidence threshold (`0.65`) and >= 2/3 verdicts.
   - Enforces a strict **3-attempt limit** per match before locking the claim for manual review at the Campus Security Desk.
4. **Notification Agent (`app/agents/notification_agent.py`)**
   - Dispatches in-app notifications (`match_found`, `verification_waiting`, `verified`, `pickup_arranged`, `returned`, `manual_review`) behind a pluggable `NotificationChannel` interface, stored in Firestore and keyed to each user's private management link.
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

## Google Services Used

| Google Service | Why It Is Used | Implementation |
|---|---|---|
| **Google Gemini (`google-genai` SDK)** | Multimodal attribute extraction + public/private split (`GEMINI_MODEL`), text embeddings (`EMBEDDING_MODEL`), 3-question generation, and structured answer evaluation with deterministic fallback if unavailable. | [app/services/gemini_client.py](app/services/gemini_client.py) |
| **Vertex AI** | Authenticates Gemini calls on Cloud Run via the attached service account IAM role (`roles/aiplatform.user`) with zero long-lived API keys. | [app/services/gemini_client.py](app/services/gemini_client.py) |
| **Google Cloud Firestore** | Serverless NoSQL document store for items, embeddings, matches, claims, notifications, and agent logs behind `DataRepository`. | [app/repositories/firestore_repo.py](app/repositories/firestore_repo.py) |
| **Google Cloud Storage** | Private bucket storing sanitized uploads and Gaussian-blurred ID thumbnails behind `ImageStorage` (served via signed URLs or authenticated backend route). | [app/repositories/gcs_storage.py](app/repositories/gcs_storage.py) |
| **Google Secret Manager** | Stores `TOKEN_PEPPER` securely and mounts it into Cloud Run as an environment variable. | [app/config.py](app/config.py) |
| **Google Cloud Logging** | Captures structured JSON logs from stdout (`severity`, `timestamp`, `logger`, redacted `context`) with automatic redaction of tokens and query strings. | [app/logging_config.py](app/logging_config.py) |
| **Google Cloud Run** | Hosts the containerized non-root Python 3.12 FastAPI service publicly on `$PORT` (8080) with `/healthz` probes. | [Dockerfile](Dockerfile) |

---

## Security Measures

- **Strict Pydantic v2 Validation:** Enforces field lengths, category/location enums, email format (`EmailStr`), and rejects future timestamps.
- **Upload Hardening (`app/services/image_service.py`):** Validates JPEG/PNG/WebP via magic bytes (ignoring file extensions), caps uploads at 5 MB (`413` above limit), re-encodes via Pillow to strip all EXIF/GPS metadata, resizes images, and applies a radius-18 Gaussian blur for ID cards.
- **Hashed Management Tokens:** Generates `secrets.token_urlsafe(32)` per report and stores only `SHA-256(pepper:token)`. JSON API endpoints strictly require the `X-Report-Token` header; query-string tokens are permitted only on HTML page links and are never logged.
- **Zero Private-Data Leaks:** Public projections (`ItemPublicResponse`, `MatchPublicView`) strip emails, token hashes, private notes, hidden verification details, and unblurred ID images.
- **HTTP Hardening & Rate Limiting:** Jinja2 HTML autoescaping, `Referrer-Policy: no-referrer`, strict `Content-Security-Policy`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, restricted CORS, and sliding-window per-IP rate limiting on report creation and claim verification.
- **Prompt Injection Defense:** Wraps untrusted user text inside delimited `BEGIN_UNTRUSTED_USER_DATA` / `END_UNTRUSTED_USER_DATA` JSON blocks and validates every Gemini response against Pydantic schemas.

---

## Accessibility Measures

- Semantic HTML5 landmarks (`<header>`, `<nav aria-label="Primary">`, `<main id="main-content">`, `<footer>`) with `<html lang="en">` and sequential heading hierarchy.
- Skip-to-content link visible on keyboard focus and high-visibility `:focus-visible` outlines.
- Explicit `<label for="...">` on every form control, `aria-describedby` hints and inline validation error spans, `aria-live="polite"` status and agent timeline regions, and meaningful `alt` text on every image.
- Responsive single-file CSS (`app/static/styles.css`) tested down to 360 px width, WCAG AA colour contrast, and `@media (prefers-reduced-motion: reduce)` support.

---

## Testing

All **48 automated tests** run completely offline with zero cloud credentials and zero network calls (Gemini calls mocked or exercised through offline fallbacks):

- `tests/test_models_config.py` — Pydantic bounds, future-timestamp rejection, location coords, matching weight sums, public redaction, log redaction.
- `tests/test_repositories_services.py` — In-memory CRUD/pagination/stats, magic-byte/oversize/EXIF-strip/Gaussian-blur image checks, token verification, rate limiting, prompt framing, Gemini fallback.
- `tests/test_matching.py` — Haversine distance, cosine similarity, pre-filter rules (14-day window, found-after-lost, category compatibility), pure weighted scoring & explanation ranking.
- `tests/test_state_machine.py` — All valid and invalid `ItemStatus` transitions.
- `tests/test_agents.py` — Intake photo/blur rules, orchestrator E2E flow, 3-attempt verification lock, Recovery Coordinator desk selection, startup demo seeding.
- `tests/test_validation_security.py` — Security headers, API `X-Report-Token` enforcement, ID image redaction, HTTP 429 rate limiting.
- `tests/test_pages_accessibility.py` — HTML landmark/label/alt/lang checks, XSS escaping across Jinja2 pages.
- `tests/test_api.py` — Full FastAPI `TestClient` end-to-end API and HTML claim/pickup flows + mocked `google-genai` structured output & outage fallback.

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

## Google Cloud Run Deployment

Set your project ID and bucket name, then run these exact commands:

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

## Deploy on Vercel

The primary deployment remains **Google Cloud Run** (above). As a secondary serverless deployment, the repository is ready to import directly from GitHub on [`vercel.com/new`](https://vercel.com/new) (`[tool.vercel] entrypoint = "app.main:app"` in [pyproject.toml](pyproject.toml), `.vercelignore`, zero disk writes, idempotent `seed-001`..`seed-010` cold-start seeding with zero Gemini calls at startup, client-side 1600 px JPEG resizing in [app/static/app.js](app/static/app.js), and `MAX_UPLOAD_MB=4`).

### 1. Google Cloud Setup (`lost-found-vercel`)

Create a least-privilege service account for Vercel (`roles/datastore.user`, `roles/aiplatform.user`, and bucket-scoped `roles/storage.objectAdmin`):

```bash
export VERCEL_SA="lost-found-vercel@${PROJECT_ID}.iam.gserviceaccount.com"

gcloud iam service-accounts create lost-found-vercel \
  --display-name="Lost and Found Detective Vercel SA"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${VERCEL_SA}" \
  --role="roles/datastore.user"

gcloud projects add-iam-policy-binding "${PROJECT_ID}" \
  --member="serviceAccount:${VERCEL_SA}" \
  --role="roles/aiplatform.user"

gcloud storage buckets add-iam-policy-binding "gs://${BUCKET_NAME}" \
  --member="serviceAccount:${VERCEL_SA}" \
  --role="roles/storage.objectAdmin"

# Create a key and base64-encode it for Vercel's encrypted env var (delete local file right after)
gcloud iam service-accounts keys create /tmp/vercel-sa.json --iam-account="${VERCEL_SA}"
base64 -w 0 /tmp/vercel-sa.json
rm -f /tmp/vercel-sa.json
```

*(Alternatively, configure Vercel OIDC + Google Cloud Workload Identity Federation with `GCP_WIF_AUDIENCE` and `GCP_SERVICE_ACCOUNT_EMAIL`; [app/services/gcp_auth.py](app/services/gcp_auth.py) supports both strictly in memory.)*

### 2. Import Repo on `vercel.com/new` & Add Environment Variables

1. Go to [`vercel.com/new`](https://vercel.com/new), import `gaganjillela04-design/The-Lost-Found-Detective` (branch `main`), and keep the auto-detected **FastAPI** preset.
2. Add these **Production** environment variables (matching [`.env.vercel.example`](.env.vercel.example)):

| Variable | Value | Purpose |
|---|---|---|
| `APP_ENV` | `production` | Production runtime mode |
| `DEPLOY_TARGET` | `vercel` | Reported in `/healthz` |
| `STORAGE_BACKEND` | `gcp` | Enables Firestore + GCS |
| `GOOGLE_CLOUD_PROJECT` | `<your-gcp-project-id>` | Target GCP project |
| `GOOGLE_CLOUD_LOCATION` | `global` | Vertex AI Gemini global endpoint |
| `GCS_BUCKET_NAME` | `<your-bucket-name>` | Private GCS image bucket |
| `USE_VERTEX_AI` | `true` | Uses Vertex AI via service account |
| `GEMINI_MODEL` | `gemini-3.5-flash` | Multimodal extraction & verification |
| `EMBEDDING_MODEL` | `gemini-embedding-001` | 768-dim semantic embeddings |
| `SEED_DEMO_DATA` | `true` | Idempotent `seed-001`..`seed-010` demo data |
| `MAX_UPLOAD_MB` | `4` | Fits Vercel's ~4.5 MB request body limit |
| `TOKEN_PEPPER` | `<same-pepper-as-cloudrun>` | Shared token hashing secret |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | `<base64-sa-json>` | Encrypted in-memory GCP credentials |

3. Deploy and verify `/healthz`:

```bash
curl -s https://thelostfounddetective.vercel.app/healthz
# Expected: {"status":"ok","deploy_target":"vercel","storage_backend":"gcp","ai_mode":"gemini"}
```

---

## Future Improvements

- Pluggable email/SMS delivery via the existing `NotificationChannel` interface.
- Campus SSO / OIDC integration for verified university email pre-fill.
- Security Desk operator dashboard for reviewing locked 3-attempt claims.
