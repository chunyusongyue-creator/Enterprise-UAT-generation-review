# Bank AI UAT V2 — Offline Test Index

Updated: 2026-11-27 (Asia/Shanghai). This index is the canonical map of test assets;
it does not re-run the suite and does not replace actual execution evidence.

## 1. Summary

| Item | Value |
|---|---|
| Discovered formal test files | **136 Python + 1 Node** (`tests/test_log_localization.mjs`) |
| Test helper files | `tests/offline_ai_main_runner.py`, `tests/offline_resume_launcher.py`, `tests_v2/fake_pipeline_worker.py` |
| AST-counted test methods in `tests/` | **761** (static discovery; not all re-executed) |
| `tests_v2/test_run_isolation.py` | 19 methods, last run 19/19 PASS |
| Recovered Session tests | 2 files (`test_react_beyond_three_tools.py`, `test_scoring_worker_offline.py`) |
| New Session log test | `tests/test_log_localization.mjs` (Node: fixed-log/bytes i18n + estimate-card parsing) |
| Unified runner | `run_offline_tests.ps1` |
| This index | `docs/OFFLINE_TEST_INDEX.md` |
| Recovery report | `docs/OFFLINE_TEST_RECOVERY_REPORT.md` |

The 737 count is static discovery from AST; it is **not** a claim that all 737
have been re-executed. Only the tests listed under “last execution evidence” were
run in the current Session.

## 2. Key tests and evidence

| Test path | Category | Purpose | Execution | Last known result |
|---|---|---|---|---|
| `tests/test_governed_repair_real_worker.py` | Official-path production contract | Unified 3-round Governed Repair Agent on the real `ai_main`/graph/Final Gate/Excel path: initial PASS, Round 3 PASS, no Round 4, Batch Size 5, Gate1 SKIP/INVESTIGATE, real `read_requirement` tool, Gate refusal, isolated FALSE, legal rollback, over-scope rejection, Batch-Repair Stop/Resume, ReAct-stage Stop/Resume, budget cap, checkpoint failure, env=1 no extra Repair, CodeBuddy CLI + ReAct Fake same contract | `.\run_offline_tests.ps1 -File tests/test_governed_repair_real_worker.py` | PASS 12/12 (2026-11-27) |
| `tests/test_governed_repair_core.py` | Official-path production contract | Gate1 decisions, Gate2 authorization binding, scope rejection, PASS/FALSE/NEED HUMAN classification, rollback, Formal AC tool, unverified-ref rejection | `.\run_offline_tests.ps1 -File tests/test_governed_repair_core.py` | PASS 11/11 (2026-11-27) |
| `tests/test_governed_repair_api.py` | V2 API read model | `repair.events` no longer empty; non-BANK `enhancement_integrity` paths; classification/rounds; old Run compatibility; Cases map | `.\run_offline_tests.ps1 -File tests/test_governed_repair_api.py` | PASS 4/4 (2026-11-27) |
| `tests/test_governed_repair_bank_worker.py` | BANK_V1 real Worker | BANK Formal AC identity → Registry → Gate1 → ReAct → Gate2 → 3 rounds → classification → Final Gate → Excel; real AC refs, no NO_FORMAL_AC fallback, no Round 4 | `.\run_offline_tests.ps1 -File tests/test_governed_repair_bank_worker.py` | PASS 1/1 (2026-11-27) |
| `tests/test_governed_repair_api_http.py` | FastAPI contract | History detail/list, classification/rounds, artifact downloads, Excel export, Cases classification, old Run compatibility | `.\run_offline_tests.ps1 -File tests/test_governed_repair_api_http.py` | PASS 2/2 (2026-11-27) |
| `tests_v2/test_preflight_retry_recovery.py` | Preflight retry / optional gate | A optional-only empty; B mandatory valid; C optional rejected ignored; D/E/F repeated mandatory error keeps form/drafts then valid retry; G explicit source generation; H API rejects unresolved; I re-read restores question/draft; legacy all_questions-only payload | `python tests_v2/test_preflight_retry_recovery.py` | PASS 8/8 (2026-11-27) |
| `tests/test_bank_validator_repair_wiring.py` | BANK evidence → repair wiring | Validator NEEDS_EVIDENCE creates a Gate1 issue; approved clarification binds to Formal AC; Gate1 INVESTIGATE; missing evidence never becomes FALSE | `.\run_offline_tests.ps1 -File tests/test_bank_validator_repair_wiring.py` | PASS 2/2 (2026-11-27) |
| `tests_v2/test_run_summary_snapshot.py` | History summary snapshot | COMPLETED_WITH_REVIEW saves complete summary; model/formal AC/validator V1+V2/tokens/classification; totals exclude double-counted reasoning | `.\run_offline_tests.ps1 -File tests_v2/test_run_summary_snapshot.py` | PASS 1/1 (2026-11-27) |
| `tests/test_duplicate_delete_repair_routing.py` | Duplicate delete protection routing | Safe delete preserves coverage; protected delete builds a Gate1 issue; a pure delete stays NEED_HUMAN; an explicit legal rewrite scope reaches Gate1 repair; AC denominator unchanged | `.\run_offline_tests.ps1 -File tests/test_duplicate_delete_repair_routing.py` | PASS 4/4 (2026-11-28) |
| `tests/test_duplicate_delete_real_worker.py` | Real Worker duplicate delete | AC-protected AI-TC-001/008 cannot bypass Gate1; Gate1 NEED_HUMAN; no Batch Repair; 10 PASS/2 NEED_HUMAN; Excel retained | `.\run_offline_tests.ps1 -File tests/test_duplicate_delete_real_worker.py` | PASS 2/2 (2026-11-28) |
| `tests_v2/test_run_isolation.py` | V2 / concurrency / workspace | Run isolation, Fake Worker queue, stop, logs, display name, Draft ID restore, human/audit/quality, PASS/NEED HUMAN save | `python tests_v2/test_run_isolation.py` | 19/19 PASS (2026-11-27; P also asserts log total_bytes) |
| `tests/test_graceful_generator_real_worker.py` | Real Generator batches / checkpoint failure | 8-batch fixture: batch_001 saved, batch_002 blocked, actual Resume skips batch_001 and completes; plus injected success-checkpoint OSError: batch_002 not success, batch_003 not started, Resume re-executes only batch_002 | `python -m unittest discover -s tests -p test_graceful_generator_real_worker.py -v` | PASS 2/2 (2026-11-27) |
| `tests/test_graceful_enhancement_real_worker.py` | Real Enhancement groups | 9-batch fixture: batch 1 saved, no Generator start, Resume skips batch 1 and continues batch 2 | `python tests/test_graceful_enhancement_real_worker.py` | PASS 1/1 (2026-11-27) |
| `tests/test_graceful_react_real_worker.py` | Real ReAct | Bounded ReAct trace saved, Worker exits, Resume skips AI only for a validated complete current-Run trace; malformed/foreign trace rejected | `python tests/test_graceful_react_real_worker.py` | PASS 2/2 (2026-11-27) |
| `tests/test_graceful_repair_real_worker.py` | Real Repair | Repair checkpoint saved, Worker exits, Resume skips Repair AI and does not repeat the group | `python tests/test_graceful_repair_real_worker.py` | PASS 1/1 (2026-11-27) |
| `tests/test_concurrency_harness_smoke.py` | Cross-process concurrency | Base 4/4 PASS (historical); concurrent Stop A/Resume now stops through the formal Stop API. The harness keeps a private `_web_scheduler.json` so a live UI API process cannot promote its Runs with a non-harness environment | `python -m unittest discover -s tests -p test_concurrency_harness_smoke.py -k test_stop_a_does_not_stop_b_and_resume_a -v` | PASS 1/1 (2026-11-27 14:19; base 4/4 remains historical) |
| `tests/test_formal_stop_api.py` | Formal Stop API | Live Run accepted after its queue entry was lost/failed, graceful marker written for that Run only, forced kill never called, unknown/stale identity still 409 | `.\run_offline_tests.ps1 -File tests/test_formal_stop_api.py` | PASS 5/5 (2026-11-27) |
| `tests/test_stop_all_resume_integration.py` | Real-Worker Stop/Resume integration | CodeBuddy Stop with CLI in flight (checkpoint + CLI/worker exit + slot release + Resume), 3-Run Stop All with separate recovery and History list/detail/export/download | `.\run_offline_tests.ps1 -File tests/test_stop_all_resume_integration.py` | PASS 3/3 (2026-11-27; two real-Worker scenarios + fail-closed harness case, executed as 1/1 each) |
| `tests/test_ac_subbatch_checkpoint.py` | Checkpoint protection | Isolated AC sub-batch checkpoints, corrupt/partial checkpoint, injected checkpoint write failure is not resume success and previously saved batches stay intact | `python -m unittest discover -s tests -p test_ac_subbatch_checkpoint.py -v` | PASS 11/11 (2026-11-27) |
| `tests/test_concurrency_identity_capacity.py` | Concurrency identity / capacity | Per-launch job identity while the legacy global pointer moves (A–D), `job_for_run` live/newest preference, `promote` follows the configured limit (1–4) and counts poisoned/lost live entries so a queued Run never starts as limit+1 | `.\run_offline_tests.ps1 -File tests/test_concurrency_identity_capacity.py` | PASS 9/9 (2026-11-27) |
| `tests/test_scheduler_stale_reclaim.py` | Scheduler recovery | Starting/running no-PID grace, dead worker reclaim, live worker preserved, sync releases stale slot | `python tests/test_scheduler_stale_reclaim.py` | PASS 14/14 (2026-11-27) |
| `tests/test_graceful_stop_real_worker.py` | Real Worker stop | Real ai_main subprocess + Fake OpenAI: Reviewer batch 1 saved, worker exits, actual Resume skips batch 1 and starts batch 2 | `python tests/test_graceful_stop_real_worker.py` | PASS 1/1 (2026-11-27) |
| `tests/test_graceful_stop_offline.py` | Graceful stop control | Run-scoped marker, no immediate kill, Stop All pauses queue instead of cancelling | `python tests/test_graceful_stop_offline.py` | PASS 5/5 (2026-11-27) |
| `tests/test_active_timing_offline.py` | Task timing | Queued/clarification/pause exclusion, multi-resume accumulation, no double count | `python tests/test_active_timing_offline.py` | PASS 3/3 (2026-11-27) |
| `tests/test_log_localization.mjs` | Frontend / Logs | Fixed log labels EN/ZH, byte-count fallback, and Workbench estimate-card parsing/localized duration; business/IDs preserved | `node --experimental-strip-types tests/test_log_localization.mjs` | PASS (2026-11-27) |
| `tests/test_react_beyond_three_tools.py` | ReAct | Recovered: 4 tools then final summary, no fixed 3 cap | `python tests/test_react_beyond_three_tools.py` | PASS (2026-11-27, actual Session recovery) |
| `tests/test_scoring_worker_offline.py` | Scoring | Worker mapping/DeepSeek metadata plus manual Excel missing-dimension read (3 cases), internal AI Excel (11), multi/blank sheets, no-case explicit failure, Fake scoring results | `python tests/test_scoring_worker_offline.py` | PASS 6/6 (2026-11-27) |
| `tests/test_ai_main_offline_e2e.py` | Pipeline / production parity | Real `ai_main.py`, Fake LLM boundary | `python tests/test_ai_main_offline_e2e.py` | PASS (historical Session run) |
| `tests/test_dual_path_pipeline_e2e.py` | Pipeline / Requirement | Real Guard/Generator/Validator/Reviewer/Final Gate; dual clarification paths | `python tests/test_dual_path_pipeline_e2e.py` | 4/4 PASS (historical Session run) |
| `tests/test_ai_main_direct_client_e2e.py` | Direct API | Real DirectAPIClient boundary | `python tests/test_ai_main_direct_client_e2e.py` | PASS (historical Session run) |
| `tests/test_ai_main_codebuddy_client_e2e.py` | CodeBuddy | Real CodeBuddyClient + Fake CLI boundary | `python tests/test_ai_main_codebuddy_client_e2e.py` | PASS (historical Session run) |
| `tests/test_final_gate.py` | BANK_V1 / Final Gate | Final Gate decisions, including V2 PASS must not hide V1 evidence NEEDS | `python -m unittest ...` / file | PASS (module run in Session) |
| `tests/test_chat_repair_save_e2e.py` | AI Chat | Real Generator/Reviewer repair chain; NEEDS_EVIDENCE cannot ordinary-save | `python tests/test_chat_repair_save_e2e.py` | PASS (new audit contract) |
| `tests/test_ui_english_generation_e2e.py` | Real Worker + Fake SDK | Real `pipeline_worker.py` → `ai_main.py` child; sitecustomize Fake SDK | `python tests/test_ui_english_generation_e2e.py` | Historical PASS; not re-run in this task |
| `tests/test_language_wiring_local_reviewer.py` | Prompt/Language | Local reviewer language wiring | file direct | Historical/feature-specific; not re-run in this task |
| `tests/test_language_wiring_repair_stages.py` | Prompt/Language | Legacy Extra Repair prompt-stage language wiring; production entry point retired, class skipped with `LEGACY_EXTRA_REPAIR_RETIRED` | file direct | SKIPPED (2026-11-27; unified agent coverage in `test_governed_repair_real_worker.py`) |
| `tests/test_language_wiring_run_resume.py` | Prompt/Language | Resume language wiring | file direct | Historical/feature-specific; not re-run |
| `tests/offline_resume_launcher.py` | Helper | Real resume launcher with Fake boundary | used by related tests | Helper, not a test itself |

### Governed Repair acceptance commands (2026-11-27)

```powershell
.\run_offline_tests.ps1 -File tests/test_governed_repair_core.py       # 11/11 PASS
.\run_offline_tests.ps1 -File tests/test_governed_repair_real_worker.py # 12/12 PASS
.\run_offline_tests.ps1 -File tests/test_governed_repair_bank_worker.py # 1/1 PASS
.\run_offline_tests.ps1 -File tests/test_governed_repair_api.py        # 4/4 PASS
.\run_offline_tests.ps1 -File tests/test_governed_repair_api_http.py   # 2/2 PASS
.\run_offline_tests.ps1 -File tests/test_scheme_c_batch_rounds_real_worker.py # 1/1 PASS
.\run_offline_tests.ps1 -File tests/test_repair_loop_controller.py     # 8/8 PASS
.\run_offline_tests.ps1 -File tests/test_repair_review_audit.py        # 2/2 PASS
.\run_offline_tests.ps1 -File tests/test_final_gate.py                 # 23/23 PASS
.\run_offline_tests.ps1 -File tests/test_issue_controller_full_integration.py # 1/1 PASS
```

Evidence logs: `test_artifacts/offline/governed_core_final.log`,
`test_artifacts/offline/final_test_governed_repair_real_worker.log`,
`test_artifacts/offline/bank_governed_worker.log`,
`test_artifacts/offline/governed_http_api.log`,
`test_artifacts/offline/governed_api_runner2.log`,
`test_artifacts/offline/reg_scheme_c.log`,
`test_artifacts/offline/reg_controller.log`,
`test_artifacts/offline/reg_review_audit.log`,
`test_artifacts/offline/reg_final_gate.log`.
Consolidated real-Worker acceptance artifacts (Round 3 PASS / FALSE isolation /
legal rollback) are under
`test_artifacts/offline/governed_acceptance_evidence/` (`summary.json` + per
scenario classification/rounds/state/repair history/Excel).
Frontend: `frontend_typecheck_final.log` PASS and `frontend_build.log`
PASS (`dist/assets/index-Dffbi45y.js`). Browser remains `BROWSER_NOT_TESTED`.

## 3. Test categories

- **A. Requirement & Clarification (34 files)** — extraction, Base/Enhanced,
  Gap Analyzer, Required/Optional clarification, AC identity, coverage feedback,
  Issue Controller, preflight.
- **B. Pipeline & Generation (37 files)** — ai_main, batch/checkpoint,
  Generator, Reviewer, Repair, Final Gate, Excel, Resume, production E2E.
- **C. BANK_V1 / Evidence (9 files)** — Validator V1/V2, evidence registry,
  case evidence, traceability, issue budgets, security basics.
- **D. ReAct (1 recovered formal file + ReAct assertions inside
  `test_bank_v1.py`/`test_bank_ai_security_basics.py`)** — tool allowlist,
  observations, final summary, >3 tools, security.
- **E. Client / Prompt / Skill / Language (6 files)** — Direct API, CodeBuddy,
  Skill loader/wiring, language parity.
- **F. AI Chat / Draft (3 files)** — add/edit/repair, prompts, demo assistant.
- **G. Workspace / Human / Version (5 files)** — run ID lifecycle, history
  workspace, human supplement, persistence.
- **H. UI / Frontend Contract (7 files)** — i18n, residue, history visibility,
  state/Tooltip contracts.
- **I. Concurrency / Logs / Safety (4 files)** — run isolation, atomic writes,
  resume lifecycle, launch identity/capacity.
- **J. Scoring / Evaluation (1 recovered file + evaluation tests in category A/B)**
  — scoring worker, version/hash metadata, fallback, job-local outputs.

The exact file lists are in Appendix A; the category counts may classify a file
by its primary purpose only.

## 4. Test evidence layers (do not conflate)

| Layer | Example | Proves | Does not prove |
|---|---|---|---|
| Unit | `test_ac_identity.py` | Function-level rules | Real Worker/model behavior |
| Fake Worker | `tests_v2` scheduler tests | Queue/stop/isolation logic | Real `ai_main` concurrency |
| Real Worker + Fake SDK/CLI | `test_ui_english_generation_e2e.py`, direct/CodeBuddy E2E | Real subprocess/production wiring up to SDK/CLI boundary | Real provider behavior |
| Real FastAPI production chain | `ai_main` E2E + direct paths | API→worker→ai_main→client construction | External service correctness |
| Browser E2E | not executed | Real UI interactions | — (NOT_TESTED) |
| Real external model | not executed | Provider/service behavior | — (NOT_TESTED) |

## 5. Commands

```powershell
# list only; starts nothing
.\run_offline_tests.ps1 -List

# one group
.\run_offline_tests.ps1 -Group react
.\run_offline_tests.ps1 -Group v2

# one file
.\run_offline_tests.ps1 -File tests/test_react_beyond_three_tools.py
.\run_offline_tests.ps1 -File tests/test_log_localization.mjs

# direct Node-only command for the display-layer test
node --experimental-strip-types tests/test_log_localization.mjs

# full regression only with explicit opt-in
.\run_offline_tests.ps1 -All
```

The runner writes `summary.txt` and captured output under
`test_artifacts/offline/run_<timestamp>/`. It does not select `-All` by default,
and it excludes `test_real_llm_semantics_only.py` from `-All` to avoid accidental
real model calls.

Current saved evidence (latest first; older PASS entries remain historical):

- `test_artifacts/offline/scheme_c_batch_rounds.log` — real Worker batch Round 1+2, controller state, no Round 3 (PASS 1/1).
- `test_artifacts/offline/repair_real_worker_regression.log` — existing repair stop/resume regression PASS.
- `test_artifacts/offline/repair_loop_controller.log` — governed repair controller 8/8.
- `test_artifacts/offline/repair_escalation_batch_guard.log` — early escalation regression 8/8 after batch-round safety guard.
- `test_artifacts/offline/repair_controller_batch_guard.log` — issue controller full integration 1/1.
- 	est_artifacts/offline/p0_bankv1_formal_ac.log — BANK_V1 real-Worker Formal AC chain PASS 1/1.
- 	est_artifacts/offline/p0_generator_api_resume.log — checkpoint failure + formal API Resume PASS 1/1.
- `test_artifacts/offline/final_stop_resume.log` — concurrent Stop A/Resume PASS 1/1 on the exact final code (57.6 s).
- `test_artifacts/offline/final_identity.log` — concurrency identity/capacity 9/9 on the exact final code.
- `test_artifacts/offline/run_20261127_141904/summary.txt` — formal Stop API 5/5 via the canonical runner on the final code.
- `test_artifacts/offline/run_20261127_141900/summary.txt` — concurrency identity/capacity 9/9 via the canonical runner (limits 1–4, C queued, poisoned/lost entry, pointer moves, cheap liveness pre-filter).
- `test_artifacts/offline/stop_final_evidence_20261127_141918/summary.json` — concurrent Stop A/Resume PASS 1/1 on the final code; live capture of `<run>.graceful` and the same Run's `final_pipeline_status.json` = `PAUSED_RESUMABLE`; no `.stop` hard marker; the Worker exited rc=0 and the Resume job completed rc=0.
- `test_artifacts/offline/stop_final_evidence_run.log` — same final evidence run (58.4 s).
- `test_artifacts/offline/stop_resume_shared_queue_unsafe_fail.log` — failure evidence that a live UI API process sharing `output/_web_scheduler.json` launched a test Run with its own (non-harness) environment; this is why the harness now uses a private scheduler state file. The leaked Worker was terminated and its Run folder removed.
- `test_artifacts/offline/graceful_stop_final.log` — graceful stop controls 5/5 on the final code.
- `test_artifacts/offline/stale_reclaim_final.log` — stale job reclaim 14/14 on the final code.
- `test_artifacts/offline/v2_concurrency_queue_after_fix.log`, `v2_global_stop_after_fix.log` — targeted V2 queue-isolation/global-stop tests PASS.
- `test_artifacts/offline/stop_409_reproduction_before_fix.log` — pre-fix reproduction: queue entry `failed/LAUNCH_FAILED`, live job, graceful stop raises, legacy `stop_task` entered, 409 STOP_REFUSED.

- `test_artifacts/offline/run_20261127_045239/summary.txt` — ReAct recovery 1/1.
- `test_artifacts/offline/run_20261127_045243/summary.txt` — scoring recovery 1/1.
- `test_artifacts/offline/run_20261127_054320/summary.txt` — Node log i18n + bytes + estimate card 1/1.
- `test_artifacts/offline/run_20261127_060908/summary.txt` — active timing 3/3.
- `test_artifacts/offline/run_20261127_062446/summary.txt` — graceful stop controls 3/3 (historical).
- `test_artifacts/offline/run_20261127_102914/summary.txt` — Reviewer stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_103613/summary.txt` — Generator multi-batch stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_103823/summary.txt` — Enhancement group stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_104653/summary.txt` — Selective Repair stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_104216/summary.txt` — ReAct bounded stop + Resume 1/1 (historical).
- `test_artifacts/offline/run_20261127_104739/summary.txt` — ReAct validation + stop/resume 2/2.
- `test_artifacts/offline/run_20261127_110923/summary.txt` — cross-process Direct+CodeBuddy overlap smoke 1/1.
- `test_artifacts/offline/run_20261127_121500/summary.txt` — fail-closed guard PASS; process exit 1 was PowerShell stderr handling, unittest OK.
- `test_artifacts/offline/run_20261127_124553/summary.txt` — stale job reclaim 14/14 PASS.
- `test_artifacts/offline/run_20261127_131000/summary.txt` — basic cross-process concurrency 4/4 PASS.
- `test_artifacts/offline/run_20261127_132200/summary.txt` — concurrent Stop A/Resume FAIL (409 STOP_REFUSED); superseded by the 13:52/13:53 PASS after the Stop-path fix.
- `test_artifacts/offline/run_20261127_113035/summary.txt` — earlier three-Run queue failure evidence.
- `test_artifacts/offline/run_20261127_102843/summary.txt` — graceful controls incl. Resume API marker clear 5/5.
- `test_artifacts/offline/run_20261127_060400/summary.txt` — Node logs/estimate 1/1.

Historical recent raw log (read-only): `data/output/pipeline_jobs/3eb1658ae39a44e5b7c7bcafff11b1c0/pipeline.log`,
35,353 bytes, SHA-256 `56dd1a6f6b0c86401abb38e215c4c2b4c7bfee0dd253b9525589fc5ba71689c0`
(mtime unchanged; only display conversion applies).

## 6. Production-to-test mapping

| Change area | Run |
|---|---|
| Requirement Extraction / Gap / Clarification | group `requirement` |
| Validator / Evidence / Final Gate | group `bank` + `tests/test_final_gate.py` |
| ReAct | group `react` |
| AI Chat / Draft / rounds / NEED HUMAN | group `ai_chat` + `tests_v2` R/S/T/U/W/Y |
| Client Factory / Prompt / Skill | groups `direct_api` + `codebuddy` |
| Scheduler / Worker / concurrency / Stop / Resume | group `concurrency` + `v2` |
| Workspace / human / version / quality | group `workspace` + `v2` |
| Logs | `tests_v2` P + `test_ui_history_*` |
| Quality Artifacts / file access | `tests/test_ui_*` + targeted FastAPI smoke |
| Scoring / Comparison | group `scoring` + evaluation/benchmark tests |

## 7. Session Recovery

See `docs/OFFLINE_TEST_RECOVERY_REPORT.md` for the full table, including
`.tmp_test_react4.py`, recovered/consolidated scripts and unrecoverable one-off
shell smokes. Recovered files are marked **Recovered**; they are not claimed to
be byte-identical originals unless the original source was available.

## Appendix A — formal test file inventory

### Requirement & Clarification (34)

| File | Source |
|---|---|
| `test_ac_batch_planner.py` | Existing |
| `test_ac_batch_result_normalization.py` | Existing |
| `test_ac_coverage.py` | Existing |
| `test_ac_coverage_audit.py` | Existing |
| `test_ac_evidence_flow.py` | Existing |
| `test_ac_identity.py` | Existing |
| `test_ac_main_pipeline.py` | Existing |
| `test_ac_reference_normalization.py` | Existing |
| `test_ac_scoped_generation_entry.py` | Existing |
| `test_ac_sub_batch_dispatch.py` | Existing |
| `test_ac_subbatch_checkpoint.py` | Existing |
| `test_ac_subbatch_gap_merge.py` | Existing |
| `test_ac_subbatch_merge.py` | Existing |
| `test_ac_zero_case_routing.py` | Existing |
| `test_ai_main_coverage_integration.py` | Existing |
| `test_ai_main_formal_ac_e2e.py` | Existing |
| `test_bank_ac_scope_context.py` | Existing |
| `test_clarification_evidence_scope.py` | Existing |
| `test_clarification_language_parity.py` | Existing |
| `test_coverage_feedback.py` | Existing |
| `test_dual_path_clarification.py` | Existing |
| `test_enhancement_integrity.py` | Existing |
| `test_formal_evidence.py` | Existing |
| `test_gap_kind_flow.py` | Existing |
| `test_generator_ac_scope.py` | Existing |
| `test_multi_requirement_extraction.py` | Existing |
| `test_optional_clarification_pipeline.py` | Existing |
| `test_optional_clarification_ui.py` | Existing |
| `test_preflight_ac_review.py` | Existing |
| `test_preflight_classification.py` | Existing |
| `test_preflight_gaps.py` | Existing |
| `test_preflight_llm_e2e.py` | Existing |
| `test_preflight_stats_display.py` | Existing |
| `test_repair_ac_coverage.py` | Existing |

### Pipeline & Generation (37)

| File | Source |
|---|---|
| `test_ai_main_codebuddy_client_e2e.py` | Existing |
| `test_ai_main_controlled_escalation_commit_e2e.py` | Existing |
| `test_ai_main_direct_client_e2e.py` | Existing |
| `test_ai_main_evidence_retention_e2e.py` | Existing |
| `test_ai_main_issue_repair_e2e.py` | Existing |
| `test_ai_main_offline_e2e.py` | Existing |
| `test_ai_main_output_guard.py` | Existing |
| `test_batch_scoped_context.py` | Existing |
| `test_budget_aware_batching.py` | Existing |
| `test_chat_excel_export_e2e.py` | Existing |
| `test_chat_excel_export_final.py` | Existing |
| `test_chat_repair_save_e2e.py` | Existing |
| `test_controlled_candidate_source_integrity.py` | Existing |
| `test_dual_path_pipeline_e2e.py` | Existing |
| `test_endpoint_fallback.py` | Existing |
| `test_excel_baseline.py` | Existing |
| `test_fallback_pipeline_e2e.py` | Existing |
| `test_final_gate.py` | Existing |
| `test_generation_history_archive.py` | Existing |
| `test_generation_timer_empty_cases.py` | Existing |
| `test_generator_budget.py` | Existing |
| `test_generator_route_consistency.py` | Existing |
| `test_graph_controlled_agent_escalation.py` | Existing |
| `test_graph_offline_integration.py` | Existing |
| `test_issue_repair_bridge.py` | Existing |
| `test_issue_repair_bridge_transport.py` | Existing |
| `test_language_wiring_repair_stages.py` | Existing |
| `test_language_wiring_run_resume.py` | Existing |
| `test_new_run_v1_acceptance.py` | Existing |
| `test_parent_checkpoint_compatibility.py` | Existing |
| `test_repair_history_escalation.py` | Existing |
| `test_repair_review_audit.py` | Existing |
| `test_resume_unfinished_task.py` | Existing |
| `test_safe_fallback_both_runs.py` | Existing |
| `test_ui_english_generation.py` | Existing |
| `test_ui_english_generation_e2e.py` | Existing |
| `test_ui_history_readonly_during_generation.py` | Existing |

### BANK_V1 / Evidence (9)

| File | Source |
|---|---|
| `test_bank_ai_security_basics.py` | Existing |
| `test_bank_v1.py` | Existing |
| `test_chat_review_replay_security.py` | Existing |
| `test_cross_run_and_claim_trace.py` | Existing |
| `test_early_issue_escalation.py` | Existing |
| `test_issue_controller_full_integration.py` | Existing |
| `test_issue_request_budget.py` | Existing |
| `test_language_wiring_local_reviewer.py` | Existing |
| `test_reviewer_issue_schema.py` | Existing |

### ReAct (1)

| File | Source |
|---|---|
| `test_react_beyond_three_tools.py` | Recovered |

### Client / Prompt / Skill / Language (6)

| File | Source |
|---|---|
| `test_codebuddy_skill_wiring.py` | Existing |
| `test_direct_api_budget.py` | Existing |
| `test_skill_loader.py` | Existing |
| `test_ui_history_language_consistency.py` | Existing |
| `test_ui_language_parity.py` | Existing |
| `test_ui_language_state.py` | Existing |

### AI Chat / Draft (3)

| File | Source |
|---|---|
| `test_chat_ai_add_e2e.py` | Existing |
| `test_chat_streamlit_callbacks.py` | Existing |
| `test_demo_assistant.py` | Existing |

### Workspace / Human / Version (5)

| File | Source |
|---|---|
| `test_app_run_id_lifecycle.py` | Existing |
| `test_history_full_workspace.py` | Existing |
| `test_history_panel_state.py` | Existing |
| `test_human_supplement_auto_apply.py` | Existing |
| `test_workspace_persistence.py` | Existing |

### UI / Frontend Contract (7)

| File | Source |
|---|---|
| `test_ui_chinese_residue.py` | Existing |
| `test_ui_english_residue.py` | Existing |
| `test_ui_history_performance.py` | Existing |
| `test_ui_history_visibility.py` | Existing |
| `test_ui_i18n_contract.py` | Existing |
| `test_ui_i18n_full_audit.py` | Existing |
| `test_ui_state_contract.py` | Existing |

### Scoring / Evaluation (1)

| File | Source |
|---|---|
| `test_scoring_worker_offline.py` | Recovered/Consolidated |

### Concurrency / Logs / Safety (2)

| File | Source |
|---|---|
| `test_atomic_write.py` | Existing |
| `tests_v2/test_run_isolation.py` | Existing |

### Other / General (5)

| File | Source |
|---|---|
| `test_answer_validation.py` | Existing |
| `test_guard_replay_20261123_044413.py` | Existing |
| `test_readonly_archive_and_ui.py` | Existing |
| `test_real_llm_semantics_only.py` | Existing |
| `test_run_20261109_fixes.py` | Existing |

### Scheduler Recovery (1)

| File | Source |
|---|---|
| `test_scheduler_stale_reclaim.py` | Session New |

### Cross-process Harness (1)

| File | Source |
|---|---|
| `test_concurrency_harness_smoke.py` | Session New (real API/Scheduler workers) |

### Formal Stop API (1)

| File | Source |
|---|---|
| `test_formal_stop_api.py` | Session New (FastAPI route + real scheduler state/marker, isolated dirs) |

### Concurrency Identity / Capacity (1)

| File | Source |
|---|---|
| `test_concurrency_identity_capacity.py` | Session New (launch handle vs global pointer, configured limit, poisoned/lost entry) |

### Graceful Stop Controls (6)

| File | Source |
|---|---|
| `test_graceful_stop_offline.py` | Session New |
| `test_graceful_stop_real_worker.py` | Session New (real subprocess) |
| `test_graceful_generator_real_worker.py` | Session New (multi-batch real subprocess) |
| `test_graceful_enhancement_real_worker.py` | Session New (Enhancement group real subprocess) |
| `test_graceful_react_real_worker.py` | Session New (ReAct real subprocess) |
| `test_graceful_repair_real_worker.py` | Session New (Repair real subprocess) |


| File | Source |
|---|---|
| `test_graceful_stop_offline.py` | Session New |
| `test_graceful_stop_real_worker.py` | Session New (real subprocess) |

### Task Timing (1)

| File | Source |
|---|---|
| `test_active_timing_offline.py` | Session New |

### Frontend / Log Display (1)

| File | Source |
|---|---|
| `test_log_localization.mjs` | Session New |

Total: **119 Python + 1 Node** formal test files.






