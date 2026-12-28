# FormSathi

> **Stop procrastinating on paperwork.** Speak naturally in your own language, let AI fill the boring boxes, review with one glance, and download a ready-to-submit PDF or image.

Built for the **Sarvam Year-End AI Hackathon — Track 05: Stop Procrastinating**.

---

## The Problem

Everyone puts off filling forms — hostel leave slips, college withdrawals (JoSAA), registration forms, tax schedules, bank requests, and printed applications. Why?

- Every form asks for the **same personal details** over and over.
- Printed photos and flat PDFs aren't editable.
- Bureaucratic terms (*Domicile, MICR, NOC, IFSC*) make you Google every other field.
- Typing on tiny boxes, resizing signatures, and checking alignment takes way too long.

## Our Solution

**FormSathi** is a **voice-first, human-in-the-loop (HITL) AI form-filling assistant**. Upload any **PDF form** (fillable AcroForm or flat/scanned) or **photo/image of a printed form** (JPG/PNG), ramble your details in English, Hinglish, or an Indian regional language, verify the highlighted boxes side-by-side, and download a cleanly filled document.

**Zero blind auto-submission:** FormSathi always pauses at a LangGraph `interrupt()` approval gate so you review every box before exporting.

---

## Key Features

| Feature | What it does (in plain English) |
| :--- | :--- |
| **One-Shot Ramble Mode** | Record a messy 15–28s voice note (or type) covering multiple details at once. Sarvam 105B fills every matching field in one pass and only asks for what's still missing. |
| **Regional Language Mirroring** | Speak in Hindi, Tamil, Bengali, Marathi, Telugu, Gujarati, Kannada, Malayalam, Punjabi, Odia, English, or Hinglish (`saaras:v4`). Values are normalized into crisp form text while replies speak back in your language (`bulbul:v4-flash`). |
| **Smart Hybrid Vision Routing** | Automatically detects the layout of uploaded form images:<br>• **Underline & prose forms** (e.g., JoSAA, leave forms) → `sarvam-vision-v1` OCR + exact pixel underline detection + `sarvam-105b` with row-major sorting and vertical-proximity guards.<br>• **Dense table / grid forms** (e.g., IRS Form 4562) → Sarvam Token Factory multimodal `gemma4` with a `0–1000` coordinate ruler + Pillow grid-cell snapping & grey-cell filtering. |
| **Profile Vault + Live Learning** | Auto-fills known details from your personal Vault on upload. Toggle **Save to Vault** on any newly filled field—or simply tell the AI by voice (*"add my blood group O+ to vault"*)—to reuse it on future forms. |
| **Multi-Signature Vault** | Draw and save multiple signatures (e.g., yours and a parent's), set a default, and switch signatures manually from a dropdown or by asking the AI. |
| **"Explain This Field" (`?`)** | Click `?` next to any field for a plain-language explanation of bureaucratic jargon and where to find it, plus one-click voice playback (cached so repeated listens are instant). |
| **Visual Triage & Draggable Boxes** | Live progress bar, color-coded bounding boxes (**Vault**, **Voice**, **Manual**, **Missing**), click-to-scroll sync from field row to document, and **drag-to-reposition** boxes if you ever want to nudge placement. |
| **Form History & Per-User Isolation** | Every user has their own account (Argon2 + JWT), private Vault, signatures, and downloadable History of past forms. |
| **Persistent HITL Checkpointing** | Built on **LangGraph** with `AsyncSqliteSaver` (local) / `AsyncPostgresSaver` (Neon Postgres). Even if the server restarts mid-form, your paused review session survives. |

---

## How It Works (Architecture)

FormSathi uses a **Canonical Schema + Adapter Pattern** so LangGraph **never touches raw PDFs or images directly**.

```mermaid
flowchart LR
    U[PDF / Image Upload] --> A[Input Adapters\nAcroForm · ScannedPDF · ImageForm]
    A --> S[CanonicalFormSchema\nPydantic v2]
    S --> V[LangGraph: Vault & Signature Fill]
    V --> R[LangGraph: Voice / Text Ramble\nSaaras v4 + Sarvam 105B]
    R --> G{HITL interrupt Gate\nHuman Review & Drag Boxes}
    G -->|Approve & Download| O[Output Adapter\nFilled PDF / Annotated Image]
```

1. **Input Adapters** normalize fillable PDFs, scanned PDFs, and JPG/PNG photos into one standard `CanonicalFormSchema`.
2. **LangGraph Workflow** runs with a user-scoped `thread_id` (`{user_id}:{form_id}`):
   - Auto-fills matching Vault facts and default signature.
   - Processes voice/text updates via **Ramble Mode** (deterministically recomputing `still_missing` so partial updates never confuse completed fields).
   - **Pauses** at a persistent `interrupt()` gate until you click **Approve & Download**.
3. **Output Adapters** render only the validated, approved schema back onto the original PDF or image.

---

## How Sarvam AI Powers FormSathi

Every AI step uses **one shared keep-alive `httpx.AsyncClient`** and a single `SARVAM_API_KEY`:

| Capability | Sarvam Model / Service | Endpoint |
| :--- | :--- | :--- |
| **Speech-to-Text** | `saaras:v4` | `POST /speech-to-text` |
| **Reasoning & Extraction** | `sarvam-105b` | `POST /v2/chat/completions` |
| **Text-to-Speech** | `bulbul:v4-flash` (`ishita_enhi_companion`) | `POST /text-to-speech` |
| **OCR & Layout Parsing** | `sarvam-vision-v1` (async job) | `POST /doc-ai/v1/job/parse` |
| **Multimodal Grid Vision** | `gemma4` (Sarvam Token Factory) | `POST /v2/chat/completions` |

### Engineering Optimizations Built In
- **Slim `/voice` Schemas:** Strips signatures and (on 15+ field forms) omits already-filled fields unless correction intent is detected—cutting tokens and latency.
- **Adaptive Token Budget & Retries:** Scales `max_tokens` and `reasoning_effort` based on form size, relative dates (*kal / parso / tomorrow*), and corrections—up to 4 smart retries.
- **Persistent Explanation Cache:** Stores non-fallback `?` jargon explanations in SQL (`explanation_cache`) so repeated lookups across forms skip the LLM.
- **Capped TTS Audio Cache:** Caches synthesized WAV clips by `(language, text)` hash in `data/tts_cache/` (auto-evicting oldest past 50 files) and skips TTS entirely when muted.
- **Strict Validation Boundaries:** Pydantic v2 on the backend, Zod on the frontend.

---

## Quick Start (Local Development)

### Prerequisites
- Python 3.11+
- Node.js 18+
- A **Sarvam AI API key** (optional — without it, FormSathi runs in deterministic local mock mode so you can still explore the UI)

### 1. Backend Setup (FastAPI + LangGraph)

**Windows PowerShell:**
```powershell
cd backend
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
Copy-Item .env.example .env
# Add your SARVAM_API_KEY in backend\.env
.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
```

Health check: `http://localhost:8000/api/health`

### 2. Frontend Setup (Next.js)

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local
# NEXT_PUBLIC_API_BASE_URL=http://localhost:8000
npm run dev
```

Open **`http://localhost:3000`** in your browser.

---

## 60-Second Judge Demo Flow

1. **Sign up** with any email (creates your isolated Vault, Signature store, and History).
2. Go to **Vault** to add a couple of details (or select your preferred explanation language) and draw a signature in the **Signature** tab.
3. Upload a **PDF** or **printed form image** (e.g., a leave form, JoSAA withdrawal form, registration form, or sample generated by `backend/scripts/make_sample_form.py`).
4. Watch **Vault auto-fill** + **smart bounding-box detection** highlight every field.
5. Click the **mic** and ramble in Hinglish/English:
   > *"Mera naam Aarav hai, room 204, leave kal se parso tak, aur blood group O+ vault me save kar dena."*
6. Click **`?`** on any confusing field → read and **Listen** to the plain-language explanation.
7. Optionally **drag** any highlight box to fine-tune placement, pick a signature from the dropdown, and click **Approve & Download Filled Form**.
8. Switch to **History** to re-download any past form anytime.

---

## Deployment & Database

FormSathi works with **zero extra object storage (no S3/R2 needed)**:

- **Local dev (default):** Uses SQLite (`backend/data/formsathi.db` + `backend/data/langgraph_checkpoints.sqlite`).
- **Production (Render + Neon Postgres):** Just set `DATABASE_URL=postgresql+asyncpg://...` and `JWT_SECRET_KEY` (required when `APP_ENV=production`).
  - Uploaded form bytes live in `forms.file_bytes` (`BLOB` / `BYTEA`, capped by `MAX_UPLOAD_MB=10`).
  - Signatures live in `user_signatures` (`BLOB` / `BYTEA`).
  - LangGraph automatically switches to `AsyncPostgresSaver` (Neon-pooler safe with `prepare_threshold=0`).
  - Frontend points `NEXT_PUBLIC_API_BASE_URL` to your deployed backend.

---

## Project Structure

```text
FormSaathi AI/
├── backend/
│   ├── app/
│   │   ├── adapters/       # AcroFormAdapter, ScannedPDFAdapter, ImageFormAdapter
│   │   ├── api/            # auth, forms, vault FastAPI routes
│   │   ├── graph/          # LangGraph workflow + persistent HITL interrupt gate
│   │   ├── schemas/        # CanonicalFormSchema (Pydantic v2)
│   │   ├── services/       # Sarvam AI client, SQLAlchemy DB, auth, caches
│   │   ├── config.py       # Env & DB normalization
│   │   └── main.py         # FastAPI app + lifespan startup/shutdown
│   ├── scripts/            # Sample fillable PDF generator
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   └── src/
│       ├── app/            # Next.js App Router (zen minimalist dark UI #0E0E10)
│       ├── components/     # AppShell, DocumentViewer, ReviewPanel, VaultView,
│       │                   # SignaturePadView, HistoryView, AuthView
│       └── lib/            # api.ts (auth fetch helper), schemas.ts (Zod)
├── extension/              # Phase 2 placeholder (Chrome Extension WebDOMAdapter)
├── ARCHITECTURE.md
└── README.md
```

---

## Roadmap (Phase 2)

- **Browser Form Auto-Fill (`WebDOMAdapter`):** Chrome Extension placeholder in [`extension/README.md`](./extension/README.md) to fill live Google Forms, government portals, and web checkouts using the same `CanonicalFormSchema` and Vault.
- **More Form Layouts:** Enhanced checkbox/radio box detection and multi-page form batching.

---

## Team & Hackathon

Built for the **Sarvam Year-End AI Hackathon — Track 05: Stop Procrastinating**.
Powered by **Sarvam AI**, **LangGraph**, **FastAPI**, **SQLAlchemy**, and **Next.js**.
