# Governed Repair Agent (Unified Three-Round Agent)

Status: **COMPLETE (offline) — code freeze candidate.** The unified agent now
owns every automatic business Repair round inside the production LangGraph:

```
Generator
  -> Python Validator + AI Reviewer
  -> same-version dual PASS per Case -> PASS (locked, no Repair)
  -> Issue Gate (existing Reviewer issue routing)
  -> Gate 1 (Python: SKIP_INVESTIGATION / INVESTIGATE / NEED_HUMAN)
  -> optional real ReAct (LLM tool choice + Python read-only executor)
  -> Gate 2 (Python: Run/Case/version/Issue/Round/scope/evidence authorization)
  -> Batch Repair (LLM, max 5 Cases/request, dynamic grouping, sequential)
  -> Python pre-commit scope check (reject unauthorized fields/candidate)
  -> Python Validator + AI Reviewer on the real candidate version
  -> final per-Case PASS / FALSE / NEED HUMAN (+ legal-version rollback)
  -> Final Gate / Excel / History / API / React V2
```

There is **no fourth automatic Repair round**, no independent post-batch Extra
Repair, and no separate automatic Repair loop outside this agent.

## 1. Single round authority

| Item | Location | Value / behavior |
|---|---|---|
| Run-level business rounds | `src/graph/uat_workflow.py` `selective_repair_node` / `route_after_review`; `bank_uat/repair_loop.py` | `max_selective_repair_rounds=3`; `MAX_REPAIR_ROUNDS=3`; `authorize_run_round()` persists `rounds_authorized`. Batch splitting, regrouping, Issue changes and Resume never reset the business rounds. |
| Current round | `selective_retry_count + 1` in the graph | Round 1 is the real post-Generator review; Round 2 consumes Round 1 repair/checkpoint/review observation; Round 3 consumes Round 2. |
| `_initial_round` | `src/graph/uat_workflow.py` | `_initial_round = (next_retry == 1)`. Rounds 2/3 are **not** disguised as initial rounds. |
| Real history | `bank_uat/repair_history.build_case_repair_history` | Reads `repair_batches/*_success.json`, `repair_round_diffs.json` and `repair_review_observations.json` for the current Run. No `ORDINARY_REPAIR_EXHAUSTED` event is fabricated; a Case that was not authorized/repaired stays `NOT_RUN`. |
| Round checkpoint | `repair_loop/governed_rounds.json` | Planned Gate/authorization record is written **before** any Repair model call; execution outcome is written after the batches. A write failure raises `CHECKPOINT_WRITE_FAILED` and stops the round. |
| Batch execution | `selective_repair_node` | Default `selective_repair_batch_size=5` (hard max 5), dynamic grouping by Issue/prompt budget, sequential batches, existing network/timeout retry and recursive split. |

## 2. Reviewer structured contract

`src/review/ai_test_case_reviewer.py` keeps the original required fields and adds
optional, schema-validated fields used by the agent:

`case_version`, `target_fields`, `concrete_error`, `ac_refs`, `evidence_refs`,
`evidence_sources`, `missing_business_information`, `requires_investigation`,
`requires_human_confirmation`, `repair_basis`, `repair_direction`,
`uncertainty_kind`, `unresolved_constraint_hint`, `evidence_lookup_needed`.

- `case_version` is authoritative only after Python re-binds it to
  `case_fingerprint(case)`; a model-echoed version never grants permission.
- Old Reviewer results without the new fields remain valid; missing fields are
  **not** interpreted as sufficient evidence. Gate 1 falls back to the
  deterministic Requirement/Formal-AC basis or NEED HUMAN.
- Reviewer prose (`description` / `suggestion`) is issue identification, not
  authoritative banking evidence. It never alone authorizes a change.

## 3. Gate 1 (Python)

`bank_uat/governed_repair.gate1_decision` checks: current Case exists, current
version matches, round in 1..3, target fields valid, model budget, BANK formal AC
status, real previous-round history for rounds 2/3. It then returns:

- `SKIP_INVESTIGATION` — a determinstic, traceable basis exists (mapped Formal AC
  in BANK mode; uploaded Requirement description/AC/rule in non-BANK mode; or
  verified issue evidence refs), and the Reviewer did not request a source
  lookup.
- `INVESTIGATE` — structured uncertainty / `evidence_lookup_needed` requires the
  real read-only ReAct investigation.
- `NEED_HUMAN` — no authoritative basis, business confirmation required,
  missing business information, stale version, invalid AC identity, budget
  exhausted, missing previous-round history, or invalid scope.

The existing `evaluate_escalation_eligibility` is reused for its identity,
budget, duplicate-version and history checks as audit input; it is not trusted as
a business-evidence oracle.

## 4. ReAct and real tools

`bank_uat/react.py` `BoundedBankReAct` uses one provider client and the real
read-only Tool registry. Real tools:

| Tool | Data source | Authority | Write? |
|---|---|---|---|
| `read_requirement` | uploaded Requirement source text | `UPLOADED_REQUIREMENT` | no |
| `lookup_risk_questions` | synthetic risk knowledge | `SYNTHETIC_RISK_HINT_ONLY` | no |
| `check_explicit_amount_limits` | explicit limits in the upload | `UPLOADED_REQUIREMENT` | no |
| `read_formal_ac` | the upload's own Acceptance Criteria (optional 1-based index) | `UPLOADED_REQUIREMENT_FORMAL_AC` | no |

- Unknown tools, extra arguments (including path/shell/network attempts) and
  unknown Requirement IDs are rejected by `execute_tool`.
- Tool calls are model-chosen, not hard-coded; the graph passes the current Run,
  Case/version, Issue, Round, Reviewer/Validator feedback, repair history,
  investigation history and remaining budget into the investigation context.
- Tool output is returned to the model and the verified observations are written
  back to `governed_rounds.json`/`bank_v1/issue_controller.json`.
- `refs_from_tool_trace` + `verify_formal_evidence_refs` accept only exact
  Base/approved-Clarification references from the current Run.

## 5. FormalEvidenceRegistry

`bank_uat/formal_evidence.build_formal_evidence_registry(run_dir, run_id)` is
built from the current Run's `Requirements_Base.json`,
`Requirements_With_Clarifications.json` and approved clarifications. The graph
builds it per Round from the Run folder; it is read-only and never invented.

- BANK mode: a Case must have `ac_reference_status=MAPPED` and a resolvable AC
  index/text; missing/invalid Formal AC becomes NEED HUMAN.
- Non-BANK mode: the real applicable status is `NO_FORMAL_AC` when absent; this
  is derived for the Gate only and is **not** written onto the Case. BANK mode
  never receives this fallback.
- `bank_mode` is read from `experiment_config.json`; absence of a manifest does
  **not** infer BANK mode from the `bank_v1/` directory (the Issue Controller
  writes `bank_v1/issue_controller.json` in every mode).

## 6. Gate 2 and Batch Repair contract

`bank_uat/governed_repair.gate2_authorization` produces an authorization bound to
Run ID, Case ID, Case version, Issue IDs, Repair Round and a sorted
`allowed_fields` list. It requires a deterministic evidence basis or verified
ReAct refs, valid Case identity/version/AC, valid fields, remaining budget ≥ 2,
and a non-duplicate action fingerprint. It reuses
`evaluate_second_repair_eligibility` for deterministic identity/field/AC/budget
checks; current-round Reviewer/Validator feedback is explicit evidence in this
unified agent, so a new formal ref or different field scope is not mandatory
every Round.

Repair request (`_repair_test_case_batch`) now receives, per Case:

- current Case content and version;
- latest Reviewer issues and Validator feedback;
- verified evidence refs;
- Repair history;
- Gate 2 authorization (`authorization_id`, `allowed_fields`, `evidence_kind`,
  `evidence_refs`, `round`, `reason`).

After the model returns, Python compares before/after on the real Cases:

- Case ID and `requirement_id` must be unchanged;
- only `allowed_fields` may change;
- other Cases/PASS Cases are untouched;
- unchanged output is not a successful rewrite;
- unauthorized candidates are **not** committed. The real invalid candidate and
  rejection reason are stored as `repair_status="rejected"` in the Batch
  checkpoint and `SCOPE_REJECTED` in `governed_rounds.json`; other authorized
  Cases in the Batch continue.

## 7. Final per-Case classification and writeback

`bank_uat/governed_repair.record_review_attempt` records the real per-Case
Validator/Reviewer result and authoritative version snapshot for the initial
review and every Round. `classify_cases` applies:

- **PASS**: the same Case version passed the Python Validator and had no Reviewer
  Issue (initial review or any Repair Round). The version is locked and never
  repaired again.
- **FALSE**: exactly three real Repair Rounds were executed for that Case, all
  three Python Validator results are explicit FAIL, and no legal version exists.
  Only that Case is excluded from the legal set; Requirement and Formal AC
  records are retained and the Coverage denominator is unchanged.
- **NEED HUMAN**: every other unresolved Case (Reviewer keeps failing with a
  legal version, Gate refusal, missing evidence, business conflict, no
  authorization, NOT_RUN Round, etc.). If a legal version exists, the latest
  legal version is restored into the final Case set; if not, the Case is not
  exported as a legal Case and a NEED HUMAN record is kept.

`apply_case_classification` restores the real snapshot and the corresponding
Validator score/problems; later failing versions' Reviewer scores are never
attached to the restored version. The final rows are written to
`repair_loop/final_classification.json` (schema V2) and
`repair_loop/summary.json`, then consumed by Final Gate, Excel, coverage,
traceability, History/API and React V2 before Final Gate runs.

## 8. Engineering protection

- Critical write failure (`governed_rounds.json`, Repair Batch checkpoint,
  final classification) raises `CHECKPOINT_WRITE_FAILED`; the Run becomes
  `EXECUTION_FAILED`, never a business PASS/FALSE/NEED HUMAN.
- Stop is checked at the start of a Repair Round, before ReAct, before each
  Batch and between Batches. A Stop pauses after the current safe execution
  group; Resume reuses restored Generation/Reviewer/Repair checkpoints and the
  persisted Issue-Controller budget, and never starts a fourth Round.  A Stop
  raised during Gate/ReAct is re-raised through the Gate exception boundary
  (never converted to a fake NEED_HUMAN/classification); a ReAct-stage Stop
  before Repair writes no false repair history.
- BANK_V1 Formal AC identity is hydrated from the generator's AC claim only
  after deterministic resolution against the uploaded Requirement's formal AC;
  missing/invalid AC remains NEED_HUMAN and never receives the non-BANK
  `NO_FORMAL_AC` fallback.
- `UAT_ISSUE_REPAIR_EXECUTION_ENABLED=0/1` no longer starts any post-batch
  automatic Repair. The legacy `run_early_issue_escalation` production call is
  retired; the function remains only for explicitly marked legacy tests.
- `run_second_governed_round` was deleted (no second automatic Repair loop).

## 9. Skills actually loaded

| Skill | File | Stage | How it is loaded |
|---|---|---|---|
| `banking-requirement-guard` | `.codebuddy/skills/banking-requirement-guard/SKILL.md` | extraction / Guard / Generator / Reviewer / Repair | CodeBuddy `--setting-sources project`; Direct API system-prompt injection via `skill_loader.AGENT_SKILLS` (Generator/Repair client includes it). |
| `requirement-extraction` | `.codebuddy/skills/requirement-extraction/SKILL.md` | Requirement extraction | same loader; `requirement_extractor` agent. |
| `uat-quality-review` | `.codebuddy/skills/uat-quality-review/SKILL.md` | Reviewer | CodeBuddy project skills; Direct API Reviewer client injection. |
| `uat-test-generation` | `.codebuddy/skills/uat-test-generation/SKILL.md` | Generator / Batch Repair / Chat repair | CodeBuddy project skills; Direct API Generator/Repair client injection. A `Governed Repair` section was added to this Skill for repair failure analysis, latest-feedback use, allowed-field discipline and evidence handling. |

Repair uses the existing Generator model client (no extra gate LLM call). Direct
API logs therefore show `injected=['uat-test-generation','banking-requirement-guard']`
for Repair; CodeBuddy loads the four project Skills natively. No Skill is
claimed as loaded without a real client path.

## 10. Downstream artifacts

| Artifact | Producer | Consumer |
|---|---|---|
| `repair_loop/state.json` | `RepairLoopController` | Resume/audit (round authority, batch plans/executions) |
| `repair_loop/governed_rounds.json` | `selective_repair_node` | Quality API/UI, audit, real Gate/ReAct/authorization evidence |
| `repair_loop/final_classification.json` | `ai_main` finalizer (schema V2) | Cases API, Quality API/UI, History detail |
| `repair_loop/summary.json` | `ai_main` finalizer | Quality API/UI |
| `bank_v1/issue_controller.json` (or non-BANK `bank_v1/` audit) | `GlobalIssueController` | Gate/ReAct audit, budget persistence |
| `repair_batches/*_success.json` | Repair Batch checkpoint | `build_case_repair_history`, Resume |
| `repair_batches/repair_round_diffs.json` | `selective_repair_node` | Repair history / audit |
| `repair_batches/repair_review_observations.json` | `semantic_review_node` | Repair history (reviewer recheck) |
| `bank_v1/repair_history.json` or `enhancement_integrity/repair_history.json` | `ai_main` | Quality API `repair.events` + `governed_repair` summary |
| `UAT_Final.xlsx` | `ExcelExporter` after classification | Final legal Case set; FALSE/no-legal NEED HUMAN excluded, legal rollback applied |

## 11. Tests / evidence

| Test | Result | Evidence |
|---|---|---|
| `tests/test_governed_repair_core.py` (11) | PASS 11/11 | `test_artifacts/offline/governed_core_final.log` |
| `tests/test_governed_repair_real_worker.py` (12, Direct + CodeBuddy) | PASS 12/12 | `test_artifacts/offline/final_test_governed_repair_real_worker.log` |
| `tests/test_governed_repair_bank_worker.py` (1, BANK_V1 + Formal AC + 3 rounds) | PASS 1/1 | `test_artifacts/offline/bank_governed_worker.log` |
| `tests/test_governed_repair_api.py` (4 read model) | PASS 4/4 | `test_artifacts/offline/governed_api_runner2.log` |
| `tests/test_governed_repair_api_http.py` (2 FastAPI/TestClient) | PASS 2/2 | `test_artifacts/offline/governed_http_api.log` |
| `tests/test_scheme_c_batch_rounds_real_worker.py` | PASS 1/1 | `test_artifacts/offline/reg_scheme_c.log` |
| `tests/test_repair_loop_controller.py` | PASS 8/8 | `test_artifacts/offline/reg_controller.log` |
| `tests/test_repair_review_audit.py` | PASS 2/2 | `test_artifacts/offline/reg_review_audit.log` |
| `tests/test_final_gate.py` | PASS 23/23 | `test_artifacts/offline/reg_final_gate.log` |
| `tests/test_reviewer_issue_schema.py` (reviewer schema) | PASS 4/4 | `test_artifacts/offline/reviewer_schema_runner.log` |
| `tests/test_issue_controller_full_integration.py` | PASS 1/1 | `test_artifacts/offline/reg_test_issue_controller_full_integration.log` |
| `tests/test_early_issue_escalation.py` | PASS 8/8 (legacy function; production call retired) | `test_artifacts/offline/reg_early_final.log` |

Consolidated evidence artifacts from three real Worker scenarios (Round 3 PASS,
FALSE isolation, legal rollback) are stored under
`test_artifacts/offline/governed_acceptance_evidence/` (`summary.json`,
`final_classification.json`, `governed_rounds.json`, `state.json`,
`repair_history.json`, `UAT_Final.xlsx` per scenario).

Real-Worker coverage: three real rounds, Round 3 PASS, no Round 4, default Batch
Size 5 and 3 batches for 12 Cases, Gate1 SKIP and INVESTIGATE, **every
INVESTIGATE branch executed a real `read_requirement` tool** with a successful
observation, Gate refusal, real three-round FALSE, isolated FALSE with 11 PASS,
legal-version rollback in Excel, Python over-scope rejection, Batch-Repair
Stop/Resume and ReAct-Stage Stop/Resume (round/budget retained), injected Round
checkpoint failure → `EXECUTION_FAILED`, `UAT_ISSUE_REPAIR_EXECUTION_ENABLED=1`
producing no extra automatic Repair, and the same three-round contract through
the CodeBuddy CLI Fake + ReAct Fake transport.

BANK_V1 minimal real-Worker scenario: real
`BANK_V1 → Formal AC identity → FormalEvidenceRegistry → Gate1 → ReAct →
Gate2 → 3 × Batch Repair → classification → Final Gate → Excel`.  Gate1
hydrates a generator AC claim only after deterministic resolution against the
uploaded Requirement's formal AC; invalid/missing AC stays NEED_HUMAN.  The
authorization carries real `BASE|REQ-...|AC|...` refs with `approved=true` and
`content_sha256`, never `NO_FORMAL_AC`.  Three rounds executed, no Round 4,
Requirement IDs and AC lists unchanged, Excel generated.  The existing BANK_V1
validator layer reports `COMPLETED_WITH_REVIEW`/`official_pass=false` because the
candidate case-evidence V2 is NEEDS_EVIDENCE; this is the existing candidate
delivery standard, not a repair regression.  A full BANK_V1 three-round
*Formal-Gate-PASS* scenario was not claimed; the repair chain itself is verified.

## 12. Known limits

- Browser E2E is `BROWSER_NOT_TESTED`; TypeScript + Vite build + API read-model
  tests are PASS.
- Real model tool-choice quality and real banking semantics remain
  `ONLINE_ACCEPTANCE_REQUIRED`.
- A full BANK_V1 three-round Worker that reaches `official_pass=true` was not
  produced because the existing BANK_V1 V2 evidence layer remains
  NEEDS_EVIDENCE for the Fake candidate; the BANK repair chain, Formal AC
  refs, 3 rounds, no-Round-4 and Excel delivery are covered by
  `test_governed_repair_bank_worker.py`.
- Legacy Extra Repair tests are skipped with `LEGACY_EXTRA_REPAIR_RETIRED`; the
  unified agent worker tests replace their coverage.
- Historical low-priority PARTIAL items listed in the Master Ledger are not
  re-opened by this change.
