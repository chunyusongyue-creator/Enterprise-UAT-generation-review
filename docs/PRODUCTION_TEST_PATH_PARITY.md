# Production / Test Path Parity

Audit scope: current V2 React UI, FastAPI production routes, Scheduler, Worker,
Agent/client construction, and the existing cross-process offline Harness.
This is a source-path audit, not a real-model or browser E2E result.

## 1. Normal production entry points

- `start_v2.ps1` starts `uvicorn api.main:app`; Streamlit is only an explicit
  `-WithStreamlit` fallback and is not the normal V2 entry.
- `api.main.create_app()` binds `frontend/dist` and mounts the V2 routers.
- `api.main` lifespan calls `scheduler.start_worker()`.
- React API client uses same-origin `BASE` (empty by default) and sends
  `X-UAT-Client`; production bundle is `frontend/dist/assets/index-Dffbi45y.js (2026-11-27 21:40 build)` (TypeScript + Vite PASS).
- Normal production does **not** set `UAT_TEST_HARNESS` or load
  `tests/concurrency_harness/sitecustomize.py`.

## 2. Call-chain comparison

| Function | Normal UI / production | Offline test | Shared production code | Difference | Conclusion | Evidence |
|---|---|---|---|---|---|---|
| Upload | Workbench upload → `POST /api/uploads` | TestClient `POST /api/uploads` | `api/routers/uploads.py::upload_file` → `deps.save_upload` | Browser vs TestClient | CODE PATH MATCH | `Workbench.tsx`, `uploads.py` |
| Preflight | `POST /api/tasks` with `preflight_confirmed=false` → clarification preflight job | Preflight job execution not re-run; stored job/payload read path and gate tested | `api/routers/tasks.py::create_task`, `clarification.start_preflight` | Preflight worker only not executed | PARTIAL (Preflight job) / gate below PASS | `Workbench.tsx`, `tasks.py` |
| Required Clarification | Workbench answers/skip APIs; all_questions payload; error keeps form | `tests_v2/test_preflight_retry_recovery.py` 8/8: A optional-only empty; B mandatory valid; C optional rejected ignored; D/E/F repeated mandatory error, drafts, valid retry; G explicit source generation; H API rejects unresolved; I re-read restores question/draft; legacy all_questions-only payload | `api/routers/tasks.py::submit_answers/skip_clarification/start_task`, `uat_services/clarification.py::apply_answers`, `Workbench.tsx` questionBlock/canStart | Fake semantic validator only; no browser | CODE_PATH_MATCH + OFFLINE_PASS (BROWSER_NOT_TESTED) | `Workbench.tsx`, `tasks.py`, `clarification.py`, `task_context.py` |
| Generate | User clicks Start → `POST /api/tasks/{id}/start` | Same endpoint; unresolved required rejected; allowed path verifies response with enqueue seam | `api/routers/tasks.py::start_task` → `scheduler.enqueue` | Scheduler/Worker not re-run here (existing Stop/Resume covers) | CODE_PATH_MATCH + OFFLINE_PASS (API) / PARTIAL (scheduler enqueue) | `Workbench.tsx`, `tasks.py` |
| Task Context | `task_context.save_task_context/update_stage` | Same functions | same | none | CODE PATH MATCH | `tasks.py`, `task_context.py` |
| Scheduler | FastAPI lifespan `scheduler.start_worker`; task API `enqueue/promote` | TestClient app lifespan + same API | `scheduler.py::enqueue/promote/_launch` | none | CODE PATH MATCH | `api/main.py:153`, `scheduler.py:222/262/279` |
| Worker start | `pipeline_launch.launch_pipeline` → `pipeline_job.launch_job` → `pipeline_worker.py` | Same | same | Fake environment only | CODE PATH MATCH | `pipeline_launch.py`, `pipeline_job.py`, `pipeline_worker.py` |
| Process identity | `pipeline_worker` records supervisor/ai_main; CodeBuddy records CLI | Same production recorder via Harness | `process_identity`, `task_manager` | none | CODE PATH MATCH | `pipeline_worker.py`, `codebuddy_client.py`, `process_identity.py` |
| Direct API | Real `DirectAPIClient` → external endpoint | Real `DirectAPIClient`; `offline_ai_main_runner` replaces `openai.OpenAI` and blocks sockets | same client/pipeline | External HTTP boundary replaced | PARTIAL (boundary fake) | `sitecustomize.py`, `offline_ai_main_runner.py` |
| CodeBuddy | Real `CodeBuddyClient` → `shutil.which`/Popen | Real client; Harness conditionally redirects `which` and Popen only inside test `ai_main.py` | same client/Popen | Fake CLI executable only | PARTIAL (boundary fake) | `sitecustomize.py`, `fake_codebuddy.py` |
| Generator | `ai_main.py` → graph generator | Same | same | Fake structured response | CODE PATH MATCH | `ai_main.py`, `uat_workflow.py` |
| Validator | same | same | same | none | CODE PATH MATCH | `uat_workflow.py` |
| Reviewer | same | same | same | Fake structured response | CODE PATH MATCH | `ai_test_case_reviewer.py` |
| Repair | same | same | same | Fake response only if triggered | CODE PATH MATCH / triggered scenarios PARTIAL | `uat_workflow.py` |
| Checkpoint | same files/functions | same | same | Temporary Run dirs | CODE PATH MATCH | `generation_batches`, `reviewer_batches`, `repair_batches` |
| Final Gate | same | same | same | none | CODE PATH MATCH | `final_pipeline_status.json` |
| Excel | same | same | same | none | CODE PATH MATCH | `UAT_Final.xlsx` |
| Stop | Tasks Stop → `POST /api/tasks/{id}/stop` | Real-Worker CodeBuddy/Direct Stop PASS | `scheduler.request_graceful_stop` | browser click not E2E | CODE_PATH_MATCH + OFFLINE_PASS (BROWSER_NOT_TESTED) | `p0_codebuddy_stop.log` |
| Resume | Tasks Resume → `POST /api/tasks/{id}/resume` | Real-Worker Resume PASS; never-started paused Run uses Start (`record.run` null) | `resolve_resume_plan`, `scheduler.enqueue`, `tasks.py::start_task` | browser click not E2E | CODE_PATH_MATCH + OFFLINE_PASS | `Tasks.tsx`, `p0_stop_all.log` |
| Stop All | Header → `POST /api/system/stop-all` | Real-Worker 3-Run Stop All PASS (2 active finish current group, queued stays paused) | `scheduler.request_stop_all_graceful` | browser click not E2E | CODE_PATH_MATCH + OFFLINE_PASS | `p0_stop_all.log` |
| Task Centre | `/api/tasks` + status/estimate fields | Same task API | `tasks.py::list_tasks`, `task_manager` | Fake/temporary Runs | CODE PATH MATCH | `Tasks.tsx`, `tasks.py` |
| History | Run Index/run logs/Excel APIs | Same readers in offline assertions | `run_index` | none | CODE PATH MATCH / not Harness E2E | `History.tsx`, `run_index.py` |

## 3. Fake boundary

Only external model boundaries are replaced:

- Direct: `offline_ai_main_runner` replaces `openai.OpenAI` with a Fake
  transport and blocks sockets.
- CodeBuddy: Harness replaces `shutil.which("codebuddy")` and conditionally
  redirects the matching `Popen` to a local Fake CLI process. The real
  `CodeBuddyClient` still launches/waits/reads stdout.
- Harness `barrier.py` records/blocks test requests.
- No Fake Scheduler, Fake Worker, Fake Generator, Validator, Reviewer, Repair,
  Final Gate, Excel exporter or slot-reclamation implementation.

The production `pipeline_launch.build_env()` only adds Harness configuration
when `UAT_TEST_HARNESS=1`; normal users/API cannot set it. `pipeline_worker`
fail-closed marker is absent in normal production.

## 4. Stop / Resume / Stop All UI

- Stop and Resume buttons use the current production task endpoints.
- Stop All uses `/api/system/stop-all`, not `/api/system/emergency-stop`.
- **Mismatch found and fixed:** `AppLayout.tsx` still expected
  `{stopped, cancelled}` from the old Stop All response; the graceful endpoint
  returns `{stopping, paused}`. The UI now displays `stopping`/`paused`.
- Source-only Stop/Resume/Stop All checks are not concurrency PASS results.
- 2026-11-27 final round: Stop/Resume/Stop All now have real-Worker
  integration evidence (`tests/test_stop_all_resume_integration.py`):
  CodeBuddy Stop with Fake CLI in flight, 3-Run Stop All, queued Run stays
  paused, separate Resume, 3 isolated Final Excel files.
- **Mismatch found and fixed:** Tasks list/detail always called Resume for a
  paused Run; a Run that never started has no checkpoint and Resume is
  correctly refused (409).  `Tasks.tsx` now routes by `record.run` /
  `detail.run`: existing Run → Resume, never-started → formal Start; the API
  keeps all preflight/clarification checks.  Build: index-B1RAocCV.js.

## 5. Task Centre / History

- Task Centre reads `/api/tasks` and `/api/tasks/{id}` from Task Context,
  Scheduler and Run Index.
- Status includes queued/starting/running/stopping/paused/failed/completed and
  active elapsed/estimate/checkpoint fields.
- History reads Run Index and real Run files; the Harness uses the same readers.
- UI language and generation language remain separate fields.
- 2026-11-27 final round: new Runs were verified through `/api/runs` list,
  detail, `/files`, `/requirements`, `/export` and `/export/log` (200 + real
  Excel bytes).  Old records are read-only; missing legacy fields stay N/A
  and did not break the list.

## 6. Remaining uncovered

- Real browser E2E and real UI click-through: **BROWSER_NOT_TESTED** (no
  Playwright/Puppeteer in this environment).  Accepted fallback: source path,
  API contract, tsc + Vite build.
- Full Preflight/Required Clarification UI path: the Preflight worker itself is
  not re-executed in this harness; the stored-payload read, answer validation,
  retry/draft recovery, optional rejection, skip and start gate are covered by
  `tests_v2/test_preflight_retry_recovery.py` 8/8.  Browser click-through
  remains **BROWSER_NOT_TESTED**.
- Real external Direct/CodeBuddy services: **ONLINE_ACCEPTANCE_REQUIRED** by
  design (Fake SDK/Fake CLI only offline).
- Independent "Extra Repair" pipeline stage: **NOT_APPLICABLE** — the legacy
  post-batch escalation is retired from `ai_main.py`; there is no independent
  Extra Repair entry point.  The only automatic Repair is the unified
  three-round Governed Repair Agent inside `selective_repair_node`
  (`max_selective_repair_rounds=3`).  AI-Chat manual repair
  (`repair_issue_for_controller` → `_repair_test_case_batch`) remains a separate
  user-initiated path and is not automatic.
- Full-Worker Formal AC chain (Generator→Validator→Reviewer→Coverage→Traceability)
  with BANK_V1 enabled: **PARTIAL** (AC sub-batch production functions 11/11;
  the new Governed Repair real-Worker fixtures run BANK_V1 disabled; BANK Gate
  behavior is covered by production-function tests with mapped/missing AC).
- Old Execution Attempt late-write fault injection: **PARTIAL** (job-dir
  isolation / processes.json / old-PID exit verified; no late-writer injector).
- Real-Worker active-time numeric deltas: **PARTIAL** (control-layer numeric
  3/3 PASS; no new Worker timing run).
- Source parity does not imply real model business acceptance.

## 7. Feature parity matrix (2026-11-27 final round)

Legend: `CODE_PATH_MATCH + OFFLINE_PASS` accepted this stage;
`CODE_PATH_MATCH + NOT_TESTED` offline-testable but not re-run;
`PARTIAL`; `MISMATCH`; `ONLINE_ACCEPTANCE_REQUIRED`; `USER_INTERACTION_REQUIRED`;
`NOT_APPLICABLE`.

| Feature | Offline test / evidence | Normal UI entry | Production API + params | Production functions | Offline test entry | Response fields / data path | Conclusion | Fixes | Remaining limits |
|---|---|---|---|---|---|---|---|---|---|
| Backend/Model/Prompt/Business language config | Harness creates Direct(en,H0), CodeBuddy(zh,H0), Direct(zh,H2) via the same task API; assets assert `experiment_config.llm_backend/run_id` and per-Run Excel sentinel | Workbench selectors → task create | `POST /api/tasks` `{backend,model,prompt_version,language,bank_v1,react,issue_agent}` | `tasks.py::create_task` → `run_config` → `pipeline_launch.build_env` → `ai_main`/`client_factory` | `tests/test_stop_all_resume_integration.py`, `tests/test_concurrency_harness_smoke.py` | Task Context `run_config`; worker env; `experiment_config.json` | CODE_PATH_MATCH + OFFLINE_PASS | none | `bank_v1/react=True` real-Worker not re-run this round |
| BANK_V1 / Skills / RAG | Historical `tests/test_bank_v1.py`, `test_skill_loader.py`, evidence tests | No separate UI switch beyond BANK_V1/ReAct on Workbench | same task API params | `bank_uat`, `src/llm/skill_loader` | historical offline suites | `bank_v1/*` artifacts | CODE_PATH_MATCH + NOT_TESTED (unchanged this round) | none | No real model/business acceptance |
| Requirement Base / Enhanced | `tests/test_ac_subbatch_checkpoint.py` fixtures + real-Worker tests assert requirement counts/IDs stable | History/Workbench requirement views | `GET /api/runs/{id}/requirements` | `ai_main` extraction → `run_index.requirements` | same tests | `Requirements_Base/Enhanced.json` | CODE_PATH_MATCH + OFFLINE_PASS (fixture level) | none | Full requirement quality is online |
| Formal AC | AC sub-batch suite 11/11 incl. structured AC content/mapping equality across Resume | History/Workbench AC views | `/api/runs/{id}/requirements`, quality/cases APIs | `uat_workflow` AC batching/registry functions | `test_ac_subbatch_checkpoint.py` | `raw_cases`, AC audit/summary, identity digest | PARTIAL (production-function layer PASS; full-Worker BANK_V1 chain not re-run) | none | Full Worker AC chain: PARTIAL |
| Generator / Validator / Reviewer | Real-Worker generator 2/2 (stop/resume + checkpoint failure); historical repair/ReAct/tests | Tasks/History progress & final results | task API + job logs | `ai_main` → `uat_workflow` → reviewer | `test_graceful_generator_real_worker.py` | batch checkpoints, reviewer artifacts, Final Excel | CODE_PATH_MATCH + OFFLINE_PASS | none | Fake model responses only |
| Selective Repair / unified 3-round agent | Real-Worker 12/12: initial PASS, Rounds 1-3, R3 PASS, no R4, Batch 5, Gate1 SKIP/INVESTIGATE, real tool, Gate refusal, FALSE isolation, legal rollback, over-scope rejection, Batch/ReAct Stop-Resume, budget cap, checkpoint failure, env=1 no extra Repair, CodeBuddy CLI + ReAct Fake | Tasks/History Quality repair tags; per-Case Agent tag | task API; no new button | `selective_repair_node`, `bank_uat/governed_repair.py`, `bank_uat/react.py`, `_repair_test_case_batch` | `tests/test_governed_repair_real_worker.py` | `repair_loop/*`, `repair_batches/*`, `UAT_Final.xlsx` | CODE_PATH_MATCH + OFFLINE_PASS (BROWSER_NOT_TESTED) | retired Extra Repair; added classification/round/authorization writeback; BANK AC hydration; Stop propagation | Real model tool-choice online |
| BANK_V1 Formal AC 3-round worker | Minimal BANK Worker: Formal AC identity/registry, Gate1, ReAct, Gate2 with `BASE\|REQ\|AC` refs, 3 batch rounds, classification, Final Gate, Excel; no NO_FORMAL_AC fallback; no R4; Requirement/AC retained; BANK validator issue enters Gate1 | Workbench BANK_V1 task; Quality/History | task API | `selective_repair_node`, `governed_repair.resolve_formal_ac_identity`, `run_bank_evidence_audit`, `formal_evidence` | `tests/test_governed_repair_bank_worker.py` 1/1; `tests/test_bank_validator_repair_wiring.py` 2/2 | `bank_v1/*`, `repair_loop/*`, `UAT_Final.xlsx` | CODE_PATH_MATCH + OFFLINE_PASS | fixed initial BANK AC status hydration; validator issue wiring | Full BANK official PASS not claimed (existing V2 evidence layer) |
| Duplicate delete AC protection routing | Reviewer duplicate delete → Python AC coverage guard → previously direct Manual Review | Review result delete issue + `selective_repair_node` | `src/graph/uat_workflow.py::_build_protected_delete_rewrite_issue`, `_protect_delete_ac_coverage` | `tests/test_duplicate_delete_repair_routing.py` 4/4; `tests/test_duplicate_delete_real_worker.py` 2/2 | CODE_PATH_MATCH + OFFLINE_PASS | pure duplicate stays NEED_HUMAN; explicit rewrite proceeds Gate1/Gate2 | no real model |
| Independent scoring manual Excel | Real upload manual workbook without worksheet dimension; read_only max_row/column None | scoring_worker load_cases → case_store.read_workbook → table header/data | `uat_services/case_store.py`, `scoring_worker.py` | `tests/test_scoring_worker_offline.py` 6/6 (manual 3, AI 11, blank/multi, empty failure, Fake worker) | CODE_PATH_MATCH + OFFLINE_PASS | no scoring rubric/prompt/weight change | real model not called |
| P0 Task Centre / Cases / model switch | Production TestClient measurements: `/api/tasks` >180s timeout before, 1.1s cold/0.07s warm after; Cases 26.1s→0.20s; `/api/workspaces` 3.26s→0.01s | Same endpoints in production app | `api/routers/tasks.py`, `api/routers/workspaces.py`, `run_identity.py`, `run_index.py`, `task_manager.py` | `run_identity` scan cache; one job map; queue cache; no per-task process scan | API measurements | n/a | CODE_PATH_MATCH + OFFLINE_PASS | browser timing not measured | BROWSER_NOT_TESTED |
| History summary snapshot | `capture_if_needed` now saves complete summary; f06 read-only live summary 78 fields | History summary / `/api/runs/{id}` | `run_summary_service`, `run_summary.py`, `History.tsx` | `tests_v2/test_run_summary_snapshot.py` 1/1 | `generation_history/completion_summary.json` | CODE_PATH_MATCH + OFFLINE_PASS | fixed NameError + log path + artifact enrichment | old Run not rewritten |
| Repair classification API / UI | API read model 4/4; FastAPI TestClient 2/2 (History detail/list, downloads, Excel export, Cases, old Run); `repair.events` and non-BANK paths fixed | Quality → Repair tab; History summary tags; Cases Agent tag | `/api/runs/{id}/quality`, `/quality/summary`, `/api/runs/{id}`, `/api/runs/{id}/cases`, `/quality/artifact/*/download`, `/export` | `quality_read`, `run_index`, `cases._governed_classification`, `export` | `tests/test_governed_repair_api.py`, `tests/test_governed_repair_api_http.py` | `final_classification.json`, `governed_rounds.json`, `repair_history.json`, `UAT_Final.xlsx` | CODE_PATH_MATCH + OFFLINE_PASS (BROWSER_NOT_TESTED) | fixed empty repair events, non-BANK paths, max_rounds null, bank_mode false-positive | Browser not clicked |
| Coverage / Traceability / Final Gate | Real-Worker tests assert final status/official_pass false on failure; Excel existence | History/Workbench final gate | `/api/runs/{id}`, `/api/quality/summary` | `uat_workflow`, `final_pipeline_status` writer | same tests | `final_pipeline_status.json`, `UAT_Final.xlsx` | CODE_PATH_MATCH + OFFLINE_PASS (selected) | none | Coverage/Traceability numeric parity not re-verified |
| Scoring | `tests/test_scoring_worker_offline.py` historical PASS | Scoring page → scoring APIs | `/api/scoring/*` | `uat_services/scoring_worker` | historical suite | scoring job artifacts | CODE_PATH_MATCH + NOT_TESTED (unchanged) | none | Not affected this round |
| AI Chat / Workspace / drafts / quality / export | `tests_v2/test_run_isolation.py` (19/19 historical), chat tests | Workbench chat/draft/save/quality/export | `/api/chat/*`, `/api/cases/*`, `/api/quality/*`, `/api/runs/{id}/export` | `src/uat_chat`, `case_store`, `quality` | tests_v2 / chat suites | chat messages, workspace, draft, quality, Excel | CODE_PATH_MATCH + NOT_TESTED (unchanged) | none | Full click-through not run |
| Stop / Stop All / Resume | Real-Worker integration PASS (CodeBuddy stop, 3-Run Stop All, queued paused, separate recovery); new Agent tests PASS for Batch-Repair stop and ReAct-stage stop with Resume, rounds/budget retained and no R4; the API `/stop` writes the same scheduler marker and `/resume` enqueues the same `--resume-run` command | Tasks Stop/Resume; header Stop All | `POST /api/tasks/{id}/stop`, `/api/tasks/{id}/resume`, `/api/system/stop-all` | `scheduler.request_graceful_stop`, `request_stop_all_graceful`, `tasks.py::start_task` fallback, `_check_graceful_stop`, `--resume-run` | `test_stop_all_resume_integration.py`, `tests/test_governed_repair_real_worker.py` | task status paused/stopping/failed, markers, checkpoints, Excel | CODE_PATH_MATCH + OFFLINE_PASS (API entry and Agent state verified separately; combined API+Agent not re-run) | paused never-started Run routes to Start (UI) | browser not tested |
| Generator checkpoint write failure | Real-Worker fault injection PASS 2/2: batch 2 write OSError → group failed, no next batch, Resume retries only batch 2 | Tasks/History show failed Run | `GET /api/tasks/{id}`, `/api/runs/{id}` | `uat_workflow._write_generation_json(required=True)` | `test_graceful_generator_real_worker.py` | `CHECKPOINT_WRITE_FAILED`, `pipeline_status=EXECUTION_FAILED`, batch files | CODE_PATH_MATCH + OFFLINE_PASS (backend); API Resume for that Run not executed (CLI resume) | production fix | UI Resume on that Run only source-verified |
| Active time / Token usage | Control-layer numeric 3/3 PASS; UI reads `active_elapsed_seconds` / token fields | Tasks/Monitor timing & tokens | task/monitor APIs | `active_timing`, run artifacts | `test_active_timing_offline.py` | task context timing fields | PARTIAL (control PASS; real-Worker numeric not re-run) | none | No Worker-level delta assertion |
| History / Excel download | New-Run History list/detail/files/requirements/export/log PASS; old records untouched | History page open/download | `/api/runs`, `/api/runs/{id}`, `/api/runs/{id}/files`, `/export`, `/export/log` | `run_index`, `case_store` | same integration test | Run Index + real files/Excel bytes | CODE_PATH_MATCH + OFFLINE_PASS (API); BROWSER_NOT_TESTED | none | Browser download not clicked |
| Concurrency limit / queue | 3-Run Stop All with configured limit=2; identity/capacity 9/9 | Header limits + Task Centre queue | `/api/system/limits`, `/api/system/queue` | `control.load`, `scheduler.promote` | integration/identity tests | running/queued lists | CODE_PATH_MATCH + OFFLINE_PASS | none | Config remains 1-2 by product policy |



