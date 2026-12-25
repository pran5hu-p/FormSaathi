# FormSathi — Architecture

> **Phase 1 Scope:** PDF forms (interactive AcroForms + flat/scanned PDFs) and Image forms (JPG/PNG photos of printed forms) only. Browser/DOM forms (`WebDOMAdapter`) are strictly Phase 2.

## End-to-End Flow

```mermaid
flowchart TD
    Upload["User Upload (PDF / JPG / PNG)"] --> AdapterIn["Input Adapter\n(AcroForm / ScannedPDF / ImageForm)"]
    AdapterIn --> Schema["CanonicalFormSchema\n(normalized fields + bbox + target_ref)"]
    Schema --> VaultFill["Profile Vault Auto-Fill\n(SQLite / Postgres)"]
    VaultFill --> Graph["LangGraph Checkpointed Workflow"]
    Graph --> Voice["One-Shot Ramble Mode / Voice Follow-up\n(Saaras v4 STT → Sarvam 105B LLM → Bulbul TTS)"]
    Voice -->|"Only ask when value is None\nor confidence < 0.75"| Graph
    Graph --> HITL["HITL Interrupt Gate: Triage & Review UI\n• Progress Bar (X/Y filled • A review • B missing)\n• Hover BBox Sync & Pulse\n• Signature Pad & Checkboxes/Radios\n• Live Vault Learning Prompt\n• '?' Jargon Explainer"]
    HITL -->|"Approve & Download"| AdapterOut["Output Adapter\n(consume validated schema only)"]
    AdapterOut --> Output["Filled PDF / Annotated Image"]
```

### Key Principles
- **Canonical Schema + Adapter Pattern**: LangGraph never touches raw PDFs or images. Every input normalizes into `CanonicalFormSchema`; every output consumes only the validated, HITL-approved schema.
- **Deterministic Boundaries**: Pydantic v2 validates backend API contracts and structured Sarvam 105B outputs. Zod validates frontend payloads.
- **Regional Language Mirroring**: Users can speak in Hindi, Tamil, Bengali, or Hinglish via Saaras v4. Sarvam 105B normalizes values into formal English for the form while Bulbul TTS responds in the user's spoken language.
- **Live Vault Learning**: Newly filled reusable fields prompt *"Save to Profile Vault for future forms?"* and persist to the Vault for future auto-fill.

## Form Adapters

| Adapter | Phase | Target Input | Extraction Method | Fill / Output Method |
| --- | --- | --- | --- | --- |
| `AcroFormAdapter` | Phase 1 | Interactive fillable PDFs | `pypdf` field inspection | `pypdf` form field & appearance updates |
| `ScannedPDFAdapter` | Phase 1 | Flat / scanned PDFs | Sarvam Vision layout + bbox detection | `reportlab` vector/signature overlay merged via `pypdf` |
| `ImageFormAdapter` | Phase 1 | JPG / PNG photos of printed forms | Sarvam Vision layout + bbox detection | `Pillow` text, checkbox/radio, and signature overlay |
| `WebDOMAdapter` | Phase 2 | Browser web forms (Chrome Extension) | DOM inspection & labeling | Content-script autofill (not built in Phase 1) |

## Planned API Endpoints

| Method | Endpoint | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Service liveness check (`{ "status": "ok" }`) |
| `POST` | `/api/forms/extract` | Upload PDF/image, route to matching Input Adapter, auto-fill from Vault, return `CanonicalFormSchema` |
| `POST` | `/api/forms/{id}/voice` | Process Ramble Mode or follow-up audio via Saaras v4 → Sarvam 105B multi-field update → Bulbul TTS reply |
| `POST` | `/api/forms/{id}/explain-field` | Return plain-Hinglish explanation of a bureaucratic field and where to find it |
| `POST` | `/api/forms/{id}/approve` | Resume HITL `interrupt`, persist newly learned reusable fields (if opted in), run Output Adapter, return filled file |
| `GET` / `PUT` | `/api/vault` | Read or update reusable user profile fields in the Profile Vault |
| `GET` / `PUT` | `/api/vault/signature` | Retrieve or save the user's transparent canvas signature image |
