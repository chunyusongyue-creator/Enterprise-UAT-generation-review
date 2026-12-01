# Bank AI UAT V2

**An evidence-governed AI agent for turning banking business requirements into traceable UAT test cases.**

Bank AI UAT V2 combines deterministic Python checks with LLM semantic reasoning to generate,
review, repair, score and compare UAT test cases. It is designed around one rule: an LLM may
propose semantic content, but it may not grant itself evidence authority, repair permission,
state transitions or final delivery approval.

This is an engineering research prototype and local acceptance platform. It is **not** a
certified production banking system; production use would require independent security,
data-protection, model-risk, operational and regulatory certification.

> Chinese quick start and menu guide: [README_V2.md](README_V2.md).
> The original Streamlit application (`app.py`) remains available as a legacy interface.

---

## 1. Project Overview

The platform automates the path from a banking requirement document to an editable,
auditable UAT case set:

- Python requirement extraction preserves requirement identity and structure.
- Preflight combines deterministic gap rules with one bounded semantic review.
- Human clarification answers are validated before they can become evidence.
- AI Enhancement improves requirement wording but never becomes an independent authority.
- BANK evidence and Formal AC governance constrain what counts as a formal source.
- Generator, Python Quality, AI Reviewer and BANK Evidence Validator run as separate stages.
- A three-round Governed Repair Agent performs only Python-authorized, evidence-bound repairs.
- Final Gate, coverage, traceability and independent evaluation remain separate decisions.
- All writes happen in a Run-scoped workspace; the original `UAT_Final.xlsx` is never overwritten.

The project is intentionally hybrid. Python owns repeatable identity, schema, scope, budget,
authorization, state and artifact checks. LLMs own semantic interpretation, drafting, review
and repair suggestions. Neither layer is asked to do the other's job.

---

## 2. Architecture

```mermaid
flowchart LR
  UI[React / TypeScript / Vite] --> API[FastAPI]
  API --> S[Scheduler]
  S --> W[Pipeline Worker]
  W --> G[LangGraph UAT Workflow]
  G --> LLM[Direct API or CodeBuddy CLI]
  G --> BANK[BANK_V1 Evidence / Validators]
  G --> ART[Run-scoped Artifacts / Checkpoint]
  API --> WS[Case Workspace / Chat / Evaluation]
  WS --> ART
```

| Layer | Responsibility |
|---|---|
| `frontend/` | React 18, TypeScript, Vite, Ant Design workbench |
| `api/` | FastAPI routes, schemas, sessions, uploads, Run-scoped APIs |
| `uat_services/` | Scheduler, task context, Run locks, launch, stores, history, scoring uploads |
| `src/graph/uat_workflow.py` | LangGraph generation, review, governed repair and finalization |
| `bank_uat/` | Evidence, Formal AC, clarifications, validators, gates, governed repair authority |
| `src/uat_chat/` | AI Assistant, proposals, Local Reviewer, workspace operations and audit |
| `src/llm/` | Direct API / CodeBuddy clients and request admission control |
| `tests/`, `tests_v2/` | Offline Fake SDK/CLI, real Worker, API and UI-contract tests |

Execution modes:

- **Direct API** uses the configured model endpoint and model adapter.
- **CodeBuddy CLI** uses the installed CLI with the selected model and prompt version.
- A submitted Run freezes Run ID, Backend, Model, Generator Prompt, BANK_V1/ReAct settings,
  requirements, environment and checkpoint scope.
- Skills are loaded through the production prompt mechanism; Direct API injects the skill
  content, while CodeBuddy can load its native skill context.
- Every Run writes its own logs, checkpoints, evidence, review artifacts and workspace files.

The four supported skills are:

- `banking-requirement-guard`
- `requirement-extraction`
- `uat-quality-review`
- `uat-test-generation`

The four read-only BANK tools are:

- `read_requirement`
- `read_formal_ac`
- `check_explicit_amount_limits`
- `lookup_risk_questions`

No vector-database RAG, fine-tuning, self-evolving training, MCP or world-model capability is
claimed by this repository.

---

## 3. End-to-End Workflow

```mermaid
flowchart TD
  A[Document Upload] --> B[Python Requirement Extraction]
  B --> C[Preflight / Gap Analyzer]
  C --> D[Human Clarification Validation]
  D --> E[AI Enhancement]
  E --> F[Enhancement Integrity Check / Fallback]
  F --> G[Formal AC Identity]
  G --> H[BANK Scenario Planner / Bounded ReAct]
  H --> I[Generator]
  I --> J[Python Quality]
  J --> K[AI Reviewer]
  K --> L[BANK Evidence Validator]
  L --> M[Governed Repair Agent: Gate1 / ReAct / Gate2 / Batch Repair]
  M --> N[Case Classification: PASS / FALSE / NEED_HUMAN / NOT_RUN]
  N --> O[Independent BANK Safety Review]
  O --> P[Coverage / Traceability / Final Gate]
  P --> Q[Excel / Summary / History]
  Q --> R[Human or AI Workspace Modification]
  R --> R1[Draft Governance: Type / Duplicate / Evidence / Supplement]
  R1 --> R2[Pre-save Revalidation and Operation Audit]
  R --> S[Independent Scoring]
  S --> T[2–3 Group Model Comparison]
```

The independent scoring and comparison path is an evaluation workflow, not a mandatory gate
inside generation. AI Chat and Case Management modify only the Run workspace and never rewrite
the original generated Excel.

---

## 4. Hybrid Python and LLM Validation

| Stage | Python deterministic checks | LLM semantic checks | Pass condition | Failure handling |
|---|---|---|---|---|
| Requirement extraction | Identity, structure, duplicates, AC boundaries | Requirement interpretation | Stable requirement/AC identity | Reject or preserve as gap |
| Preflight | Fixed gap rules, blocking classification | One semantic gap review | Questions are well-formed and non-duplicated | Degrade to Python report; never auto-answer |
| Clarification | Ownership, Run/document fingerprint, structural completeness | Answer relevance and sufficiency, one batch call | `ANSWERED_VALID` only | Mandatory rejection blocks confirmation; optional rejection is advisory |
| AI Enhancement | Source/identity guard, integrity fallback | Fact-preserving semantic enhancement | Enhanced text keeps facts and authority | Fallback to Base Requirement |
| Formal AC | Identity, source, hash, approved clarification scope | Semantic AC interpretation | Formal identity remains stable | Protected as `NEED_HUMAN` |
| BANK ReAct | Tool whitelist, argument/schema, budget, real observation | Tool choice and interpretation | Observation is real and traceable | Refuse or `NEED_HUMAN` |
| Scenario planner | Schema and supported/needs-confirmation state | Scenario decomposition | `SUPPORTED` or `NEEDS_CONFIRMATION` | Human confirmation |
| Generator | Scope, structure, batch completeness, language boundaries | Case generation | Valid batch and required coverage | Retry/fallback; never fabricate |
| Python Quality | Required fields, placeholders, deterministic format | — | Python quality PASS | Repair or reject |
| AI Reviewer | Issue schema and scope | Semantic quality review | Reviewer PASS | Issues enter governed routing |
| BANK Evidence | V1/V2 evidence identity, source, hash | Semantic consistency | Evidence status is valid for the exact case | `NEEDS_EVIDENCE` / `FAIL` |
| Gate 1 | Eligibility, case version, scope, evidence basis, budget | — | `SKIP_INVESTIGATION` or `INVESTIGATE` | `NEED_HUMAN` |
| Repair ReAct | Tool whitelist, arguments, observations, budget | Optional read-only investigation | Evidence sufficient | No authorization |
| Gate 2 | Run/Case/Version/Issue/Round/Fields/Evidence/Budget binding | — | Explicit authorization object | No repair |
| Batch Repair | Max 5 cases, field scope, overwrite checks | Repair drafting | Authorized fields only | Reject illegal repair |
| Re-review | Same case version, evidence recheck | Reviewer recheck | PASS or legal rollback | No fourth round |
| Final Gate | Independent status and coverage checks | Independent BANK safety review | Final Gate status | `NEEDS_REVIEW` |
| Case editing | Workspace isolation, version conflict, field diff, operation audit | AI draft + Local Review | User-confirmed save only | Undo conflict / reject |
| AI draft governance | Type coverage, duplicate normalization, boundary evidence, pre-save recheck | Test objective and business relevance | No blocking reason + trusted save checks | Block save or `NEED_HUMAN` |

Python cannot independently decide all natural-language banking semantics. LLM output is not
authorization. Reviewer prose is not formal evidence.

---

## 5. Governed Repair Agent

The production graph has one unified three-round Governed Repair Agent. It replaces the older
Ordinary Repair + Extra Repair architecture.

- **Observation Zero:** the initial Python/Reviewer/BANK state is recorded before any repair.
- **Gate 1 (Python):** decides whether an issue can be investigated.
  - `SKIP_INVESTIGATION` when deterministic evidence is already sufficient.
  - `INVESTIGATE` when read-only evidence is required.
  - `NEED_HUMAN` when business confirmation is required or evidence is absent.
- **Conditional ReAct:** read-only, bounded and tool-whitelisted. It cannot write files,
  modify cases or invent observations.
- **Gate 2 (Python):** authorizes a specific repair with explicit binding to Run, Case,
  Version, Issue, Round, fields, evidence and budget.
- **Batch Repair:** dynamically packs at most five cases; each repair is authorized
  independently.
- **Feedback:** one initial repair plus at most two feedback repairs in the same case/version.
- **Recheck:** Python validator plus AI Reviewer must recheck the same version.
- **PASS lock:** a case that already passed both reviews is never repaired.
- **Legal rollback:** only a verified legal version can be restored.
- **No fourth round, no independent Extra Repair.**
- **Delete protection:** AC coverage loss blocks deletion. A pure duplicate-delete issue is
  routed to Gate 1 as `NEED_HUMAN`; an explicit legal rewrite scope may enter the normal path.
  Cross-Requirement association is not fabricated by the single-Requirement case schema.

BANK Evidence is part of graph review and repair routing; independent BANK final review remains
a separate safety layer.

---

## 6. Evidence Governance and Banking Safety

- **Base Requirement** is the original authority.
- **Approved Clarification** is a legal supplement with source and fingerprint checks.
- Clarification actions distinguish `ADD_NEW_AC`, `SUPPLEMENT_EXISTING_AC` and no-gap cases.
- **Formal Evidence Registry** binds formal AC identity to its source and hash.
- **AI Enhancement is never an independent authority.**
- **BANK_V1 synthetic knowledge is risk-hint-only** and cannot become formal evidence.
- The Generator's native AC claim is preserved; post-hoc claims cannot turn into PASS.
- Evidence version and case version are bound together.
- BANK validator statistics are not the same as coverage or final acceptance.
- Formal AC candidate coverage is **not** formal acceptance or quality PASS.
- The independent Final Gate decides delivery status.
- Insufficient evidence remains `NEED_HUMAN`; it is never auto-approved.

---

## 7. Runtime Reliability and Performance

- Run-scoped locks and workspace isolation.
- Verified Worker process identity.
- Background execution through Scheduler → Worker.
- Graceful per-task Stop and global Stop All.
- Checkpoint Resume using the original Run ID, configuration and completed batches.
- Completed batches are never regenerated; repair rounds and budget are restored.
- Adaptive Timeout remains unchanged by display-layer work.
- Dynamic batching and Run-scoped artifacts.
- Task lifecycle management and Scheduler snapshot.
- Hash-map task index and process caches.
- Directory-signature caches with explicit invalidation.
- Front-end local one-second timing, with no extra API polling.
- Preflight-only records are excluded from formal Task Centre/History using lifecycle evidence.

Existing local API measurements (not full browser timings, not a new benchmark):

| Endpoint | Before | After |
|---|---|---|
| `/api/tasks` | >180 s timeout | 1.1 s cold / ~70 ms warm |
| Cases API | 26,122.6 ms | 101 ms cold / ~59 ms warm |
| Workspace API | 3,262 ms | ~8 ms |

The main task-query improvement replaced an O(R×J) Run/Job scan with hash-map indexes plus
short-lived snapshot caches. These numbers are historical local measurements and must not be
presented as a new experiment or as complete browser response time.

---

## 8. AI Assistant and Human Review

The AI Assistant is Run-scoped and Workspace-scoped:

- Target Run and Target Case; `All Cases` is supported for whole-Run consultation.
- Case details come from the current Workspace version, not the stale original row.
- Target Case / `All Cases` selection is sent with the Run and current Case version.
- The original Run model, Backend and Generator Prompt stay locked.
- AI drafts are proposals; they do not edit the workspace before explicit confirmation.
- Local Reviewer checks a draft; a draft cannot pretend to be a saved modification.
- Human Added cases are protected from AI modification.
- Version conflicts reject stale saves.
- **Current Provenance** is derived from original content vs current content plus effective
  field-level operations, not from historical edit counts.
- Human/AI Modified markers disappear when their content effect is no longer present.
- **Operation-level Undo** restores only the fields of one operation.
- Later changes to other fields are preserved; same-field conflicts are blocked.
- Repeated Undo is rejected by the backend and reflected in the UI.
- Full Before/After, operation identity, source, versions, Undo state and legacy audit records
  are shown in one Operation Log.
- `UAT_Final.xlsx` remains immutable; confirmed edits live in the Run workspace/review versions.

Draft governance is deterministic for the parts Python can prove:

- **Test Type Preservation:** changing the only Positive/Negative/Boundary Case that carries a
  Requirement's necessary test objective is blocked. A type change is allowed only when another
  valid Case still covers the original type and the draft's Scenario/Data/Steps/Expected Result
  actually support the new type.
- **Duplicate Case Prevention:** ADD/EDIT/REGENERATE drafts are normalized against other
  Workspace Cases (Requirement, scenario, preconditions, test data, steps, expected result).
  Exact duplicates are blocked with the other Case ID; high similarity is shown as a human-review
  warning, not as proof of semantic duplication.
- **Evidence-grounded Boundary Testing:** a draft may not invent a business maximum/minimum,
  count or time limit. The limit must be present in the Base Requirement, approved clarification
  or a user-confirmed Workspace Requirement Supplement. Ordinary test data (for example a
  starting balance) is not treated as a business rule.
- **Workspace Requirement Supplements:** a user-confirmed fact is stored in
  `uat_chat/requirement_supplements.json`, bound to Run, Requirement and Case, and used only for
  that Run's later edits. Original Requirements, Enhancement files and generation evidence are
  never rewritten.
- **Pre-save Revalidation:** Confirm Save re-reads the current Workspace and repeats the
  applicable type, duplicate and evidence checks. A blocked draft cannot bypass the checks by
  calling the save API directly.
- **User Prompt Audit:** Case Management AI Edit/Regenerate requests record the full user
  instruction, Case/Requirement, Proposal or result status, blocking reason and operation time
  even when the model returns no draft or the draft is blocked.
- **Human Review Remains Separate:** save produces a Workspace candidate in Pending Review;
  the AI status is Not Re-reviewed unless a valid full semantic review exists. Current
  Provenance and field-level Undo remain based on actual content.

Local Reviewer is not the same as the independent AI Reviewer in the generation pipeline.
Manual/AI workspace modifications are never treated as a new pipeline PASS.

---

## 9. Independent Evaluation and Comparison

Independent Scoring evaluates generated or uploaded cases with a fixed rubric. It is separate
from the generation model and never regenerates cases.

| Dimension | Weight |
|---|---:|
| Requirement Alignment | 25 |
| Test Steps | 20 |
| Expected Result | 20 |
| Preconditions and Test Data | 15 |
| Traceability | 10 |
| Clarity and Consistency | 10 |

AI and human case sets use the same scoring rules. Base-only and approved-clarification
coverage are reported separately, with a clearly stated shared Requirement/AC denominator.
Unknown data remains `UNKNOWN` / `N/A`, never zero.

Model Comparison now compares **2–3 uploaded result groups** only. Each group supplies its
`evaluation_results.json` and UAT Final file, with optional usage, timing, plan and evaluation
metadata. The engine is deterministic Python, calls no LLM and does not re-score. Different
evaluator models or rubric versions trigger an explicit comparability warning.

---

## 10. Engineering Verification

Verification layers:

- Offline Fake SDK / Fake CLI tests with no external model calls.
- Production Worker and real LangGraph tests.
- FastAPI HTTP integration tests.
- Fault injection and checkpoint recovery.
- Stop / Resume / Stop All and Run isolation.
- BANK evidence wiring, Gate 1 / Gate 2 and three-round repair.
- Duplicate Delete Protection and AC coverage preservation.
- Preflight recovery and lifecycle filtering.
- Case operation audit and field-level Undo.
- Excel compatibility and upload scoring reads.
- This round's bilingual, task-control, timing and 2–3 group comparison contracts.

Canonical offline runner:

```powershell
.\run_offline_tests.ps1 -List
.\run_offline_tests.ps1 -File tests/test_governed_repair_core.py
```

Test index: [docs/OFFLINE_TEST_INDEX.md](docs/OFFLINE_TEST_INDEX.md).  
Acceptance ledger: [docs/OFFLINE_ACCEPTANCE_MASTER.md](docs/OFFLINE_ACCEPTANCE_MASTER.md).

Do not add counts from different test batches into a single “total test” claim. Distinguish
code implemented, offline tests passed, real-model execution and browser verification.
Browser interaction remains `BROWSER_NOT_TESTED` unless an isolated browser run is explicitly
performed.

---

## 11. Experimental Results and Limitations

The repository contains multiple historical experiment batches with different dates, models,
prompts and scoring scopes. They must be read per Run, not merged into one new experiment.

Existing evidence includes:

- Original prompt/model selection experiments.
- AI vs human case-quality comparisons.
- Real DeepSeek runs and their Run-scoped artifacts.
- Requirement and Formal AC coverage.
- BANK Validator results and Final Gate status.
- Token and timing observations.

Limitations:

- A score such as `98.64`, Python Quality `100`, and a Final Gate PASS are different metrics.
- The independent score is not a business acceptance certificate.
- Human effort estimates from external research are not paired measurements.
- Historical runs may contain only single-language reasons or incomplete field-level audit.
- Browser behavior is not fully automated in this environment.
- Real banking production certification, load testing and model-risk approval are out of scope.

---

## 12. Installation and Usage

### Requirements

- Windows 10/11 with PowerShell 5.1+ (the current local setup).
- Python 3.12 with the project `.venv`.
- Node.js 18+ and npm for the React build.

### Install

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -r requirements_v2.txt
cd frontend
npm install --no-audit --no-fund --ignore-scripts
npm run build
cd ..
```

### Configure

Create `.env` locally; never commit or display real secrets.

```dotenv
DEEPSEEK_API_KEY=<your-key>
GINKA_API_KEY=<optional-gateway-key>
```

Model, Backend and Prompt selection are made in the UI and frozen into the Run. Demo mode uses
the existing synthetic fixture and calls no model.

### Start V2

```powershell
.\start_v2.ps1 -Install   # first run: dependencies + frontend build
.\start_v2.ps1            # normal local service
```

- V2 UI: `http://127.0.0.1:8765`
- API docs: `http://127.0.0.1:8765/api/docs`
- Vite development: `.\start_v2.ps1 -Dev` (`5173`, proxy to `8765`)
- Legacy Streamlit: `.\start_v2.ps1 -WithStreamlit` (port `8501`)

Typical workflow: upload → Preflight → answer mandatory/optional questions → start generation
→ monitor Task Centre → Stop/Resume if needed → inspect History/Quality → open Case Management
or AI Assistant → save review versions → optionally run Independent Scoring / Model Comparison.

The Demo Run uses the existing `demo_fixture` path. It consumes no real model token and is
marked `demo_mode`; it is not a real experiment.

---

## 13. Project Structure and Troubleshooting

```text
frontend/src/pages/       Workbench, Tasks, History, Cases, Assistant,
                          Quality, Monitor, Settings, Comparison, CaseScoring
frontend/src/components/  AppLayout, ChatPanel, QualityScoringUploads,
                          SectionCard, StatusTag, JsonBlock
api/routers/              tasks, runs, cases, chat, quality, scoring, system, ...
uat_services/             scheduler, task_context, pipeline launch, case stores,
                          history, task lifecycle, scoring uploads
src/graph/uat_workflow.py Generation graph and governed repair orchestration
bank_uat/                 evidence, Formal AC, clarifications, validators, gates
src/uat_chat/             assistant, proposals, memory, intent, operation semantics
tests/                    offline and real-Worker tests
tests_v2/                 isolated API/UI contracts and task lifecycle tests
data/output/runs/         Run-scoped artifacts
start_v2.ps1              local launcher
```

Troubleshooting entry points:

| Symptom | First location |
|---|---|
| Requirement parse / identity issue | `src/requirements/`, `bank_uat/formal_evidence.py` |
| Preflight gap or clarification issue | `bank_uat/gap_analyzer.py`, `bank_uat/clarifications.py`, `uat_services/clarification.py` |
| Generator / batch failure | `src/graph/uat_workflow.py`, `generation_batches/` |
| Reviewer issue | `reviewer_batches/`, `bank_uat/reviewer*`, `repair_loop/` |
| BANK evidence failure | `bank_v1/case_evidence.json`, `bank_uat/evidence*` |
| Repair authorization | `bank_uat/governed_repair.py`, `repair_loop/issue_controller` |
| Stop / Resume / checkpoint | `uat_services/scheduler.py`, `pipeline_launch.py`, Run checkpoint files |
| History statistics | `uat_services/run_index.py`, `run_summary.py` |
| Case Undo / provenance | `uat_services/case_meta.py`, `case_operations.py`, `api/routers/cases.py` |
| Scoring upload read | `uat_services/scoring_uploads.py`, `case_store.py` |
| API/frontend slowness | `api/routers/tasks.py`, `run_index.py`, Vite build |

### Core design principle

> **LLMs are responsible for semantic understanding, reasoning, generation and repair, while
> Python enforces deterministic validation, evidence authority, authorization, state
> transitions, operational boundaries and final delivery decisions.**

This is deliberate layered safety control. It does not rely on a single prompt to guarantee
banking correctness.
