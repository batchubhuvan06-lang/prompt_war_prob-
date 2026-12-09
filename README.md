# Lost & Found Detective

An AI-powered Lost & Found platform that intelligently matches lost and found items using images, descriptions, timestamps, and locations. The system autonomously identifies potential matches, verifies ownership through relevant questions, notifies users, and facilitates item recovery through an agentic workflow.

## Architecture

```text
+-------------------+       HTTPS / Static       +------------------------+
|  Browser (WCAG    | <------------------------> |  FastAPI App           |
|  HTML/CSS/JS SPA) |     REST + Multipart       |  (Security Headers,    |
+-------------------+                            |   Rate Limit, CORS)    |
                                                 +-----------+------------+
                                                             |
            +------------------------------------------------+------------------------------------------------+
            |                                                |                                                |
            v                                                v                                                v
+-----------------------+                        +-----------------------+                        +-----------------------+
| 1. Intake Agent       |                        | 2. Matching Agent     |                        | 3. Verification &     |
| - Pillow EXIF strip   |                        | - Step A: Category,   |                        |    Recovery Agent     |
| - Resize <= 768px     |                        |   Time (-2h..+7d),    |                        | - 3 private questions |
| - Gemini attribute    |                        |   Haversine <= 5 km   |                        | - Server-side grading |
|   extraction          |                        | - Step B: Top 5 to    |                        | - 3-attempt lockout   |
+-----------+-----------+                        |   Gemini (score >=60) |                        | - Handover + notify   |
            |                                    +-----------+-----------+                        +-----------+-----------+
            |                                                |                                                |
            +------------------------------------------------+------------------------------------------------+
                                                             |
                                                             v
                                              +-----------------------------+
                                              | SQLite (/tmp/lost_and_found)|
                                              | + In-App Notifications      |
                                              +-----------------------------+
```

## Agentic Workflow

1. **Intake Agent (`POST /api/reports`)**: Validates report fields and optional image (JPEG/PNG/WEBP <= 2 MB, EXIF stripped, resized to <= 768 px). Gemini extracts `category`, `color`, `brand`, `distinguishing_marks`, and `short_summary`.
2. **Matching Agent**: Automatically runs when a report is created:
   - **Step A (Deterministic Prefilter)**: Opposite `kind`, same `category`, `found` timestamp within `[lost - 2h, lost + 7d]`, and Haversine distance `<= 5 km`. Keeps the closest 5 candidates.
   - **Step B (AI Scoring)**: Sends up to 5 candidates to Gemini for `0-100` scoring and reasoning; caches matches with `score >= 60`. Falls back to a deterministic `difflib` + token-overlap scorer if `GEMINI_API_KEY` is missing or Gemini fails.
3. **Verification Agent (`GET /api/matches/{id}/questions`, `POST /api/matches/{id}/verify`)**: Generates 3 ownership questions from the finder's hidden `private_detail` and item attributes without revealing answers. Grades answers server-side (`confidence >= 0.7` passes). Locks after 3 failed attempts.
4. **Notifications (`GET /api/notifications`)**: Creates in-app notifications for both parties on `new_match`, `verification_passed`, `verification_failed`, `verification_locked`, and `recovered`.
5. **Recovery (`POST /api/matches/{id}/recover`)**: Returns handover instructions and contact details after verification, and marks both reports `recovered`.

## Google Services Used

- **Google Gemini API (`google-genai` SDK)**: Structured JSON extraction, multimodal image+text attribute analysis, candidate match scoring, verification question generation, and answer grading (default model: `gemini-3.8-flash` via `GEMINI_MODEL`).
- **Google Cloud Run**: Containerized stateless deployment listening on `$PORT` (default `8080`).

## Local Setup & Run

```bash
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Optional: set GEMINI_API_KEY in .env
uvicorn app.main:app --reload --port 8080
```

Open `http://localhost:8080` in your browser.

## Tests

```bash
pytest -q
```

## Deploy to Cloud Run

```bash
gcloud run deploy lost-and-found-detective \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --set-env-vars GEMINI_MODEL=gemini-3.8-flash \
  --set-secrets GEMINI_API_KEY=gemini-api-key:latest
```

## Demo Walkthrough (2 Minutes)

On startup, the app idempotently seeds 30 sample listings (15 lost, 15 found) across 6 Indian cities (`Hyderabad`, `Bengaluru`, `Chennai`, `Mumbai`, `Delhi`, `Visakhapatnam`), covering all 12 categories with 6 deliberate matching pairs and 3 decoys.

Sample demo tokens (work **only** on `is_sample` reports):
- **Wallet (Hyderabad)**: Lost `demo-lost-wallet` / Found `demo-found-wallet`
- **Sony Headphones (Bengaluru)**: Lost `demo-lost-headphones` / Found `demo-found-headphones`
- **Keys with Red Tag (Chennai)**: Lost `demo-lost-keys` / Found `demo-found-keys`
- **Blue Backpack (Mumbai)**: Lost `demo-lost-bag` / Found `demo-found-bag`
- **Cracked-Screen Phone (Delhi)**: Lost `demo-lost-phone` / Found `demo-found-phone`
- **Spectacles (Visakhapatnam)**: Lost `demo-lost-glasses` / Found `demo-found-glasses`

1. Start the server (`uvicorn app.main:app --port 8080`) and open `http://localhost:8080`.
2. Browse public items on `#/browse` (note `documents_ids` redacts photos and personal details).
3. In `#/my-report`, paste Report ID `1` + token `demo-lost-wallet` to view the agent timeline and match score breakdown.
4. Click **Verify ownership**, answer the private-detail questions, and copy the 6-digit handover PIN.
5. Switch to `#/finder`, enter the Match ID + 6-digit PIN with `demo-found-wallet` to confirm handover (`returned`).

## Limitations

- **No authentication / login**: Users identify with a display name and contact string; anyone knowing a display name can filter notifications/matches for that name.
- **Ephemeral storage on Cloud Run**: SQLite and uploaded images are stored in `/tmp`, which is ephemeral across container restarts and does not share state across multiple Cloud Run instances.
- **In-memory rate limiting**: Rate-limit buckets are per-process and reset on restart.
