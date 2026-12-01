# FINAL ACCEPTANCE CHECKLIST — BANK AI-UAT CHAT

Status codes:
- VERIFIED_PASS
- CONFIRMED_BUG
- NOT_VERIFIED
- DESIGN_LIMITATION
- DEFERRED_TO_FINAL_ACCEPTANCE

## VERIFIED_PASS

| Item | Evidence |
|---|---|
| Case Context Builder | `src/uat_chat/case_context.py`; D1 tests |
| Python Validator + independent Reviewer | `local_review.py`; production function tests |
| NEEDS_EVIDENCE reaches Reviewer | Chat-E Fix3 tests |
| One bounded Repair | `repair_controller.py`; `test_chat_repair_save_e2e.py` |
| review_execution binding | `memory.py`; `test_chat_review_replay_security.py` |
| Cross Run/Case/Proposal/SHA replay rejection | 6 security tests |
| Repair V2 → Save → Undo | `test_chat_repair_save_e2e.py` |
| Real Streamlit Save/Undo | `test_chat_streamlit_callbacks.py` |
| Pending draft excluded | `test_chat_excel_export_final.py` |
| Save export content | `test_chat_excel_export_e2e.py` |
| Undo re-export content | `test_chat_excel_export_e2e.py` |
| Save stale warning / re-export | `test_chat_excel_export_final.py` |
| Original Final SHA unchanged | isolated AppTest tests |
| Issue Repair Bridge adapter + controller closure | `tests/test_issue_repair_bridge.py` (6 tests) |
| Issue Repair Bridge budget transport (real bridge + fake HTTP) | `tests/test_issue_repair_bridge_transport.py` (2 tests) |
| Early Issue Escalation Gate 1 / Gate 2 | `tests/test_early_issue_escalation.py` (8 tests) |
| Issue Controller full commit (Bridge → candidate commit) | `tests/test_issue_controller_full_integration.py` (1 test) |
| Formal evidence Gate 2 negative checks (hash/run/req/field) | `tests/test_formal_evidence.py` (17 tests) |
| Reviewer Issue schema fields (required/optional/uncertainty) | `tests/test_reviewer_issue_schema.py` (3 tests) |
| field_scope_check default-deny (missing target_fields) | `test_issue_repair_bridge.py::test_missing_target_fields_is_default_denied` |
| field_scope_check unauthorized-field rejection | `test_issue_repair_bridge.py::test_unauthorized_field_change_is_rejected` |
| ZH↔EN UI text parity (labels switch, original content preserved) | `tests/test_ui_language_parity.py` (5 tests) |
| History readable but write-blocked while generating (UI + backend guard) | `tests/test_ui_history_readonly_during_generation.py` (3 tests) |
| ZH/EN generation entry language-independent; same pipeline command/env | `tests/test_ui_english_generation.py` (3 tests) |
| ZH/EN real worker/pipeline offline E2E (Fake LLM in subprocess, Excel persisted) | `tests/test_ui_english_generation_e2e.py` (2 tests) |
| Optional Risk Suggestion select + input + submit (same gate as mandatory) | `tests/test_optional_clarification_ui.py` (8 tests) |
| Optional clarification reaches Generator only after ANSWERED_VALID (`origin` preserved) | `tests/test_optional_clarification_pipeline.py` (6 tests) |
| Clarification ZH/EN system text parity, business IDs/questions unchanged | `tests/test_clarification_language_parity.py` (5 tests) |
| New-Run V1 acceptance: fresh 4-req doc parsed, mandatory/optional clarification, offline pipeline + Excel persisted | `tests/test_new_run_v1_acceptance.py` (5 tests) |
| History panel never blank: visible empty / no-selection notices, non-empty labels, stable Run-ID options | `tests/test_ui_history_visibility.py` (6 tests) |
| Full-site CJK `ui_t` coverage: 317/317 Chinese literals have `_UI_EN` English entries (0 missing) | `tests/test_ui_i18n_full_audit.py` (4 tests) |
| i18n contract: single entry, zh/en locale parity, no CJK in English, no locale drift | `tools/check_ui_i18n` + `tests/test_ui_i18n_contract.py` (8 tests) |
| UI state contract: unique/stable widget keys, history open/close, compact CSS safety | `tests/test_ui_state_contract.py` (9 tests) |

## FIXED_AND_VERIFIED (production bugs fixed this V1)

1. **ZH/EN UI text not switching** (`app.py::_uat_field_label`, history picker labels, history detail warnings/download labels; `src/uat_chat/ui.py` isolation message). Fixed to follow `ui_language`; original Requirement/Case content untouched. Verified by `tests/test_ui_language_parity.py`.
2. **History editable/cancel-generation while a generation is running** (`app.py::_render_historical_uat_cases_and_chats`). Fixed: edit-history button `disabled=is_generating` + bilingual read-only notice; backend `_restore_selected_history_run` guard retained (direct write callback blocked). Verified by `tests/test_ui_history_readonly_during_generation.py`.
3. **Optional Risk Suggestion had no submission path + mixed ZH/EN clarification text** (`app.py::_uat_render_preflight_panel`, `_uat_apply_preflight_answers`). Fixed: optional items get a checkbox + input and go through the same `validate_answers → build_validated_clarification_payload → filter_clarifications` gate (`origin=OPTIONAL_SUGGESTION`); invalid optional answers warn but never block; all clarification notices are bilingual. Verified by `tests/test_optional_clarification_*.py` and `tests/test_clarification_language_parity.py`.
4. **History panel rendered blank in the real browser** (`app.py::_render_historical_uat_cases_and_chats`). Root cause: the only explanatory text was `st.caption`, hidden by the default `ui_compact_demo` CSS. Fixed: visible `st.info` empty/no-selection notices, one forced re-scan on a stale empty index cache, explicit bilingual selectbox label; Run-ID identity unchanged. Verified by `tests/test_ui_history_visibility.py` (AppTest renders the picker in ZH/EN; real-browser automation unavailable → browser status NOT VERIFIED).

## LEGACY_ONLY

- `tests/test_run_20261109_fixes.py::test_02_renderer_shows_all_four_answers` — asserts an OLD Run's 02-page answer count (4) while the renderer shows "**业务回答：**" for every question with non-empty `answer` (old record had 6). New Runs leave AC/optional answers empty, so they are unaffected. Classified LEGACY_ONLY; production code and the test are left unchanged.

## CONFIRMED_BUG

None currently open in production code. (Two production bugs were found and fixed — see FIXED_AND_VERIFIED above.)

Note: two test-fixture defects were also found and fixed (not production bugs):
1. `tests/test_issue_repair_bridge*.py` fixtures omitted `detail.target_fields` (outdated Issue structure).
2. `tests/test_issue_controller_full_integration.py` registry used placeholder `content_sha256: "sha"`, now rejected by the Bridge's Gate-2 evidence re-verification (`_sanitize_react_evidence`). Fixture now computes the real SHA256.

No production guard, prompt, or validation rule was relaxed.

## NOT_VERIFIED

- Download payload byte equality / browser download.
- Cross-Run Excel export isolation.
- Discarded Draft export.
- Export file-lock failure and retry injection.
- Multi-case UI batch save/undo and conflict display.
- Add/Delete full UI behavior.
- Real model quality/Reviewer accuracy.

## DESIGN_LIMITATION

- Review records are SQLite server records, not cryptographic signatures.
- Reviewer summary is display metadata; save authorization uses stored decision/SHA fields.
- AI-new Add has no complete reviewed Save path.
- Export allows stale file download with warning; no forced block.

## DEFERRED_TO_FINAL_ACCEPTANCE

1. Full browser UI operation.
2. Real browser Excel download.
3. Discarded draft UI export.
4. All Undo stale-warning edge cases.
5. Draft-only operations and export staleness.
6. Multi-case batch UI save/undo/conflict dialogs.
7. Full H0–H4 model comparison.
8. Real model business quality.
9. Real model Reviewer accuracy.
10. Complete main Pipeline + new Agent E2E.
11. Skill Registry runtime effect.
12. Deployment/concurrency/load testing.

## Reacceptance Triggers

Any change to Generator, Reviewer, Validator, Repair, Memory, Actions, UI Callback, Excel Exporter, or review_execution schema requires rerunning the relevant tests above.

## Test Commands

```powershell
# 批次 A — Gate / Issue Bridge
.\.venv\Scripts\python.exe tests\test_early_issue_escalation.py -v
.\.venv\Scripts\python.exe tests\test_issue_controller_full_integration.py -v
.\.venv\Scripts\python.exe tests\test_reviewer_issue_schema.py -v
.\.venv\Scripts\python.exe tests\test_formal_evidence.py -v
.\.venv\Scripts\python.exe tests\test_issue_repair_bridge.py -v

# 批次 B — AI Chat / Excel 回归
.\.venv\Scripts\python.exe tests\test_history_panel_state.py -v
.\.venv\Scripts\python.exe tests\test_chat_repair_save_e2e.py -v
.\.venv\Scripts\python.exe tests\test_chat_ai_add_e2e.py -v
.\.venv\Scripts\python.exe tests\test_chat_excel_export_e2e.py -v
.\.venv\Scripts\python.exe tests\test_chat_excel_export_final.py -v
.\.venv\Scripts\python.exe tests\test_chat_streamlit_callbacks.py -v

# 批次 C — 中英文文案及历史只读专项
.\.venv\Scripts\python.exe tests\test_ui_language_parity.py -v
.\.venv\Scripts\python.exe tests\test_ui_history_readonly_during_generation.py -v
.\.venv\Scripts\python.exe tests\test_ui_english_generation.py -v

# 批次 D — 中英文真实 Worker/Pipeline 离线 E2E
.\.venv\Scripts\python.exe tests\test_ui_english_generation_e2e.py -v
```

> 离线执行：真实 LLM = 0，外部 HTTP = 0。
