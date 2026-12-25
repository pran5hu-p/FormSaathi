---
trigger: glob
globs: "frontend/**/*.{ts,tsx}"
description: "Next.js, Luma-inspired dark theme, Framer Motion, and HITL review UI rules."
---

# Frontend Rules (`frontend/**/*.{ts,tsx}`)

## Visual Theme (Luma-inspired Minimalist Dark UI)
- Deep matte obsidian background (`#111214` / `#131416`) with a very subtle soft plum/indigo ambient top-edge gradient glow.
- Elevated charcoal cards (`#1C1D20`) with crisp hairline borders (`rgba(255,255,255,0.08)`), rounded corners (`12px–16px`), generous whitespace, and zero visual clutter.
- Typography: crisp sans-serif (Geist / Inter), `#F5F5F7` primary text, `#8E9299` muted secondary text.
- Controls & semantic colors:
  - Segmented pill tabs (`#2A2C30` active pill).
  - High-contrast primary CTA buttons (`#FFFFFF` bg with `#111214` text — crisp Luma-style CTA).
  - Small amber/orange dot for active/live voice states.
  - Subtle green for `Vault`, violet for `Voice`, red/amber for `Missing` / review states.

## Smooth Motion
- Use `framer-motion` (or crisp CSS cubic-bezier transitions) for every hover, click, tab switch, modal/drawer open, and bounding-box pulse.
- Include subtle `scale(0.98)` press feedback, border brighten on hover, and smooth auto-scroll sync between review rows and the document viewer.

## HITL Review UI
- Top progress triage bar (`X/Y filled • A needs review • B missing`).
- Each field row displays:
  - Label + `?` jargon explainer button.
  - Editable input (or checkbox / radio / signature preview).
  - Source badge (`Vault`, `Voice`, `Manual`, `Missing`).
  - Confidence indicator.
  - Subtle `"Save to Vault"` toggle for newly learned reusable fields.
- Hovering any review row smoothly auto-scrolls and pulses the corresponding bounding box in the PDF/image viewer.
- **Never** expose raw JSON or internal `target_ref` values in the main UI.
- Provide an explicit `"Approve & Download Filled Form"` primary white button.

## Validation & Structure
- Use **Zod** to validate API responses and client-side form payloads against the canonical schema contract.
- Keep components modular under `frontend/src/components/` and API helpers under `frontend/src/lib/`.
