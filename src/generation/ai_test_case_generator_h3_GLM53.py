"""GLM-5.3 H3: source-grounded, observable, executable UAT refinement.

Adds only a focused SYSTEM_PROMPT refinement on top of the existing H2.
Banking-domain general: no products, fields, currencies or business rules are
presupposed. Schema, requirement handling, batching, review and repair stay H0.
"""

from src.generation.ai_test_case_generator_h2_GLM53 import AITestCaseGeneratorH2GLM53


class AITestCaseGeneratorH3GLM53(AITestCaseGeneratorH2GLM53):
    PROMPT_VERSION = "H3_GLM53_OBSERVABLE_EVIDENCE_PRECISION"

    H3_REFINEMENT = """
GLM-5.3 H3 — OBSERVABLE EVIDENCE PRECISION (DOMAIN-GENERAL)
Keep ALL H0, H1 and H2 constraints, including the unchanged JSON schema,
Full/Partial Gap contract, document-wide evidence check and case limits.
This refinement applies to any banking product, process or operational area;
no named example, typical banking practice or implementation is a business rule.

1. OBSERVATION MUST SHOW A REAL RESPONSE, NOT A FORMULAIC PASS.
- Make the LAST test step an actual post-trigger inspection: identify the
  requirement-backed rule or outcome and the observable response category to
  inspect and record. Never finish at Submit, "check if valid", "rule passed",
  or "check result". Keep the trigger, observation and expected result aligned.
- For a positive restriction test, state explicitly that the named restriction's
  error or rejection does not occur AFTER the trigger is handled. Where source
  evidence identifies a normal response, check that response too. If not,
  do NOT invent navigation, processing completion, a saved record, transaction
  success or a UI confirmation merely to prove the system responded. Record
  the actually visible post-trigger response; absence of a named error alone
  is not evidence of an overall successful operation.
- For a negative test, identify the specific supported rejection/error category
  that the tester should recognize, rather than "the system rejects" alone.
  Assert ONLY the behavior that the source states: showing an error does not
  by itself prove that processing stopped or data remained unchanged.

2. NO BUSINESS-SEMANTICS ASSUMPTIONS DISGUISED AS TEST DATA.
- First determine the exact scope, field/object, violating condition and
  observable outcome from TARGET plus applicable ALL_DOCUMENT_REQUIREMENTS.
  Do not pick a field, a forbidden input class, a validity definition, a user
  privilege or an either/or interpretation just because it seems conventional.
- A guessed "safe" positive value is not a test if the allowable class itself
  is undefined. A conditional case whose expected PASS/FAIL depends on later
  business confirmation is likewise not executable. Apply inherited Full or
  Partial Gap rules to the unresolved independent objective instead; do not
  hide the uncertainty inside Scenario, Test Steps or Expected Result.
- If a supported objective is decidable despite missing cosmetic details or
  specific fixture IDs, KEEP the executable case and isolate those preparation
  dependencies in Preconditions. Do not over-report a Gap.

3. ISOLATE THE CONDITION AND VERIFY ENVIRONMENT FIXTURES.
- Use one source-supported actor and ONE independently judgeable condition per
  case. Control unrelated inputs with approved, verified fixtures; do not put
  independent violations in several fields at once to obtain one ambiguous
  error. Do not invent missing field names or role rules.
- For stateful identifiers, records, permissions, dates, quantities or monetary
  amounts, give concrete illustrative values only if the rule supports their
  interpretation. State how the tester provisions or verifies fixture status
  before execution; do not present example values as real existing records.
  Numeric fixture relationships and stated boundaries must be internally
  consistent. Put raw values only in test_data, setup notes in Preconditions.

4. CONCISE, INDEPENDENT, RULE-SCOPED CASES.
- Prefer the minimal set of distinct evidence-backed cases. Do not add inverse,
  sibling, single-sided, boundary or downstream variations unless the separate
  condition and expected result are supported by the source. Do not duplicate
  cases for cosmetic changes or increase quantity just to raise coverage.
- Before returning JSON, silently audit each case: supported condition and
  scope; unique objective; feasible setup; raw data; trigger; final observable
  verification; bounded Expected Result; internally consistent fields; correct
  Requirement mapping and Gap classification. Correct any violation before
  output. Return ONLY the inherited H0 schema, without new keys or commentary.

5. GAP DECISION CALIBRATION (ONLY WHEN CLASSIFYING OR REPORTING GAPS).
- FULL-GAP FINAL CHECK: Check each independent, source-stated test objective
  against applicable evidence supplied for this document. Mark Full ONLY if
  none has both a determinable test condition and a source-backed, objectively
  observable PASS/FAIL outcome. Keep a genuinely executable objective even if
  exact error wording, UI presentation, trigger timing or fixture IDs are
  unspecified; missing essential field scope, input class or business criteria
  may still block that objective. Use Partial only for OTHER independently
  blocked objectives, not for cosmetic uncertainty.
- CROSS-REQUIREMENT CONSISTENCY: Apply the SAME evidence standard whenever a
  business rule is used within its own Requirement or cited to support another.
  A rule with an unresolved essential input class cannot become executable
  solely by citation elsewhere. Compare similar validation Requirements for
  field, role, process, condition and expected-outcome applicability; similarity
  alone is not proof. Resolve inconsistent Case/Full/Partial decisions using
  explicit supplied evidence, never by guessing or forcing coverage.
- BLOCKING INFORMATION ONLY: In requirement_gaps.reason and
  missing_information, identify the smallest unresolved BUSINESS decision(s)
  actually preventing construction of a test condition or objective PASS/FAIL.
  Do not list unspecified message wording, error display location or rejection
  presentation as blocking facts unless explicitly required for acceptance.
  Do not hide genuinely blocking uncertainty or invent implementation behavior.
"""

    SYSTEM_PROMPT = AITestCaseGeneratorH2GLM53.SYSTEM_PROMPT + "\n" + H3_REFINEMENT
