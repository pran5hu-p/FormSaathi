---
trigger: glob
globs: "backend/**/*.py"
description: "FastAPI, LangGraph, PDF/Image adapter, and signature stamping rules."
---

# Backend Rules (`backend/**/*.py`)

## API & Validation
- Use explicit **Pydantic v2** request and response models on all FastAPI endpoints.
- Keep route handlers thin under `backend/app/api/`; put orchestration in `backend/app/graph/`, external API clients in `backend/app/services/`, and document translators in `backend/app/adapters/`.
- Never hardcode credentials; load `SARVAM_API_KEY`, `DATABASE_URL`, and other settings via environment variables / `.env`.

## Adapter Pattern (`backend/app/adapters/`)
- All document translators MUST live in `backend/app/adapters/` and inherit from `FormAdapter` in `base.py`, implementing `extract()` and `fill()`.
- Phase 1 adapters:
  - `AcroFormAdapter`: interactive fillable PDFs (`pypdf`).
  - `ScannedPDFAdapter`: flat/scanned PDFs (`Sarvam Vision` + `reportlab` + `pypdf` overlay).
  - `ImageFormAdapter`: JPG/PNG printed forms (`Sarvam Vision` + `Pillow` text/checkbox/signature overlay).
- Browser/DOM automation (`WebDOMAdapter`) is **Phase 2** — do not implement in `backend/`.

## Canonical Schema & Coordinates
- Store `bbox` coordinates (`[x1, y1, x2, y2]` normalized `0.0–1.0`, plus 1-indexed `page`) on `FormField` so the frontend viewer can highlight and pulse exact regions on hover.
- Support field types: `text`, `date`, `number`, `checkbox`, `radio`, `signature`.
- Track field provenance via `source`: `vault`, `voice`, `manual`, `missing`, along with `confidence` (`0.0–1.0`), `source_snippet`, `is_reusable`, and `explanation`.
- Stamp saved canvas signatures cleanly onto signature bounding boxes while preserving aspect ratio and transparency.

## LangGraph Workflow
- LangGraph state MUST be strictly typed and checkpointed to support pausing and resuming at the HITL `interrupt` gate.
- LangGraph NEVER reads raw PDFs or images directly — it operates solely on `CanonicalFormSchema`.
- Only ask follow-up voice/text questions when `value is None` or `confidence < 0.75`.
