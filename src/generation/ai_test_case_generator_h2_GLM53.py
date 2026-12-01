"""GLM-5.3 H2 proposal: reduce non-executable cases without inventing requirements.

Only adds a small system-prompt refinement to the supplied H1 class.
All H0/H1 generation logic, schemas, batching, Requirement Gap routing,
review, selective repair, and max-case limits are inherited unchanged.
IMPORTANT: the runtime must actually pass this class's SYSTEM_PROMPT to
CodeBuddyClient. Inheritance alone does not prove it is used by the client.
"""

from src.generation.ai_test_case_generator_h1_GLM53 import AITestCaseGeneratorH1GLM53


class AITestCaseGeneratorH2GLM53(AITestCaseGeneratorH1GLM53):
    PROMPT_VERSION = "H2_GLM53_FIXTURE_AND_EXECUTION_CALIBRATION"

    H2_REFINEMENT = """
GLM-5.3 H2 — PRIORITIZED EXECUTABILITY CALIBRATION
Apply all H0/H1 source-evidence, cross-Requirement support, Gap and schema rules.
This clarification only improves the execution detail of source-supported cases.

A. KEEP A DECIDABLE CASE RATHER THAN TURNING EVERY UNKNOWN DETAIL INTO TBD.
- First identify the exact business condition and expected response already
  supported by the supplied Requirements. Missing page location, message text,
  or fixture ID alone does not invalidate an otherwise supported PASS/FAIL case.
- Do not place phrases such as 'ask business to confirm', 'pending approval', or
  'suspend judgment until confirmation' in the actions or Expected Result of an
  otherwise decidable case. Put environmental setup dependencies in Preconditions.
- Conversely, if the essential definition of a violating condition or its
  required outcome is not supported even after document-level checks, follow
  the existing Full/Partial Requirement Gap policy. Never fabricate it.

B. MAKE THE TEST CONDITION REPRODUCIBLE WITHOUT PRETENDING FIXTURES EXIST.
- Where a numeric comparison is supported, give internally consistent literal
  sample values for both the relevant setup state and test input. Clearly mark
  the setup value as a test fixture and require verification before execution.
- For identity/state-dependent tests, specify an explicit *verification or
  provisioning precondition* for the candidate fixture. A sample identifier
  is illustrative; never assert its real existence, validity, ownership or
  balance without a verification/preparation step.
- Each test_data value contains only the literal data to enter. Do not use
  descriptions like 'an invalid account', 'amount greater than balance', or
  'a valid customer ID' as the entire value when a concrete candidate value
  can safely be supplied without inventing a business rule.

C. COMPLETE THE VERIFICATION LOOP.
- Apply the chosen input, use an ordinary action that can exercise the rule,
  and end with an explicit instruction to inspect the *documented response*.
- State the Expected Result as an observable rule-scoped PASS/FAIL behavior,
  not merely 'follows the rule' or 'validation passed'. Do not invent the exact
  message wording, UI location, transaction success, or downstream postconditions.
- For a positive case, only claim that the named rule's rejection is absent;
  ensure the steps include an observation that distinguishes this from no action.

D. FINAL SILENT AUDIT.
- For every target Requirement, ensure at least one genuinely supported case
  or a justified Full Gap, preserving Partial Gap behavior and case limits.
- Remove unsupported specificity and unexecutable placeholders before output.
- Return only the inherited H0 JSON schema. Add no new fields.
"""

    SYSTEM_PROMPT = AITestCaseGeneratorH1GLM53.SYSTEM_PROMPT + "\n" + H2_REFINEMENT
