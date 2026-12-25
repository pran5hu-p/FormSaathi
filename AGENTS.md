# FormSathi — Master Agent Rules

## Product Summary
**FormSathi** is a voice-first, human-in-the-loop (HITL) AI form-filling assistant built for the **Sarvam Year-End AI Hackathon (Track 05: Stop Procrastinating)**. It eliminates the friction of tedious government, banking, education, and onboarding paperwork by turning static PDFs and printed form photos into guided, multilingual voice experiences that output ready-to-submit documents.

## Phase 1 Scope Lock
- **ONLY PDF forms** (interactive fillable AcroForms + flat/scanned PDFs) and **Image forms** (JPG/PNG photos of printed forms).
- **Input:** User uploads a PDF or image form.
- **Output:** Filled, downloadable PDF or annotated image.
- **Phase 2 (OUT OF SCOPE — do not build yet):** Browser forms / Chrome Extension (`WebDOMAdapter`). Only `extension/README.md` exists as a placeholder.

## Core & New Features
1. **Profile Vault Auto-Fill + Live Vault Learning**: Auto-fill known fields from the SQLite/Postgres Vault. When a user fills a brand-new reusable field (e.g., Blood Group, Emergency Contact), prompt *"Save to Profile Vault for future forms?"*.
2. **One-Shot "Ramble Mode"**: Users can record one messy 15–30s Hinglish/English voice note covering multiple details at once. Sarvam 105B extracts and fills multiple fields simultaneously, then only follows up on what is still missing.
3. **Regional Language Mirroring**: Speak in any Indian language (Hindi, Tamil, Bengali, etc. via Saaras v4) → auto-translate/normalize values into crisp formal English for the form → respond back in the user's spoken language via Bulbul TTS.
4. **"Explain This Field" Jargon Translator**: A `?` button next to every field (or asking *"iska matlab kya hai?"*) explains bureaucratic terms (e.g., Domicile, MICR, NOC) in plain Hinglish and tells the user where to find them.
5. **Built-in Signature Pad + Checkbox/Radio Auto-Detection**: Draw signature once on a canvas, save it to the Vault, and stamp it onto the signature line; detect and tick checkboxes/radio buttons cleanly.
6. **Confidence-Based Visual Triage**: Show a live progress bar (`7/9 filled • 1 needs review • 1 missing`). Hovering any review row smoothly auto-scrolls and pulses the corresponding bounding box in the PDF/image viewer.

## Core Architectural Rule: Canonical Schema + Adapter Pattern
- **LangGraph NEVER touches raw PDFs or images directly.**
- All input adapters (`AcroFormAdapter`, `ScannedPDFAdapter`, `ImageFormAdapter`) normalize uploaded forms into `CanonicalFormSchema`.
- All output adapters consume only the validated, HITL-approved `CanonicalFormSchema` to render the final filled PDF or annotated image.

## Deterministic Boundaries & HITL Gate
- **Backend:** Strict **Pydantic v2** request/response models and schema validation on every endpoint and LLM output.
- **Frontend:** Strict **Zod** validation for API payloads and form state boundaries.
- **Mandatory HITL Gate:** Always pause the LangGraph workflow at a checkpointed `interrupt` gate before generating the final downloadable file. Never auto-export without explicit user approval (`Approve & Download Filled Form`).

## Windows Environment Rules
- Use the backend virtual environment explicitly:
  - Python: `backend\.venv\Scripts\python.exe` (or `.venv\Scripts\python.exe` from `backend/`)
  - Pip: `backend\.venv\Scripts\pip.exe` (or `.venv\Scripts\pip.exe` from `backend/`)
- Never assume POSIX utilities (`rm -rf`, `grep`, `export`) or bash `&&` chaining in PowerShell 5.1.
- Never hardcode API keys or secrets. Always read configuration from `.env` (mirrored in `.env.example`).
