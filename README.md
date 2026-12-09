# Lost & Found Detective

An AI-powered Lost & Found web application that helps reunite people with their lost belongings. Users can report lost or found items with photos, descriptions, timestamps, and locations—and the system automatically finds potential matches, verifies true ownership with private questions, and coordinates a secure handover.

---

## Key Features

- **Smart Item Intake:** Accepts item reports with optional photos (JPEG, PNG, or WEBP up to 2 MB). Automatically strips EXIF metadata for privacy, resizes images, and uses **Google Gemini** to extract structured details (category, color, brand, distinguishing marks, and summary).
- **Two-Stage Matching:**
  1. **Fast Prefilter:** Narrows candidates by opposite report type (`lost` vs. `found`), matching category, time window (`-2 hours` to `+7 days`), and geographic distance (`<= 5 km` via Haversine).
  2. **AI Scoring (with Fallback):** Uses Gemini to score the top 5 candidates (`0–100`, caching matches `>= 60`) and explain why they match. Automatically falls back to deterministic text matching (`difflib` + token overlap) if `GEMINI_API_KEY` is not set.
- **Ownership Verification:** Generates 1–3 private ownership questions grounded in hidden finder details—without exposing answers. Evaluates responses server-side (primary private-detail question plus `>= 70%` accuracy required) and locks after 3 failed attempts.
- **Secure Handover & Notifications:** Issues a 6-digit handover PIN upon verification, notifies both parties in-app, and marks both reports as `returned` once the finder confirms the PIN.

---

## How It Works

```mermaid
flowchart LR
    A["1. Report Item<br/>(Lost or Found)"] --> B["Intake Agent<br/>EXIF strip + Gemini extraction"]
    B --> C["Matching Agent<br/>Geo/Time filter + AI scoring"]
    C --> D["In-App Notification<br/>Match found (score >= 60)"]
    D --> E["Verification Agent<br/>3 private questions (max 3 tries)"]
    E --> F["Recovery Handover<br/>6-digit PIN + mark returned"]
```

1. **Intake (`POST /api/reports`, `POST /api/analyze-image`):** Validates fields, strips EXIF/resizes uploaded images, and extracts structured attributes.
2. **Matching (`GET /api/matches`):** Runs automatically on report creation, pairing opposite `lost`/`found` items within 5 km and the valid time window.
3. **Verification (`GET /api/matches/{match_id}/questions`, `POST /api/matches/{match_id}/verify`):** Challenges the claimant with 1–3 questions derived from the finder's `private_detail`.
4. **Recovery (`POST /api/matches/{match_id}/handover`):** Finder confirms the owner's 6-digit PIN to reveal contact details and mark both reports `returned`.

---

## Tech Stack

- **Backend:** Python, FastAPI, Pydantic, Pillow, SQLite
- **Frontend:** Vanilla HTML, CSS, and JavaScript (WCAG-accessible SPA)
- **AI:** Google Gemini API via `google-genai` SDK (default model: `gemini-3.8-flash`, with deterministic fallback)
- **Deployment:** Docker & Google Cloud Run

---

## Quick Start (Local Setup)

### 1. Clone and create a virtual environment

```bash
git clone https://github.com/batchubhuvan06-lang/prompt_war_prob-.git
cd prompt_war_prob-
python -m venv .venv
```

Activate the environment:
- **Windows:** `.venv\Scripts\activate`
- **macOS / Linux:** `source .venv/bin/activate`

### 2. Install dependencies & configure environment

```bash
pip install -r requirements.txt
cp .env.example .env
```

*(Optional)* Open `.env` and add your `GEMINI_API_KEY`. If left blank, the app still runs using its built-in deterministic fallback scorer.

### 3. Run the app

```bash
uvicorn app.main:app --reload --port 8080
```

Open **http://localhost:8080** in your browser.

---

## Try the Demo (2-Minute Walkthrough)

On startup, the app seeds **30 sample listings** (15 lost, 15 found) across 6 Indian cities (`Hyderabad`, `Bengaluru`, `Chennai`, `Mumbai`, `Delhi`, `Visakhapatnam`), including 6 matching pairs and 3 decoys.

### Sample Demo Tokens

*(These tokens work only on seeded `is_sample` reports.)*

| Item | City | Lost Token | Found Token |
| :--- | :--- | :--- | :--- |
| Wallet | Hyderabad | `demo-lost-wallet` | `demo-found-wallet` |
| Sony Headphones | Bengaluru | `demo-lost-headphones` | `demo-found-headphones` |
| Keys with Red Tag | Chennai | `demo-lost-keys` | `demo-found-keys` |
| Blue Backpack | Mumbai | `demo-lost-bag` | `demo-found-bag` |
| Cracked-Screen Phone | Delhi | `demo-lost-phone` | `demo-found-phone` |
| Spectacles | Visakhapatnam | `demo-lost-glasses` | `demo-found-glasses` |

### Walkthrough Steps

1. Start the server and visit `http://localhost:8080`.
2. Go to `#/browse` to explore public listings (note that `documents_ids` redacts photos and personal details).
3. In `#/my-reports`, add Report ID `1` with token `demo-lost-wallet` to view the agent timeline and match score breakdown.
4. Click **Verify it's yours**, answer the private-detail questions, and copy the **6-digit handover PIN**.
5. In `#/my-reports`, add the matching found Report ID with token `demo-found-wallet` and enter the 6-digit PIN to confirm handover (`returned`).

---

## Running Tests

```bash
pytest -q
```

---

## Deploy to Google Cloud Run

```bash
gcloud run deploy lost-and-found-detective \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --set-env-vars GEMINI_MODEL=gemini-3.8-flash \
  --set-secrets GEMINI_API_KEY=gemini-api-key:latest
```

---

## Project Structure

```text
.
├── app/
│   ├── main.py          # FastAPI app initialization & middleware
│   ├── config.py        # Environment settings
│   ├── db.py            # SQLite setup & demo seed data
│   ├── models.py        # Pydantic schemas
│   ├── routes/          # API endpoints (reports, matches, notifications, analyze, browse)
│   └── services/        # Intake, matching, verification, state machine, rate limit, and Gemini logic
├── static/              # Frontend SPA (index.html, app.js, style.css)
├── scripts/             # Utility scripts (e.g., smoke_gemini.py)
├── tests/               # Pytest suite
├── Dockerfile           # Container build for Cloud Run
├── requirements.txt     # Python dependencies
└── .env.example         # Sample environment variables
```

---

## Known Limitations

- **No user accounts:** Reports are authenticated per report via a one-time secret `X-Report-Token` rather than user accounts; anyone on the public `/api/matches` feed can view non-PII summaries and display names.
- **Ephemeral Cloud Run storage:** SQLite and uploaded images are stored in `/tmp`, which resets across container restarts and is not shared across multiple instances.
- **In-memory rate limiting:** Rate-limit buckets are stored per process and reset on server restart.
