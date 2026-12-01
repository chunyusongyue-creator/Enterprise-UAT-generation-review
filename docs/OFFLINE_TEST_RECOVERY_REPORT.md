# Session Offline Test Recovery Report

Date: 2026-11-27 (Asia/Shanghai)  
Scope: the current DSH Session, from the first visible/compacted context through
the current test-asset cleanup task. No production business code was changed in
this task.

## 1. Accessible historical range

- Fully accessible: the visible current Session turns and the compacted Session
  summary supplied by the harness.
- Not fully accessible: raw messages/tool output from earlier compacted spans.
  The recovery therefore relies on the compacted summary, surviving files,
  test reports and the exact temporary-source excerpts still present in the
  current visible context.
- We did not claim to inspect history that was not accessible.
- We did not re-read the entire production source tree and did not re-run all
  historical tests.

## 2. Inventory result

- Formal test files discovered by path: **119 Python + 1 Node**
  (`tests/test_*.py` = 109, `tests_v2/test_*.py` = 1,
  `tests/test_log_localization.mjs` = 1,
  `tests/test_active_timing_offline.py` = 1).
- Test helper files: `tests/offline_ai_main_runner.py`,
  `tests/offline_resume_launcher.py`, `tests_v2/fake_pipeline_worker.py`.
- AST-discovered test methods: **737** (static count, not all re-executed).
- `tests_v2/test_run_isolation.py`: **19** methods, last current-Session result
  **19/19 PASS**.
- Recovered temporary tests: **2 files**.
- Unrecoverable/one-off temporary checks: listed below; not counted as formal
  tests and not assigned a historical PASS merely from reports.

## 3. Session temporary test recovery table

| Historical temporary name | Purpose | Deleted? | Recovery source | Final location | Status |
|---|---|---|---|---|---|
| `.tmp_test_react4.py` | ReAct with 4 tools then final summary, beyond old 3 cap | Yes | Exact script present in visible Session context; logic/assertions re-applied | `tests/test_react_beyond_three_tools.py` | **Recovered + PASS** (2026-11-27) |
| `.tmp_scoring_check.py` | Scoring worker input mapping/results with fake UATScoringService | Yes | Visible script content + executed result | `tests/test_scoring_worker_offline.py` | **Consolidated + PASS** |
| `.tmp_check_worker_deepseek.py` | DeepSeek scoring worker metadata/fallback | Yes | Visible script content + executed result | `tests/test_scoring_worker_offline.py` | **Consolidated + PASS** |
| `.tmp_check_scoring_start.py` | Scoring API start/task-list integration with fake Popen | Yes | Visible script; no isolated fixture retained | — | **Unrecoverable as standalone** (coupled to real Run aa3; assertions not safely reusable without redesign) |
| `.tmp_check_models.py` | Case scoring model availability/API smoke | Yes | Visible script; coupled to real Run and local `.env` | — | **Unrecoverable/one-off** (real-environment smoke; not a deterministic regression) |
| `.tmp_check_round3.py` | Chat/config/scoring/log route smoke | Yes | Visible script; coupled to real Run | — | **Unrecoverable/one-off** |
| `.tmp_final_live3.py`, `.tmp_final_live4.py`, `.tmp_live5.py`, `.tmp_live6.py`, `.tmp_round4_live.py` | Live FastAPI/SPA/manifest/quality smoke | Yes | Visible scripts; coupled to port 8766 and real Run | — | **Unrecoverable/one-off**; do not fabricate browser evidence |
| `.tmp_i18n_check.py`, `.tmp_check_i18n.py` | Missing i18n-key checker | Yes | Visible script | — | **Obsolete/one-off**; static check recreated ad hoc in Session, no independent business assertion |
| `.tmp_inspect_quality.py`, `.tmp_inspect_evidence.py`, `.tmp_inspect_db.py`, `.tmp_inspect_db2.py` | Real Run evidence/DB diagnostics | Yes | Visible scripts | — | **Diagnostic only**, not regression tests; read-only findings captured in parity report |
| `.tmp_fix_test_*.py` patch scripts | Inserted tests into `tests_v2` | Yes | Final tests remain in `tests_v2/test_run_isolation.py` | `tests_v2/test_run_isolation.py` | **Session Retained** (all inserted assertions survive) |

## 4. Formal tests updated in the Session

- `tests_v2/test_run_isolation.py` — expanded from 11 to 19 tests; includes
  display-name identity, execution logs, Draft same-ID restore, human
  provenance/audit separation, deletion/restore, empty workspace, trusted PASS
  save, NEED HUMAN risk save, clarification blocking, three-round selection.
  Test P now also asserts `run_log.total_bytes` for the 0-bytes regression.
- `tests/test_log_localization.mjs` — Node display-layer test for fixed log labels,
  bytes and estimate-card parsing.
- `tests/test_active_timing_offline.py` — active-time exclusions and
  multi-resume accumulation.
- `tests/test_graceful_stop_offline.py` — run-scoped graceful marker,
  no immediate kill, and Stop All queue pause semantics.
- `tests/test_graceful_stop_real_worker.py` — Reviewer stop + actual Resume.
- `tests/test_graceful_generator_real_worker.py` — 8 Generator batches;
  batch 1 saved, batch 2 blocked, Resume skips batch 1.
- `tests/test_graceful_enhancement_real_worker.py` — 9 Enhancement batches;
  batch 1 saved, no Generator start, Resume continues batch 2.
- `tests/test_graceful_react_real_worker.py` — bounded ReAct trace saved;
  Resume reuses only validated complete trace.
- `tests/test_concurrency_harness_smoke.py` — formal API/Scheduler real
  Direct+CodeBuddy workers, cross-process barrier and distinct fixtures.
- `tests/test_formal_stop_api.py` — new formal Stop API contract: a live Run is
  accepted even when its queue entry was lost/marked failed, the graceful marker
  is written for that Run only, `task_manager.stop_task` is never called by the
  ordinary Stop, and an unknown/stale Worker identity is still refused with 409.
- `tests/test_stop_all_resume_integration.py` (new) — CodeBuddy Stop with the
  Fake CLI request in flight, CLI/ai_main/Supervisor exit, slot release starts
  the queued Run, formal Resume reuses the same backend/model/prompt; three-Run
  (Direct/CodeBuddy/Direct) Stop All with configured limit=2, queued Run stays
  paused and does not auto-start, separate recovery (A/B Resume, C Resume refused
  with 409 because it never started and has no checkpoint — Start used instead),
  three isolated Final Excel files, and History list/detail/files/requirements/
  export/log download for the new Runs.
- Scheme C production wiring (earlier round; **SUPERSEDED by section 10**):
  `selective_repair_node` now uses `RepairLoopController` as the run-level round
  authority and batch audit.  Real Worker:
  `test_scheme_c_batch_rounds_real_worker.py` PASS 1/1, two rounds, no third;
  existing repair stop/resume regression PASS 1/1.  Gate1/ReAct/Gate2 inside
  the batch loop and classification consumption were PARTIAL at that time.
- Governed Repair Agent (Scheme C, earlier round; **SUPERSEDED by section 10**):
  `bank_uat/repair_loop.py` (RepairLoopController, 2 business rounds at that
  time, durable state/classification, CHECKPOINT_WRITE_FAILED, stop guard) and
  wired into `bank_uat/issue_escalation.py` for a second governed round.
  Evidence: `repair_loop_controller.log` (8/8),
  `repair_escalation_regression3.log` (8/8),
  `repair_controller_regression2.log` (1/1).  The final unified agent is now
  three rounds with in-graph Gate/ReAct/classification (section 10).
- Architecture document: `docs/GOVERNED_REPAIR_AGENT.md` (rewritten to the
  final three-round implementation).
- Extra Repair determination (earlier round): there is no independent Extra
  Repair pipeline stage.  The final production entry point is now retired; see
  section 10.  AI-Chat manual Repair remains user-initiated only.
- BANK_V1 real-Worker Formal AC test added: base/enhanced requirement IDs,
  ank_v1/ac_ref.json, generator claims, final coverage, evidence registry,
  Final Excel case IDs and run_id scoping PASS 1/1.
- Generator checkpoint failure + **formal API Resume** test added: batch2
  write OSError -> EXECUTION_FAILED, batch1 untouched, POST
  /api/tasks/{id}/resume retries only batch2, Excel generated, active time
  numeric > 0 and frozen after completion, old worker exited before resume.
- New unified ledger: docs/OFFLINE_ACCEPTANCE_MASTER.md (AGENTS now requires
  reading it before test tasks and marking affected rows RETEST_REQUIRED).
- UI/test parity matrix refreshed: `docs/PRODUCTION_TEST_PATH_PARITY.md`
  section 7 (business config, AC, Agent/Repair, scoring, AI Chat/workspace,
  Stop/Stop All/Resume, checkpoint failure, timing/token, History/export).
- Production fix: `_write_generation_json(..., required=True)` for the Generation
  success checkpoint; batch counts are appended only after the checkpoint is
  persisted, and Resume re-executes only the unsaved batch. Real ai_main test:
  batch_001 intact, batch_002 CHECKPOINT_WRITE_FAILED, batch_003 never started,
  Resume completes the Run.
- Formal AC: AC sub-batch Resume now additionally compares raw_cases, AC audit,
  AC summary and requirement gaps for every cached batch (JSON canonical hash /
  structured equality); no AC content or mapping changed after Resume.
- Timing: active-timing numeric test re-run 3/3 (queued/clarification/pause
  excluded; Resume continues from accumulated value).
- Frontend: Tasks list/detail now route paused/failed Runs with no checkpoint to
  the formal Start API, and Runs with a checkpoint to Resume (same button, no
  new Pause). tsc + vite production build PASS.
- Offline safety: `build_env` now fails closed when test facilities are present
  without `UAT_TEST_HARNESS=1` (independent of Fake injection).
- Cleanup: 145 provable harness-only Task Contexts (and their harness Run
  folders) removed; no real user history touched.
- `tests/test_ac_subbatch_checkpoint.py` — added an OSError injection at the
  real AC sub-batch atomic write: WRITE_FAILED is recorded, no checkpoint file
  is produced, previously saved checkpoints stay byte-identical, and Resume
  re-executes only the failed batch.
- `tests/test_concurrency_identity_capacity.py` — new launch-identity/capacity
  contract: the legacy global `active_pipeline.json` pointer may move under
  A/B/C/D launches but every Run keeps its own job id; `job_for_run` prefers the
  Run's live/newest job; `promote` follows the configured concurrency limit
  (tested 1–4, nothing hard-coded) and counts a poisoned or lost entry whose
  Worker is alive, so the next queued Run is never started as limit+1.
- `tests/test_scheduler_stale_reclaim.py` — stale Starting/Running Job
  reclamation and live-worker preservation.
- `tests/test_graceful_repair_real_worker.py` — Repair checkpoint saved;
  Resume skips the completed Repair group.
- `tests/test_chat_repair_save_e2e.py` — adjusted to the final audit contract:
  NEEDS_EVIDENCE is not ordinary-saveable.
- `tests/test_final_gate.py` — added V2 PASS cannot hide V1 evidence NEEDS.
- `tests/test_react_beyond_three_tools.py` — recovered ReAct regression.
- `tests/test_scoring_worker_offline.py` — recovered scoring-worker regression.

## 5. Duplicates and consolidation

- Two scoring temporary scripts were consolidated into one formal test
  (`test_scoring_worker_offline.py`), because they shared the same worker/fake
  service boundary and differed only in which metadata assertions were checked.
  Independent assertions preserved: input mapping, unmatched case, job-local
  results, evaluator backend/model, fallback flag/reason, prompt hash, AC stats.
- `.tmp_test_react4.py` was kept as a separate formal test; it covers a distinct
  ReAct scenario not covered by the existing 1-tool roundtrip test.
- No duplicate formal test files were deleted. Similar-looking tests were not
  blindly merged when their evidence layer or scenario differed.

## 6. Obsolete/unrecoverable declarations

| Item | Reason | Replacement / action |
|---|---|---|
| Real two-Worker overlap concurrency | Not executed in the Session; no standalone script was retained | **NOT_TESTED**; Fake Worker tests must not be presented as equivalent |
| Real browser Playwright | Not executed; environment not used for browser automation | **NOT_TESTED**; do not create fake browser evidence |
| Real DeepSeek/Kimi/CodeBuddy calls | Prohibited by the test policy | **NOT_TESTED**; Fake boundaries documented |
| `.tmp_check_scoring_start.py` | Real-run/task-table coupled and deleted | Registered; not reconstructed here |
| Live API/SPA `.tmp_live*` smoke scripts | Port/Run coupled; one-off | Registered; not formal regression |
| DB/artifact inspection scripts | Diagnostic, not assertions | Findings retained in parity report |

## 7. Evidence and safety

Actual current-Session evidence locations:

- `test_artifacts/offline/run_20261127_141904/summary.txt` — formal Stop API 5/5
  via the canonical runner.
- `test_artifacts/offline/run_20261127_141900/summary.txt` — concurrency
  identity/capacity 9/9 via the canonical runner.
- `test_artifacts/offline/stop_final_evidence_20261127_141918/summary.json` —
  concurrent Stop A/Resume PASS with live capture of the graceful marker and the
  same Run's `PAUSED_RESUMABLE` checkpoint.
- `test_artifacts/offline/run_20261127_045239/summary.txt` — recovered ReAct
  test, 1/1 file exited 0.
- `test_artifacts/offline/run_20261127_045243/summary.txt` — recovered scoring
  test, 1/1 file exited 0.
- `test_artifacts/offline/run_20261127_060908/summary.txt` — active timing 3/3.
- `test_artifacts/offline/run_20261127_062446/summary.txt` — graceful stop controls 3/3.
- `test_artifacts/offline/run_20261127_102914/summary.txt` — Reviewer stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_103613/summary.txt` — Generator multi-batch
  stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_103823/summary.txt` — Enhancement group
  stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_104653/summary.txt` — Selective Repair
  stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_104216/summary.txt` — ReAct bounded
  stop + Resume 1/1.
- `test_artifacts/offline/run_20261127_060400/summary.txt` — Node logs/estimate 1/1.
- Recent raw execution log read-only: 35,353 bytes; SHA-256
  `56dd1a6f6b0c86401abb38e215c4c2b4c7bfee0dd253b9525589fc5ba71689c0`;
  display localization does not alter this file.
- `docs/V2_PRODUCTION_PARITY_REPORT.md` — earlier main-pipeline/Direct/CodeBuddy
  parity evidence and NOT_TESTED declarations.
- `test_artifacts/evidence_*` — older project evidence directories (existing).

Safety:

- One real-model leak happened in this task and is recorded here: a live UI API
  process (started before this task) shares `output/_web_scheduler.json` and
  promoted the harness Run with its own non-harness environment, so that Worker
  called DeepSeek for ~3 minutes before it was stopped. The Worker tree was
  terminated from the Run's own `processes.json`, its Run folder was removed,
  and the harness now uses a private scheduler state file so a second scheduler
  process can never promote offline Runs. Evidence:
  `test_artifacts/offline/stop_resume_shared_queue_unsafe_fail.log`.
- This round (14:39-15:25) ran the new integration tests only: every new Worker
  job log had Fake usage lines (`Input=1/Output=1`) and rc=0, and the constant
  `nonfake_usage` audit across the 39 new job records was 0 — no real model
  request was observed.
- The harness used a private `_web_scheduler.json`; `data/output/_web_scheduler.json`
  contained no entries for the test Runs, so the live UI server could not
  promote them.
- Other than the earlier incident, no real Run/Excel/DB was modified; this round
  only created and removed its own test Run folders.
- No real `.env`/CodeBuddy config/bank knowledge/Skill source was modified.
- The recovered tests use Fake OpenAI/Fake scoring service and temporary
  directories under the project’s test artifact area.
- Old PASS from an earlier version is not inherited by a changed test; statuses
  above are explicit.

## 8. Git / packaging notes

- The current workspace has no `.git` repository and no `.gitignore`; no test
  assets are excluded by Git rules. This task did not create a Git commit,
  push or ZIP.
- `AGENTS.md` is the permanent project rule file; the current DSH runtime loaded
  it during this Session (also linked from `README_V2.md`).
- Future ZIP/Git packaging should include `tests/`, `tests_v2/`, test fixtures,
  Fake SDK/CLI/Worker helpers, `run_offline_tests.ps1`, this index and the
  recovery report. `.env`, real credentials and real Run data must remain out.

## 9. Conclusion

All recoverable, independently valuable Session tests identified from the
accessible history were saved in formal paths or consolidated. One-off
real-environment smokes and unavailable browser/real-worker tests are registered
as NOT_TESTED/Unrecoverable rather than fabricated. The complete list and
production mapping are in `docs/OFFLINE_TEST_INDEX.md`.






## 10. Governed Repair Agent consolidation (2026-11-27, 17:17-18:00)

### New formal tests (saved, not temporary)

- `tests/test_governed_repair_core.py` — 11 production-function tests for the
  three-round Gate/authorization/classification/rollback/Formal-AC-tool contract.
- `tests/test_governed_repair_real_worker.py` — 10 real-Worker tests using the
  existing `offline_ai_main_runner`, Fake Direct API and real ai_main/graph/Final
  Gate/Excel.
- `tests/test_governed_repair_api.py` — 4 read-model tests for
  `quality_read`, `run_index` and the Cases API classification map.
- Fake-runner additions are test-only and environment-gated:
  `UAT_OFFLINE_REVIEW_*`, `UAT_OFFLINE_REPAIR_*`,
  `UAT_OFFLINE_GENERATOR_INVALID_CASE`, `UAT_TEST_FAIL_GOVERNED_ROUND`,
  `UAT_TEST_GRACEFUL_REACT_ROUND`, `UAT_TEST_GRACEFUL_REPAIR_VARIANT`.
  Only the external model response is faked; Gates, ReAct executor, Validator,
  Reviewer parser, Batch Repair, classification, Final Gate and Excel are real.

### Updated formal tests (obsolete assertions, recorded reason)

- `tests/test_scheme_c_batch_rounds_real_worker.py`: updated from the old
  `gate1=ELIGIBLE`/two-round contract to the unified Gate1 decision and real
  authorization/round records.
- `tests/test_repair_loop_controller.py`: controller classification now uses
  three real Validator failures (not two); max remains 3.
- `tests/test_early_issue_escalation.py`: source-order test now asserts the
  legacy post-batch escalation call is retired before Coverage Feedback.
- `tests/test_reviewer_issue_schema.py`: added the new optional structured
  fields and real Case-version binding test.
- `tests/test_repair_review_audit.py`: fake Repair now changes only the
  authorized `test_steps` field, matching the new Gate 2 scope contract.
- `tests/test_codebuddy_skill_wiring.py`: unwraps the transparent request-gate
  client before asserting the underlying CodeBuddy/Direct API client.
- `tests/test_final_gate.py`: unchanged test; the production `bank_mode`
  detection was fixed so the Issue Controller's `bank_v1/` folder is not
  mistaken for BANK_V1 mode.

### Deliberately skipped legacy tests

The following exercise the removed post-batch Extra Repair / controlled
escalation production entry point and are skipped with
`LEGACY_EXTRA_REPAIR_RETIRED`:

- `tests/test_ai_main_evidence_retention_e2e.py`
- `tests/test_ai_main_controlled_escalation_commit_e2e.py`
- `tests/test_ai_main_issue_repair_e2e.py`
- `tests/test_graph_controlled_agent_escalation.py`
- `tests/test_language_wiring_repair_stages.py`

Their replacement coverage is the unified real-Worker suite above. The legacy
`bank_uat/issue_escalation.py` function remains importable for those tests and
for historical audit, but is no longer called by `ai_main.py`.

### Production files changed in this consolidation

`bank_uat/governed_repair.py` (new), `bank_uat/react.py`,
`bank_uat/repair_loop.py`, `bank_uat/issue_escalation.py`,
`src/review/ai_test_case_reviewer.py`, `src/graph/uat_workflow.py`,
`src/graph/state.py`, `ai_main.py`, `uat_services/quality_read.py`,
`uat_services/run_index.py`, `api/routers/quality.py`, `api/routers/cases.py`,
`frontend/src/api/types.ts`, `frontend/src/pages/Quality.tsx`,
`frontend/src/pages/Cases.tsx`, `frontend/src/pages/History.tsx`,
`.codebuddy/skills/uat-test-generation/SKILL.md`.

### Actual results

| Test | Result | Evidence |
|---|---|---|
| governed repair core | PASS 11/11 | `test_artifacts/offline/governed_core_final.log` |
| governed repair real worker | PASS 12/12 | `test_artifacts/offline/final_test_governed_repair_real_worker.log` |
| governed repair BANK_V1 worker | PASS 1/1 | `test_artifacts/offline/bank_governed_worker.log` |
| governed repair API read model | PASS 4/4 | `test_artifacts/offline/governed_api_runner2.log` |
| governed repair FastAPI/TestClient | PASS 2/2 | `test_artifacts/offline/governed_http_api.log` |
| scheme C worker | PASS 1/1 | `test_artifacts/offline/reg_scheme_c.log` |
| repair loop controller | PASS 8/8 | `test_artifacts/offline/reg_controller.log` |
| repair review audit | PASS 2/2 | `test_artifacts/offline/reg_review_audit.log` |
| final gate | PASS 23/23 | `test_artifacts/offline/reg_final_gate.log` |
| issue controller integration | PASS 1/1 | `test_artifacts/offline/reg_test_issue_controller_full_integration.log` |
| early escalation legacy | PASS 8/8 | `test_artifacts/offline/reg_early_final.log` |
| reviewer schema | PASS 4/4 | `test_artifacts/offline/reviewer_schema_runner.log` |
| TypeScript | PASS | `test_artifacts/offline/frontend_typecheck_final.log` |
| Vite production build | PASS | `test_artifacts/offline/frontend_build.log`, bundle `index-Dffbi45y.js` |

### Safety

- No real model call: every Worker run used `UAT_OFFLINE_REAL_DIRECT=1` with the
  existing Fake OpenAI transport and socket block; Fake usage lines are present
  in the Worker logs.
- No real Run/Excel/History was modified. The 30 test Run folders created by
  manual verification in `data/output/runs/20261127_17*` were identified and
  removed; automated tests clean their own Run folders in `finally`.
- No `.env`, CodeBuddy auth, bank knowledge, real History or Skill source was
  modified outside the intended Skill text extension.
- Browser E2E remains `BROWSER_NOT_TESTED`; the normal V2 service was not
  restarted. `frontend/dist` was rebuilt and is served by the existing FastAPI
  static mount on the next page load.

### Remaining limits

- Real model tool-choice quality and banking semantics:
  `ONLINE_ACCEPTANCE_REQUIRED`.
- A full BANK_V1 three-round Worker run was not re-executed; BANK Gate behavior
  is covered by production-function tests (mapped vs missing Formal AC).
- Historical low-priority PARTIAL items remain recorded, not re-opened.

### Additional alignment during final acceptance

- `tests/test_chat_ai_add_e2e.py`: the existing safety contract blocks ordinary
  save when the Python Validator still returns `NEEDS_EVIDENCE`.  The test now
  asserts that block for the minimal Fake draft (no source quote) instead of
  assuming ordinary save; the successful save path remains covered by
  `tests/test_chat_repair_save_e2e.py` (PASS 1/1).
- `tests/test_bank_v1.py`: PASS 11/11 when the OS temp directory is writable
  (the workspace sandbox denied `TemporaryDirectory` cleanup with WinError 5;
  this is an environment restriction, not a product failure).
- `tests/test_bankv1_formal_ac_worker.py`: PASS 1/1 with the new graph
  (`test_artifacts/offline/bankv1_formal_ac_final.log`), confirming the
  BANK_V1 formal AC chain is not broken by the unified Repair Agent.
- `tests_v2/test_run_isolation.py`: PASS 19/19 after the API/UI additions
  (`test_artifacts/offline/v2_run_isolation_final.log`).

The normal V2 API port 8765 had no listener at the end of this Session; no
service was restarted.  When V2 is started it loads the rebuilt
`frontend/dist` and the changed Python read models.
- Consolidated acceptance artifacts: `test_artifacts/offline/governed_acceptance_evidence/`
  (`summary.json` plus per-scenario `final_classification.json`,
  `governed_rounds.json`, `state.json`, `repair_history.json`, `UAT_Final.xlsx`
  for three_round_pass / false_isolated / legal_rollback).
- `data/output/experiment_index.csv` rows created by this Session's test Runs
  were removed after their temporary Run folders were deleted; the real
  user/old Run directories and their Excel/History were not modified.

## 11. Final targeted acceptance (2026-11-27 18:15-18:30)

- Added the minimal BANK_V1 three-round Worker scenario:
  `tests/test_governed_repair_bank_worker.py` PASS 1/1.  It exercises the real
  Formal AC identity/registry, Gate1, real `read_requirement`, Gate2 with
  `BASE|REQ|AC` refs, three Batch Repair rounds, classification, Final Gate and
  Excel.  Missing/invalid AC still becomes NEED_HUMAN; no `NO_FORMAL_AC`
  bypass was observed.
- Found and fixed a real BANK production gap: initial graph Cases had a
  generator AC claim but no `ac_reference_status`, so Gate1 rejected every BANK
  repair as `FORMAL_AC_NOT_MAPPED`.  `governed_repair.resolve_formal_ac_identity`
  now deterministically resolves the claim against the uploaded Requirement's
  formal AC before Gate1.  Non-BANK mode never uses this path.
- Found and fixed a real Stop propagation gap: a cooperative Stop raised during
  Gate/ReAct was caught by the broad Gate exception handler and converted into
  a normal NEED_HUMAN flow.  The handler now re-raises
  `UAT_GRACEFUL_STOP_REQUESTED` (and `CHECKPOINT_WRITE_FAILED`), so ReAct-stage
  Stop correctly pauses with `PAUSED_RESUMABLE`.
- Extended the real-Worker suite to 12 tests: added ReAct-stage Stop/Resume,
  budget-cap assertions (`used_model_calls <= max_model_calls`), current
  locked/legal-version assertions, and the CodeBuddy CLI + ReAct Fake
  three-round contract.
- Added `tests/test_governed_repair_api_http.py` PASS 2/2 using the production
  FastAPI app/TestClient: History list/detail, classification/rounds,
  `governed_repair_rounds` + `repair_classification` downloads, Excel export,
  Cases classification, old-Run compatibility.  A seeded NEEDS_REVIEW Run did
  not report PASS; the Excel `Coverage Summary` carries `Final Gate Status =
  NEEDS_REVIEW` and the API exposes `gate_status=NEEDS_REVIEW`.
- Existing API Stop/Resume integration
  (`tests/test_stop_all_resume_integration.py`) remains the formal
  `/api/tasks/{id}/stop` and `/resume` evidence; the new Agent tests use the
  same scheduler stop marker and `--resume-run` command that the API resume
  path enqueues.

## 12. Preflight retry / optional-gate fix (2026-11-27 19:05)

- `tests_v2/test_preflight_retry_recovery.py` PASS 8/8 using the production
  FastAPI routers, Task Context, clarification service and start gate; only
  the semantic-validation client is faked.
- Covered optional-only unanswered generation, mandatory-valid generation,
  rejected optional ignored, repeated mandatory failures with form/draft
  retention, valid retry, explicit source generation, API rejection of
  unresolved required answers, re-read restoration, and the legacy
  `all_questions`-only payload (the shape of the real failing Run).
- Root causes fixed: the V2 Workbench read only `payload.questions` instead of
  `all_questions`; `apply_answers` ignored `all_questions` and could auto-confirm
  with a missing mandatory answer; `get_preflight` downgraded/cleared confirmed
  state and drafts on refresh; explicit skip was rejected for blocking questions;
  `start_task` rejected valid answers because it did not honor the confirmed
  state. Required-answer semantic validation rules were not changed.
- Frontend TypeScript PASS and Vite build PASS; browser E2E remains
  `BROWSER_NOT_TESTED`.

## 13. Production P0/Snapshot/BANK wiring (2026-11-27 21:10)

- Task Centre / Cases / model switch: the per-request Run-identity scan was
  repeated for every Case and Task (250 Runs, ~523 scans for one Cases call).
  Added a directory-signature cached identity scan, one bounded Job map per
  Task Centre poll, queue snapshot reuse, and removed per-Task process probes
  from list rendering.  Measured `/api/tasks` >180s before, 2.7s cold /
  0.17s warm after; Cases 26.1s -> 0.20s; `/api/workspaces` 3.26s -> 0.02s.
- History summary: `run_summary.py` referenced an undefined
  `_BACKEND_FINAL_GATE_STATUSES`; the summary service did not read
  `logs/execution.log`, so the real Run produced no snapshot.  Added the
  constant, the log path, structured metrics/validator/classification/ReAct
  enrichment, and a completion capture after metrics.  `f06...` is displayed
  from its real read-only artifacts without writing its folder.
- BANK evidence: `run_bank_evidence_audit` is called inside the same Reviewer
  stage, after Python quality and Reviewer, before PASS/repair routing.  It
  consumes only Base + `clarifications_applied.json` approvals, maps
  Formal-AC-linked clarification answers deterministically, raises real
  `BANK_EVIDENCE_MISSING/CONFLICT` Gate1 issues, and never emits FALSE for
  missing evidence.  The independent final BANK validation remains in
  `ai_main.py` after the agent.
- Validator statistics: strict `counts` (V1), semantic `counts_v2` (V2), and
  `evidence_counts` are now exposed as distinct labels in the Quality API/UI
  and final-gate evidence; they are not forced to the same number.
- Tests: `tests/test_bank_validator_repair_wiring.py` 2/2,
  `tests_v2/test_run_summary_snapshot.py` 1/1; existing BANK Worker 1/1 and
  Governed Real Worker 12/12 re-run.

## 14. Manual Excel scoring read compatibility (2026-11-27 22:06)

- Real file `data/input/复杂requirement/AI_UAT_2_人工手写案例.xlsx`
  has no worksheet `<dimension>` metadata.  In openpyxl `read_only=True`
  (the existing performance path), `worksheet.max_row` and `max_column` are
  `None`; the old `worksheet.max_row >= 2` guard raised TypeError.
- `case_store.read_workbook` now detects a real case header in a bounded
  header window, resets only unsized read-only dimensions, streams the actual
  rows, skips blank sheets, and selects the case sheet by header aliases rather
  than Coverage Summary/Traceability sheets.  The workbook is closed in
  `finally`.
- The manual Excel reads exactly 3 cases (TC-TRANSFER-004, TC-TXN-003,
  TC-TXN-005) with all case fields.  Internal AI `UAT_Final.xlsx` still reads
  11 cases.  Empty/header-less workbooks return no rows and the Worker now
  fails explicitly instead of starting an empty scoring job.
- `tests/test_scoring_worker_offline.py` 6/6 PASS; no scoring rules, rubric,
  prompt, weights or model calls changed.

## 15. Duplicate delete protection routing (2026-11-28 13:52)

- Real Run `a0d14180bb984bab8f5c497a00b957ff`: Reviewer recommended deleting
  AI-TC-004 as a duplicate; `_protect_delete_ac_coverage` correctly refused
  because `REQ-001::AC:4` would lose its only candidate.  The old route appended
  the protected Case directly to `manual_ids`, so no Governed Repair Gate ran
  (`Batch Count: 0`, `Route: SELECTIVE REPAIR NO AUTO CHANGE -> END`).
- `_build_protected_delete_rewrite_issue` now converts a protected delete into
  a Gate1 candidate.  A pure duplicate-delete issue has no legal rewrite scope;
  Gate1 returns `NEED_HUMAN` (`BUSINESS_CONFIRMATION_REQUIRED`).  An issue with
  explicit rewrite fields and direction keeps the normal Gate1/Gate2/Batch
  Repair path.  No cross-Requirement AC linking was added; single-Requirement
  Case schema and coverage denominator remain unchanged.
- Real Worker duplicate test: 10 PASS, 2 NEED_HUMAN, 0 FALSE, Repair Batch 0;
  direct routing test 4/4.
