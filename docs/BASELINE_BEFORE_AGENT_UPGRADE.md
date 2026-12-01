# BANK AI-UAT Chat Baseline Before Phase 12

Baseline ID: `BANK_UAT_CHAT_BASELINE_BEFORE_PHASE12`

Captured: 2026-11-22 Asia/Shanghai

## Repository State

- Git repository: **NO**. `git status`/`git log` are unavailable.
- No commit SHA or branch can be recorded.
- Baseline uses SHA256 source manifest: `docs/baseline_manifest.json`.
- No source file was reset, cleaned, or overwritten to create this baseline.

## Runtime

- Python: 3.12.10
- Streamlit: 1.63.0
- openpyxl: 3.1.5

## Supported Models

- `hy4-preview` — H0–H4
- `glm-5.3` — H0–H3
- `deepseek-v4.1-flash` — H0–H2

## Current Verified Areas

- Case Context Builder with Formal Requirement Base and Formal AC.
- Python Validator + independent LLM Reviewer.
- Python NEEDS_EVIDENCE reaches Reviewer.
- One bounded Repair V2; no V3.
- review_execution service-side records and Proposal/Draft SHA binding.
- Replay rejection across Run, Case, Proposal, old SHA.
- Repair V2 → trusted review → Proposal → Save → Undo.
- accepted_revision_history after Save/Undo.
- Real Streamlit Chat Save/Undo controls via AppTest.
- Excel pending-draft exclusion, Save export, Undo re-export, stale warning and re-export.
- Original UAT_Final.xlsx unchanged in isolated tests.

## Known Gaps / Deferred

- Full browser click/download acceptance.
- Discarded-draft UI export case.
- Undo-specific stale warning edge cases.
- Draft-only operations not invalidating export.
- Multi-case batch UI save/undo and conflict dialogs.
- Full H0–H4 model comparison.
- Real model business quality and Reviewer accuracy.
- Complete main Pipeline + new Agent E2E.
- Skill Registry runtime effect.
- Deployment/concurrency/load testing.

## AI New Add Path

Current code:
- `generate_reply()` applies local review to `edit` only.
- AI `add` does not get a local review execution record.
- `apply_independent_proposal()` now requires trusted review for `add`.
- Therefore AI-new Add has **no legal reviewed Save path** yet.
This is recorded as a known gap for Phase 12/14, not silently bypassed.

## Safety Boundary

- No real API keys or secrets are included in the manifest.
- No historical Run or original Final Excel is modified by baseline creation.
