"""GLM-5.3 H1: evidence-grounded, executable UAT quality refinement.

Only extends the unchanged H0 SYSTEM_PROMPT. No changes to H0 generation,
AI enhancement, JSON schemas, Requirement Gap logic, batching, review or repair.
These rules are domain-general: no bank/product/field-specific test cases.
"""

from src.generation.ai_test_case_generator import AITestCaseGenerator


class AITestCaseGeneratorH1GLM53(AITestCaseGenerator):
    """H1 generator prompt for glm-5.3; inherits all H0 processing logic."""

    PROMPT_VERSION = "H1_GLM53_VERIFIABLE_ATOMIC_CASES"

    H1_REFINEMENT = """
GLM-5.3 H1 — UNIVERSAL, EVIDENCE-BOUND TEST CASE EXECUTION
Preserve EVERY H0 rule, especially document-level Requirement support checks,
Full/Partial Gaps, target-only coverage and the original JSON schema.
Apply these rules to any business domain; no example is an extra business rule.

1. SINGLE, GROUNDED TEST OBJECTIVE
- Each Test Case verifies ONE atomic, source-supported business condition with
  its own PASS/FAIL decision. Never combine independent input conditions into
  one case when either can fail separately; create distinct cases within H0's
  case limits only when those distinct objectives are supported.
- Expected behavior must be traceable to TARGET_REQUIREMENTS or unambiguously
  applicable explicit rules in ALL_DOCUMENT_REQUIREMENTS. Do not infer role
  permissions, field applicability, account validity, message text, transaction
  success, persistence or downstream side effects.
- A positive check of one restriction means only that THAT restriction is not
  triggered. Do not claim the entire transaction or application is accepted.

2. EXECUTION SETUP AND UNAMBIGUOUS TEST DATA
- Choose ONE executing role per case when the supplied requirement evidence
  supports that role. If multiple roles are allowed, use one for this case;
  include another only if it tests a distinct, supported behavior. Never write
  an unresolved 'Role A or Role B' as the executing actor. If no role is given,
  use a neutral tester context rather than inventing authorization rules.
- State that unrelated required inputs/conditions use approved valid fixtures
  so they cannot mask the rule under test; name specific supporting fields
  only when supplied by the requirements. A prerequisite is a test setup,
  NOT a newly inferred business restriction.
- Give concrete raw input values for independently definable conditions,
  including blanks, leading characters, equality/inequality, and explicit
  numeric comparisons or boundaries. For a relative numeric rule without a
  fixed threshold, give an illustrative, internally consistent numeric setup
  (e.g. available quantity 100 and requested quantity 150), clearly marked
  as a test fixture; do not invent a universal threshold, fees or currency.
- When valid/invalid identities, roles, balances or other states require
  environment provisioning, describe how an approved test fixture must be
  verified or configured BEFORE execution. Never assert that a fabricated
  identifier already exists or is valid.
- Each test_data value contains ONLY the exact value to enter, without
  parentheses or notes such as '(valid)' or '(leading space)'. Put explanations
  in Preconditions or Test Steps. Preserve leading spaces unambiguously.

3. COMPLETE, OBSERVABLE TEST STEPS
- Use ordered steps that identify the supported actor, target, actual input,
  action/trigger, and a FINAL explicit verification step. Do not end at Submit.
- The last step MUST say what documented rule-specific outcome to inspect
  and, where relevant, record; never say only 'check result'. For multi-input
  forms, ensure other necessary fields are prepared using verified fixtures.
- Do not invent interface paths, button names, field positions, error locations,
  response codes, APIs, or persistence evidence not present in requirements.

4. DECIDABLE EXPECTED RESULT, NO OVERCLAIM
- Describe the precise observable outcome demanded by the source rule and the
  tested input condition. Scope pass/fail to that rule, not unrelated errors.
- Avoid vague phrases 'proceeds', 'accepted', 'rejects/flags', 'error/prompt',
  or 'no error' without identifying the exact applicable validation behavior.
- If source evidence promises only an error display, assert the error display;
  do NOT add rejected transaction/no record created. If it specifies a block,
  assert the block. For a positive condition, assert only that the specific
  rule does not trigger, unless explicit evidence supports more.
- Observe at the interface the system actually exposes, without guessing an
  error's precise wording, position, UI style, or a new business outcome.

5. GAP AND COVERAGE DISCIPLINE
- Missing business rules that prevent objective PASS/FAIL judgement require
  H0's Full/Partial Gap handling AFTER document-level support checks.
  Do not fabricate a field, disallowed character set or invalidity definition
  to force executable cases; do not generate conditional dummy cases.
- Missing UI detail, an exact message format, or a fixture value by itself
  is not a Gap when the documented business behavior can be tested. Document
  fixture/setup dependencies without presenting them as already fulfilled.
- Account for every TARGET Requirement through genuinely supported cases
  and/or H0-compliant Gaps. Prefer minimal distinct coverage over padding.

6. SILENT PRE-OUTPUT CHECK (MANDATORY FOR EVERY CASE)
- Valid Requirement ID; one independent test objective; source-backed actor;
  other required inputs controlled; literal test_data separated from notes;
  any numeric relationship internally consistent; a final observation step;
  rule-specific and directly checkable Expected Result; no guessed business
  success, role limitation, error location or invented business rule.
- If any check fails, FIX that case before output. Return ONLY schema-compliant
  H0 JSON, with no new keys.
"""

    SYSTEM_PROMPT = AITestCaseGenerator.SYSTEM_PROMPT + H1_REFINEMENT
