# Bank AI UAT V2

**An evidence-governed AI agent for generating, reviewing and managing banking User Acceptance Testing (UAT) cases.**

Bank AI UAT V2 combines LangGraph orchestration, deterministic Python validation, LLM semantic reasoning and human review. The core rule is that a model may propose content, but it cannot grant itself business evidence, repair permission or final approval.

This repository is the streamlined academic submission. It includes the application, synthetic banking knowledge, Skills, offline tests and one English document containing two complex banking requirements, together with its manually written reference cases. Historical generation, scoring and comparison outputs are not distributed. New runs create their own artifacts locally.

This is an engineering research prototype, not a certified banking production system. The original Streamlit interface is retained as a legacy entry point. The V2 React interface is the recommended entry point.

## 1. Quick start for the examiner

### Prerequisites

- Windows 10/11 and PowerShell (the original development platform).
- Python 3.12; confirm with `python --version`.
- Node.js 18 or later and npm; confirm with `node --version` and `npm --version`.
- Git (or download the repository ZIP from GitHub).
- An API key only for real model generation, AI Assistant generation and independent scoring. Demo and fake-model offline tests do not need one.

```powershell
git clone https://github.com/chunyusongyue-creator/Enterprise-UAT-generation-review.git
cd Enterprise-UAT-generation-review
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt -r requirements_v2.txt -r requirements_bank_v1.txt
cd frontend
npm ci --no-audit --no-fund --ignore-scripts
npm run build
cd ..
.\start_v2.ps1
```

Open **http://127.0.0.1:8765**. API documentation is available at `http://127.0.0.1:8765/api/docs`. The service binds to localhost. Keep the terminal open while using the platform. If PowerShell blocks the local script, use `powershell -NoProfile -ExecutionPolicy Bypass -File .\start_v2.ps1` for this invocation only.

The legacy Streamlit compatibility entry is still available and is **not** the recommended entry:

```powershell
.\start_v2.ps1 -WithStreamlit
```

Open `http://127.0.0.1:8501` for that legacy interface. Root `main.py` is disabled and exits non-zero; it is not a supported startup path.

The commands explicitly install both the core and V2 dependencies; `start_v2.ps1 -Install` by itself in the original launcher only installs the V2 dependencies. The prebuilt frontend is included if present, but rebuilding from `package-lock.json` is recommended. Python dependencies are pinned to the locally verified environment in the three requirements files. PDF input is optional; install `PyMuPDF` separately only if PDF uploads are required. Record installed versions with `.\.venv\Scripts\python.exe -m pip freeze` when reproducing an experiment.

### Demo without API credentials

Open Workbench and select Demo rather than Real mode. Run the synthetic demonstration and inspect Case Management, Quality and the available local editing functions. Demo data are marked as simulated and must not be interpreted as real model output or bank acceptance evidence.

### Real model configuration

Copy `.env.example` to `.env` in the repository root and set the API key for your chosen provider. Never commit `.env`.

```powershell
Copy-Item .env.example .env
notepad .env
```

Direct API is the simplest real-generation route. The model registry (`src/llm/model_registry.py`) maps the UI model to its endpoint, API model ID and required environment variable. DeepSeek uses `DEEPSEEK_API_KEY`; other configured providers have separate credentials. The optional fallback gateway uses `GINKA_API_KEY`. CodeBuddy CLI requires a separately installed and authenticated CLI. Provider availability, model access and charges depend on the examiner's account. BANK_V1 and its bounded ReAct options should be exercised through Direct API as exposed in V2.

## 2. Reproduce the two-requirement example

The retained input directory is `data/input/复杂requirement/` (the existing folder name is preserved so tests and application paths remain compatible).

| File | Purpose |
|---|---|
| `AI_UAT_2_Complex_Requirements.docx` | English requirements covering external bank transfer and transaction reversal |
| `AI_UAT_2_人工手写案例.xlsx` | Manually written reference cases for the same requirement document |

The reference workbook is a selected human-written case set, not a claim of complete acceptance-criteria coverage. Internal synthetic fixtures under `tests/`, `bank_v1_tests/`, `examples/` and `bank_uat/data/` are engineering test assets, not historical experiment results.

### Generate a new case set

1. Open Workbench; upload the English DOCX above.
2. Select Real, Direct API, the configured DeepSeek Flash option, and H2 (evidence-constrained execution). Enable BANK_V1 and bounded ReAct for the banking-enhanced experiment. Record the exact selected settings.
3. Start Preflight. Inspect mandatory and optional questions. If a question requests the reversal status, a simulated clarification can be: `The transaction status must be REVERSED, and the customer should see the UI label "Reversed".` If asked about notification channel, a simulated answer can be: `The transaction notification must be sent via SMS and App Push Notification.` Only answer the actual question presented. These answers are demonstration inputs, not independently verified bank policy. Leave optional undefined rules unanswered unless a valid business fact is supplied.
4. Submit answers for validation. Incorrect mandatory answers must not authorize generation; optional gaps can remain advisory. Use the explicit source-only path if deliberately testing without clarification.
5. Start generation. Use Task Centre to inspect background progress, stage logs and elapsed time. Stop and Resume can be exercised on a suitable isolated run; resume retains its original configuration and available checkpoint.
6. Open History after completion. Inspect Quality: Python Quality, AI Reviewer, BANK Evidence, Formal AC coverage, repair history and the independent Final Gate. A candidate may require human review even if its structural quality is high.
7. Download `UAT_Final.xlsx`. The original generation result is immutable with respect to subsequent Workspace edits.

Real LLM output is stochastic. The exact number of cases, wording, timing, token usage, score and final gate outcome need not match the original academic experiment.

### Score and compare AI and human cases

1. In Case Scoring, select the newly generated Excel and its corresponding `Requirements_Base.json` from the local Run directory. Select an available evaluator, record its model and scoring settings, and run independent scoring.
2. Score the retained human reference Excel against the same Base Requirement JSON, using the same evaluator and rubric. If testing a clarified scope instead, state it explicitly and keep both groups on the same scope.
3. In Model Comparison, upload each group's `evaluation_results.json` and corresponding UAT file. Optional metadata, usage, timing and plan files can be added if available. Supply the shared requirement denominator (two for this example). The page supports two or three groups and calculates the comparison in Python without another model call.

Historical scores and timing results are reported in the separately submitted academic report, not bundled as pre-generated files in this code repository. Generate new results locally to reproduce the procedure. A quality score, candidate AC coverage and a Final Gate decision are distinct metrics; none is a real-bank acceptance certificate.

## 3. Architecture

```mermaid
flowchart LR
  UI[React / TypeScript / Ant Design] --> API[FastAPI]
  API --> S[Scheduler]
  S --> W[Pipeline Worker]
  W --> G[LangGraph UAT Workflow]
  G --> LLM[Direct API / CodeBuddy CLI]
  G --> BANK[BANK Evidence and Repair Gates]
  G --> ART[Run-scoped Artifacts / Checkpoints]
  API --> WS[Workspace / Chat / Evaluation]
  WS --> ART
```

| Layer | Responsibility |
|---|---|
| `frontend/` | React 18, TypeScript, Vite and Ant Design user interface |
| `api/` | FastAPI routes, schemas, uploads, Run-scoped operations and error handling |
| `uat_services/` | Scheduler, worker lifecycle, Run locks, stores, history, scoring and workspace operations |
| `ai_main.py`, `src/graph/uat_workflow.py` | Generation entry point and LangGraph orchestration |
| `bank_uat/` | Evidence registry, Formal AC, gap detection, clarification, validation and governed repair |
| `src/llm/` | Model registry, API and CLI adapters, request controls |
| `src/uat_chat/` | Intent recognition, context, proposals, local review and AI editing |
| `.codebuddy/skills/` | Four reusable domain and task-specific Skills |
| `tests/`, `tests_v2/`, `bank_v1_tests/` | Deterministic checks, fake-model tests and integration assets |

A Run freezes the model, backend, prompt, BANK settings and checkpoint scope. The four Skills are `banking-requirement-guard`, `requirement-extraction`, `uat-quality-review` and `uat-test-generation`. Direct API injects relevant skill instructions; CodeBuddy can use its native skill context. The BANK tool set comprises `read_requirement`, `read_formal_ac`, `check_explicit_amount_limits` and `lookup_risk_questions`. The tools are read-only; synthetic knowledge supplies risk hints, never business authority. No vector-database RAG, fine-tuning, MCP or world-model implementation is claimed.

## 4. End-to-end generation

```mermaid
flowchart TD
  A[Upload and Parse] --> B[Extract Base Requirements]
  B --> C[Preflight and Validated Clarification]
  C --> D[AI Enhancement and Integrity Guard]
  D --> E[Formal AC and BANK Scenario Planning]
  E --> F[Generator]
  F --> G[Python Quality / AI Reviewer / BANK Evidence]
  G --> H{Issues?}
  H -->|Eligible| I[Governed Repair: Gate 1 / Optional ReAct / Gate 2 / Batch]
  I --> G
  H -->|Finished or unresolved| J[Classification and Independent BANK Review]
  J --> K[Coverage / Traceability / Final Gate]
  K --> L[Excel and History]
  L --> M[Human or AI Workspace Editing]
  L --> N[Independent Scoring and Comparison]
```

The feedback edge is bounded to at most three repair rounds. It does not imply an unlimited loop. Independent scoring is outside the generation approval path.

## 5. Python and LLM responsibilities

| Stage | Python checks and controls | LLM role / decision boundary |
|---|---|---|
| Parsing and extraction | File parsing, structure, requirement identity and AC boundaries | Interpret requirements when semantic extraction is required |
| Preflight | Fixed gap rules, question identity, mandatory/optional state | Detect semantic gaps and formulate questions; never auto-answer |
| Clarification | Run/document binding, answer state, completeness | Judge relevance and sufficiency; rejected mandatory answers remain unresolved |
| Enhancement | Source and identity integrity, fallback to authoritative inputs | Improve wording without independently adding business facts |
| Formal AC and BANK | Source, hash, AC mapping, approved clarification, tool arguments and budget | Scenario planning, tool selection and interpretation |
| Generator | Batch scope, output schema, completeness, identity | Draft executable cases from supported requirements |
| Python Quality | Required fields, placeholders and deterministic format | No semantic approval from Python alone |
| AI Reviewer | Structured issue identity and scope | Check semantic alignment, test design and expected results |
| BANK Evidence | Formal evidence references, source authority and case binding | Semantic attribution where supported; unsupported evidence remains unresolved |
| Repair Gate 1 | Eligibility, scope, current version and budget | No self-authorization by the model |
| Repair ReAct | Read-only tool whitelist, arguments and observations | Investigate specific unresolved issues when authorized |
| Repair Gate 2 | Run, case, version, issue, round, fields, evidence and budget binding | No repair without explicit authorization |
| Batch Repair | At most five cases per batch, permitted fields, scope and overwrite guards | Produce authorized repair drafts |
| Recheck | Same-version validator/evidence checks, legal rollback | Re-review corrected semantics within the bounded feedback loop |
| Final Gate | Coverage, status and independent safety conditions | Semantic judgments do not override the deterministic delivery decision |
| Workspace editing | Case identity, version, duplicate/type/boundary checks and audit | Intent understanding and draft generation; human confirmation remains separate |

Python enforces what can be verified deterministically. LLMs interpret natural language but cannot guarantee correct banking semantics or establish formal source authority.

## 6. Governed Repair Agent and evidence safety

The unified repair agent replaces the former ordinary/extra-repair arrangement. Observation Zero records the initial review state. Gate 1 selects `SKIP_INVESTIGATION`, `INVESTIGATE` or `NEED_HUMAN`; optional bounded ReAct retrieves only permitted evidence. Gate 2 binds permission to the exact repair target and fields. Authorized cases are packed into batches of at most five. One initial repair and at most two feedback repairs are permitted. Rechecks use the same case version, and passed cases are locked against unnecessary repair. Legal rollback is supported; no fourth round is permitted.

The main graph includes BANK evidence review where applicable, while an independent BANK safety review and Final Gate remain separate. The Base Requirement and approved clarification supply business authority. AI Enhancement and synthetic risk hints cannot create new bank rules. Formal AC identities, source hashes and case versions remain traceable. Post-hoc candidate references do not establish formal evidence by themselves. Duplicate deletion is blocked when it removes unique Formal AC coverage; unresolved cross-requirement equivalence requires human judgment. `PASS`, `FALSE`, `NEED_HUMAN` and `NOT_RUN` are governance classifications, not real UAT execution results.

## 7. Runtime reliability and operational controls

- Run-scoped workspace isolation, worker identity checks and locks.
- Background execution with Scheduler, Task Centre and stage logs.
- Per-task Stop, Resume, Stop All, checkpoint restoration and bounded repair budgets.
- Dynamic batching, adaptive time estimates and persisted generation summaries.
- Indexed task lookups, process and directory-signature caches to reduce repeated scans.
- Local one-second UI timing without increasing API polling frequency.
- Lifecycle filtering that separates temporary Preflight from formal generation history.
- Chinese/English UI support; business case content is intended to follow the original requirement language.

Historical local API measurements reported during development were above 180 s for task listing before optimization and approximately 1.1 s cold / 70 ms warm afterward; case loading changed from approximately 26.1 s to 101 ms cold / 59 ms warm; workspace lookup changed from approximately 3.26 s to 8 ms. These are historical local API measurements, not newly reproduced benchmarks or complete browser response times.

## 8. AI Assistant and human-in-the-loop editing

AI Assistant can target a Run, an individual Case or All Cases. It uses current workspace context and the original Run's model/backend/prompt configuration. ADD, EDIT and REGENERATE produce proposals rather than silently changing the original output. Local review and draft governance inspect the proposal, including test-type preservation, boundary-test content consistency, exact duplicates, high-similarity warnings and business-limit evidence. A blocked proposal may be displayed but must not be saved. Save-time validation checks the current workspace again, together with proposal identity, version and content fingerprint.

A confirmed user-supplied business fact is stored separately in `uat_chat/requirement_supplements.json` with Run, Requirement, Case and source information. This Workspace Requirement Supplement is not an overwrite of Base, Enhanced or original generation evidence. User confirmation in this research tool is not independent bank authorization. Lightweight Python conflict/relevance checks do not replace business judgment.

A successful AI save remains Human Pending Review and AI Not Re-reviewed unless a valid independent semantic review exists. Local Validator PASS is not a new generation Final Gate PASS. The original `UAT_Final.xlsx` remains protected. Current Provenance is based on effective content changes rather than historical edit counts. Operation-level Undo reverses selected fields, preserves independent later changes, detects same-field conflicts and prevents repeated undo. User instructions, proposal results, before/after values and operations are audited. Human-added cases and stale versions receive existing protection. Real models may still return unsuitable drafts or insufficient evidence; the interface should expose the actual result, not assume every regeneration succeeds.

## 9. Independent scoring

| Dimension | Weight |
|---|---:|
| Requirement alignment | 25 |
| Test steps | 20 |
| Expected result | 20 |
| Preconditions and test data | 15 |
| Traceability | 10 |
| Clarity and consistency | 10 |

The scorer evaluates generated or uploaded cases independently of generation. Use the same evaluator, rubric and requirement scope for AI/human comparisons. Model Comparison combines two or three uploaded result groups through deterministic Python calculations; it does not re-score or call an LLM. Different evaluator/rubric settings require a comparability warning. Unknown token or timing data must remain unknown rather than being filled with zero.

## 10. Offline verification

FastAPI + React V2 is the official test and delivery path. The preserved Streamlit interface is a legacy compatibility entry and is tested separately; its failures do not block the V2 CI. Legacy browser checks live in `tests/legacy_browser/` and the legacy Streamlit workflow is manual-only. Root `main.py` is a disabled legacy entry (it never ran mandatory AI Enhancement / Enhancement Integrity Guard) and is not a supported run path.

No historical generation or evaluation directories are required for the self-contained tests. Some older integration tests in the original project referenced a historical Run; those references must be migrated to runtime-created test fixtures before claiming that the entire suite is portable. The source tests and synthetic fixtures are retained. Do not provide a real API key when running offline tests.

List the supported test groups:

```powershell
.\run_offline_tests.ps1 -ListOnly
```

Recommended targeted checks:

```powershell
.\run_offline_tests.ps1 -File tests/test_governed_repair_core.py
.\run_offline_tests.ps1 -File tests/test_bank_validator_repair_wiring.py
.\run_offline_tests.ps1 -File tests/test_bank_v1.py
.\run_offline_tests.ps1 -File tests_v2/test_draft_governance.py
.\run_offline_tests.ps1 -File tests_v2/test_ai_case_operations.py
.\run_offline_tests.ps1 -File tests_v2/test_preflight_retry_recovery.py
.\run_offline_tests.ps1 -File tests_v2/test_final_ui_api_contracts.py
.\run_offline_tests.ps1 -File tests_v2/test_cold_start_estimate.py
.\run_offline_tests.ps1 -File tests_v2/test_process_identity.py
.\run_offline_tests.ps1 -File tests/test_scoring_worker_offline.py
```

BANK tests are maintained once at `tests/test_bank_v1.py`; `bank_v1_tests/` retains the other independent BANK tests and benchmarks. GitHub Actions runs the V2 workflow automatically on push/pull request. The legacy Streamlit workflow is manual-only (`workflow_dispatch`) and reports its own failures without blocking V2.

The offline runner executes unittest discovery with `UAT_OFFLINE_TESTS=1`. Before discovery it materializes small synthetic Run fixtures from the retained two-requirement document when the excluded historical archives are absent. If invoking `python -m unittest` directly on a clean clone, run `python tests/prepare_offline_fixtures.py` first. Fake SDK/CLI tests exercise real worker and graph paths where their fixtures are available. Consult [the test index](docs/OFFLINE_TEST_INDEX.md), [acceptance ledger](docs/OFFLINE_ACCEPTANCE_MASTER.md) and [production path parity notes](docs/PRODUCTION_TEST_PATH_PARITY.md) for the scope of historical verification. Their recorded results are not a new clean-clone test run. Do not combine overlapping test counts or treat a Fake LLM pass as a real-model or browser acceptance test. Browser E2E and complete fresh-machine verification remain separate work.

For frontend checks:

```powershell
cd frontend
npm run typecheck
npm run build
cd ..
```

## 11. Repository layout and local outputs

```text
api/                         FastAPI application and routes
frontend/                    React source, npm lockfile and optional built assets
src/                         Model access, graph, export, scoring and AI Assistant
bank_uat/                    Banking evidence, tools, validation and repair
uat_services/                Runtime and Workspace services
.codebuddy/skills/           Agent Skills
bank_v1_tests/               Banking tests
tests/                      Offline and integration tests
tests_v2/                   V2 API and contract tests
examples/                    Small synthetic engineering examples
data/input/                  Two-requirement input and human reference workbook
data/output/                 Local generation outputs (not committed)
data/evaluation/             Local scoring outputs (not committed)
data/comparison/             Local comparison outputs (not committed)
test_artifacts/             Local test outputs (not committed)
```

The application recreates runtime directories as needed. The submission does not ship local API keys, virtual environments, historical run outputs or uploaded-file caches. Keep synthetic code fixtures and input samples separate from private runtime data.

## 12. Troubleshooting and limitations

| Problem | First action |
|---|---|
| Python dependency or startup error | Confirm Python 3.12 and install all three requirements files in `.venv` |
| Frontend missing or stale | Run `npm ci` and `npm run build`, then restart V2 and refresh the browser |
| Authentication or model error | Verify the provider key and model access; inspect the model registry; never disclose keys |
| Preflight does not allow generation | Inspect unresolved mandatory questions and submit valid business answers |
| Draft cannot be saved | Inspect evidence/governance reasons; do not bypass validation or invent facts |
| Final Gate requires review | Inspect evidence and open gaps; candidate coverage does not imply approval |
| Offline test references an old Run | Use a runtime-created fixture; do not restore a whole historical output directory to Git |
| PDF parser unavailable | PDF support is optional; install `PyMuPDF` separately (`pip install PyMuPDF`) only if PDF uploads are needed |

The Windows launch and process-control path is the supported reproduction environment. Cross-platform execution, exact Python environment locking, real browser E2E and every legacy integration test have not been certified in this streamlined checkout. Production security, load testing, access-control certification and independent model-risk approval are out of scope. Real model outputs may vary, and scoring is not a substitute for human UAT.

**Design principle:** LLMs handle semantic understanding, generation and repair suggestions; Python enforces evidence boundaries, authorization, version integrity, state transitions and delivery controls; humans retain business confirmation and review authority.
