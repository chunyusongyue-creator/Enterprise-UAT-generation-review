from src.generation.ai_test_case_generator_h3_Hy4 import (
    AITestCaseGeneratorH3,
)


class AITestCaseGeneratorH4(AITestCaseGeneratorH3):
    """
    H4 - Evidence-First Executable Core

    Experiment lineage: H0 -> H1 -> H2 -> H3 -> H4

    This variant changes only the generator system prompt. It preserves
    H3's JSON schema, Gap contract, batch logic, case ordering, and review
    interfaces. Use the same enhanced Requirements to test whether H4
    improves cross-document stability without inventing business rules.
    """

    PROMPT_VERSION = "H4_EVIDENCE_FIRST_EXECUTABLE_CORE"

    H4_REFINEMENT = (
        " Apply the following H4 priorities in addition to all earlier "
        "evidence and anti-hallucination safeguards. "

        "1. FIRST identify the directly stated, independently testable "
        "business condition and its explicitly stated system outcome for "
        "each target Requirement. Prefer at least one test that directly "
        "exercises that condition before considering an inverse, benign "
        "control, boundary, or related scenario. Do not replace an explicit "
        "error-triggering condition with an inferred no-error scenario. "

        "2. When the source explicitly pairs an independently establishable "
        "test condition with an observable system response, that response "
        "provides a rule-scoped PASS/FAIL oracle. Do not demand unstated "
        "wording, location, timing or downstream effects. In the final "
        "verification step, instruct the tester to observe and record the "
        "actual response against the source-supported outcome. Never "
        "invent a response code, message or interface detail. "

        "3. Keep auxiliary implementation details out of Expected Result. "
        "Expected Result must state an objectively checkable, source-backed "
        "system behavior, not merely restate the input or say 'observe the "
        "system response'. Neutral observation wording belongs in Test Steps "
        "when the interface location is unspecified. Do not promise "
        "acceptance, processing, state change or persistence unless "
        "explicitly supported. If no rule-scoped expected outcome can be "
        "established, apply the inherited Full/Partial Gap policy; do not "
        "invent an oracle or make an untestable placeholder case. "

        "4. Distinguish test setup from business-rule invention. If a "
        "source-backed condition depends on environment data or state, "
        "the Preconditions may require an independently verified fixture "
        "satisfying that condition. This does not establish any unstated "
        "definition, threshold or formula. Do not present an unverified "
        "illustrative value as valid or a preparation-dependent test as "
        "already ready to run. Missing fixture availability alone is "
        "not an H0 Requirement Gap. "

        "5. Missing error text, display location, browser specifics, or "
        "other auxiliary implementation detail is not on its own a "
        "Full/Partial Requirement Gap when the core rule and observable "
        "outcome are already defined. Do not insert 'temporarily suspend "
        "execution', 'cannot determine PASS/FAIL', or business-confirmation "
        "language into otherwise testable cases solely because of such "
        "auxiliary details. "

        "6. If an essential business scope, condition definition or "
        "expected outcome remains ambiguous after checking the complete "
        "supplied Requirements, do NOT guess. Use the inherited Full/Partial "
        "Gap contract as applicable. Do not manufacture coverage through "
        "conditional placeholder cases or invented business decisions. "

        "7. Preserve the case-level consistency chain: scenario, "
        "preconditions, concrete or verifiably prepared test data, steps "
        "and expected result must all address ONE supported objective. "
        "For an explicit error rule, label a test invoking its trigger "
        "as Negative; do not label it Positive just because the software "
        "is expected to correctly report an error. Prefer concise steps "
        "with a specific response-observation action. "

        "8. For every target, prioritize strongest explicit evidence "
        "rather than maximizing case count or raw coverage. Continue "
        "to check valid cross-Requirement support, but never infer "
        "field applicability from vocabulary similarity alone. "

        "Return only the inherited JSON Schema, without new fields, "
        "new statuses, or changed Gap semantics."
    )

    SYSTEM_PROMPT = (
        AITestCaseGeneratorH3.SYSTEM_PROMPT
        + H4_REFINEMENT
    )
