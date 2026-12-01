from src.generation.ai_test_case_generator import AITestCaseGenerator


class AITestCaseGeneratorH1(AITestCaseGenerator):
    """H1 - Execution Quality Optimization.

    Inherits H0's business-truth boundary, cross-Requirement support checks,
    Gap criteria and JSON contract. H1 adds only execution-quality guidance.
    """

    PROMPT_VERSION = "H1_EXECUTION_QUALITY"

    H1_REFINEMENT = (
        " Apply these H1 execution-quality refinements without altering any "
        "H0 Requirement Gap criterion, case limit, or output field. "

        "1. Each Test Case must verify one clear, distinguishable and "
        "source-supported objective. Keep scenario, preconditions, data, "
        "steps and expected result consistent. Avoid redundant wording. "

        "2. Preconditions contain only necessary execution setup. Identify "
        "a role, object state, ownership or existing record only when "
        "supported by the Requirements. Distinguish an independently "
        "verified environment fixture from a new business restriction. "
        "Do not repeat the test action as a precondition. "

        "3. Use concrete and scenario-relevant test data wherever source "
        "evidence permits. For explicitly stated comparisons or boundaries, "
        "make the tested relationship unambiguous. Illustrative values "
        "must not become business rules or claims that records exist. "
        "Use an approved, verifiable fixture where validity depends on "
        "the test environment; do not guess missing validation criteria. "

        "4. Write ordered, actionable and concise Test Steps that establish "
        "the supported condition, perform the relevant action and observe "
        "the documented response. Avoid vague actions or invented UI/API "
        "navigation and implementation details. "

        "5. Expected Result must express a source-supported, observable "
        "outcome allowing a rule-specific PASS/FAIL judgement. State an "
        "explicit error, rejection, success or validation outcome only if "
        "supported by the Requirements; do not invent message wording or "
        "stronger downstream effects. Never use 'works correctly' or an "
        "equally uncheckable claim. "

        "6. Prefer the minimum sufficient set of distinct, supported "
        "Positive, Negative and Boundary scenarios under the H0 case rules. "
        "Do not add variants merely by changing superficial wording or values. "

        "7. Before JSON output, silently check source support, necessary "
        "setup, test-data validity, step order, observable expected result, "
        "internal consistency and absence of semantic duplication. "
        "Apply H0's document-level cross-Requirement support check and "
        "Full/Partial Gap policy unchanged. "
    )

    SYSTEM_PROMPT = AITestCaseGenerator.SYSTEM_PROMPT + H1_REFINEMENT
