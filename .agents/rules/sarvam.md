---
trigger: model_decision
description: "Rules for integrating Sarvam Vision, Saaras v4 STT, Sarvam 105B LLM, and Bulbul TTS."
---

# Sarvam AI Integration Rules

## Isolation & Resilience
- Isolate ALL Sarvam SDK and HTTP client logic inside `backend/app/services/sarvam.py`.
- Configure explicit request timeouts and structured, clean error handling (never leak raw stack traces or API keys to clients).
- Read `SARVAM_API_KEY` from the environment (`.env`). Never hardcode keys.

## Docs Verification First
- Always verify current endpoint URLs, model names, auth headers, and payload formats from official Sarvam AI documentation before writing client code. Never guess or rely on deprecated endpoints.

## Pipeline Responsibilities
- **Sarvam Vision**: Extract layout, field labels, input regions (`bbox`), checkboxes, radios, and signature lines from flat/scanned PDFs and printed form images.
- **Saaras v4 (STT)**: Configure for Indian code-mixed (Hinglish, etc.) and regional languages. Capture the detected spoken language so downstream generation and TTS match the user.
- **Sarvam 105B (LLM)**:
  - Normalize spoken answers from any Indian language into crisp, formal English suitable for official forms.
  - Power **One-Shot Ramble Mode** by extracting multiple fields simultaneously from a single messy transcript.
  - Power **"Explain This Field"** jargon explanations in plain Hinglish (what the term means and where to find it).
  - Always request **structured JSON output** and validate immediately with Pydantic v2 (retry once on validation failure).
- **Bulbul (TTS)**: Synthesize voice follow-ups and confirmations back in the user's detected spoken language (regional language mirroring).
