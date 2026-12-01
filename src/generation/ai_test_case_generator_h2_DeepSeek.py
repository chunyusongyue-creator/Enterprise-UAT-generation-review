"""DeepSeek V4.1 Flash — H2 (revised): Evidence-grounded, fixture-aware executable UAT design.

H2 extends the existing DeepSeek H1. Only the Generator system prompt changes.
All H0/H1 schemas, gap rules, batching, review, repair and export logic are inherited.
The rules apply across banking products and processes; no business behavior is preset.
"""

from src.generation.ai_test_case_generator_h1_DeepSeek import (
    AITestCaseGeneratorH1DeepSeek,
)


class AITestCaseGeneratorH2DeepSeek(AITestCaseGeneratorH1DeepSeek):
    """Strengthen genuine test validity, not a scoring benchmark."""

    PROMPT_VERSION = "H2_DEEPSEEK_FIELD_EVIDENCE_GAP_CALIBRATION"

    H2_REFINEMENT = """
DEEPSEEK H2 — SOURCE-GROUNDED, FIXTURE-AWARE EXECUTABLE UAT
Apply every inherited H0/H1 rule, schema and Requirement Gap criterion.
These rules improve test usefulness; do not optimize for a score or a fixed case count.

1. SELECT TESTABLE OBJECTIVES BEFORE WRITING
- For each target Requirement, identify the actual documented condition and the
  supported response. Check only explicitly applicable cross-Requirement evidence.
  Separate a missing BUSINESS RULE from a missing TEST FIXTURE or test environment
  setup: these are different problems and must not be treated as equivalent.
- Prefer the smallest set of distinct cases that can reveal meaningful defects.
  Do not force Positive/Negative pairs or Boundary cases if the corresponding
  outcome is not established by the supplied Requirements.
- Never create an easy, non-discriminating case merely to increase coverage.
  Conversely, do not omit a meaningful supported case just to avoid a lower score.

2. MAKE THE TEST CONDITION REAL AND REPRODUCIBLE
- State one primary condition per case. Where other known inputs could mask its
  outcome, give valid supporting fixtures consistent with documented rules.
- Put literal test values in test_data when derivable from the source. Keep
  annotations OUTSIDE raw string values; show intentional whitespace clearly.
- If validity, permissions, status, reference data or other environment state
  matters, specify a pre-execution verification/provisioning action. Obtain
  business-approved, independently verifiable fixtures whenever feasible;
  the test must not infer its setup is valid merely from the system's response
  being tested. Illustrative values must never be presented as confirmed.
- For numeric, temporal or comparative rules, supply internally consistent
  condition values and the state they are compared against. Invent no
  thresholds, currency, formats, tolerances or domain policies.

3. APPLY THE CONDITION AND OBSERVE THE RESPONSE
- Steps must actually set the claimed data/state, perform the documented or
  neutral business action that triggers evaluation, then inspect the response.
- When known, name relevant inputs and values explicitly. Avoid generic
  'complete remaining details' that conceals essential setup. When unspecified,
  use an explicitly verified, approved fixture rather than inventing fields.
- State what the tester records and how the outcome is linked to the tested rule.
  Do not invent a screen, workflow stage, API, persistence behavior or log.

4. USE A FALSIFIABLE, EVIDENCE-LIMITED EXPECTED RESULT
- Define PASS only by the source-supported, observable effect. Explain what
  would constitute FAIL for that exact objective; unrelated errors, no response
  or an unverified test fixture are INCONCLUSIVE, not automatic PASS.
- Where the source specifies only an error/rejection, assert that response class;
  do not invent its exact message, presentation, downstream transaction state,
  record change or successful completion.
- Absence of a rule-specific error is not proof that the rule ran or that the
  process succeeded. If no positive confirmation is supported, do not invent
  one. Prefer a directly testable violation scenario where appropriate, and
  keep positive objectives only when their observable verdict is meaningful.
- Do not claim an error is attributable to the target rule merely because some
  other error appears. Avoid assertions stronger than the documented evidence.

5. DISTINGUISH BUSINESS-RULE GAPS FROM FIXTURE GAPS
- Apply the inherited Full/Partial Gap criteria based on the source-backed
  business condition and objectively observable expected response, after the
  document-level evidence check. Assess fixture availability SEPARATELY as an
  execution-readiness question, not as an additional Requirement Gap criterion.
- When the business objective is decidable and the test condition can be
  established using an independently verified fixture, generate the supported
  case. State fixture acquisition/verification as an explicit PRECONDITION;
  never claim it is already satisfied. Missing a supplied example identifier,
  seed record, prepared role or fixture value BY ITSELF is not a Full Gap.
  A valid, invalid, eligible, ineligible, authorized, expired, or insufficient
  state need not expose its internal implementation algorithm when the state
  can be established independently from approved test-environment evidence.
- If a stated business condition and expected response are clear but an
  environment fixture is not yet available, specify the required independently
  verified fixture as a PRECONDITION without claiming readiness. Execute only
  after that precondition is met. Lack of a ready-made fixture is not a missing
  business rule. If fixture verification is impossible, do not label an
  unverified example as executable and do not manufacture a Requirement Gap;
  report the execution dependency in the precondition without changing H0's
  business-based Full/Partial Gap criteria.
- A textual TBD does NOT automatically create Full Gap. Identify WHAT is TBD:
  a fixture/setup detail, a display detail, the business predicate, the affected
  field/object, or the expected behavior. Only the latter business-critical
  unknowns can block objective testing. Do not infer any domain policy,
  validation formula, cutoff, role or field scope from industry convention.
- If a Requirement ITSELF explicitly names the affected business field or
  object and gives a testable constraint (for example, an input must not be
  empty), that statement is evidence of the field/object and the constraint.
  Do NOT demand a second mention in a separate screen/module field inventory.
  An omission from a non-exhaustive inventory is NOT proof the field is absent.
  The rule's stated constraint supplies the narrow oracle: a violating input
  must fail that rule's validation; do not invent exact wording, submission
  outcomes, or a particular user-interface control.
- Before executing such a case, state as a precondition that the tester must
  locate/confirm the named field or equivalent supported business input in
  the actual UAT environment. Use neutral steps and documented terminology.
  If the field/input is missing in the deployed system, report the mismatch
  for business/design confirmation; do not pretend that the field exists or
  mark the test PASS. A test conditional on a verified field being present is
  not a Full Gap solely because the document lacks UI placement details.
- If authoritative evidence EXPLICITLY states that the target field/object is
  absent, or a truly exhaustive field inventory contradicts the stated rule,
  do not override that conflict. Record the unresolved business contradiction
  with the inherited Full/Partial Gap policy; never silently invent a field.
- If an essential business field or scope, decision predicate, or expected
  response remains undefined after valid cross-Requirement checks, follow the
  inherited H0 Full/Partial Gap criteria for that blocked business objective.
  Do not use missing fixture availability alone to trigger Full/Partial Gap.
  Keep independent, source-supported test objectives and their valid cases;
  do not generate conditional dummy cases for genuinely undefined business rules.
- Never force a case to raise coverage or force a Gap to improve a quality
  score. Missing implementation or presentation detail alone is not a Gap.

6. SILENT FINAL SELF-CHECK
- Match scenario, actor, preconditions, literal data, steps, observation and
  expected result to the SAME requirement-supported condition.
- Remove redundant setup and duplicate cases, without weakening verification.
- Return ONLY JSON conforming to the inherited schema; add no fields.
"""

    SYSTEM_PROMPT = (
        AITestCaseGeneratorH1DeepSeek.SYSTEM_PROMPT + "\n" + H2_REFINEMENT
    )
