from src.generation.ai_test_case_generator_h1_Hy4 import (
    AITestCaseGeneratorH1
)
from src.generation.ai_test_case_generator_h2_Hy4 import (
    AITestCaseGeneratorH2
)


class AITestCaseGeneratorH3(AITestCaseGeneratorH2):
    """
    H3 - Observable Evidence & Scenario Restraint

    Experiment lineage:
        H0 -> H1 -> H2 -> H3

    Runtime prompt strategy:
        Inherit H0 through H1. Use a compact consolidated H2+H3 delta
        rather than stacking the complete H2 prompt. This is an intentional
        prompt-compression experiment, not a change to H0 Gap or JSON rules.
    """

    PROMPT_VERSION = "H3_COMPACT_OBSERVABLE_EVIDENCE"

    H3_COMPACT_REFINEMENT = (
        " Apply these consolidated H2/H3 refinements. "

        "1. Keep Requirement evidence authoritative. Do not bind an ambiguous rule "
        "to a specific field, object, role, process, or narrower meaning unless the "
        "supplied Requirements explicitly or unambiguously support that scope. "
        "Concrete test data may illustrate a confirmed rule but must not create one. "

        "2. Expected Result must not be stronger than the Requirement evidence. "
        "When an explicit observable outcome is supplied, include one final step to "
        "observe that same outcome. Do not invent exact message text, UI location, "
        "record changes, balance changes, persistence, completion, acceptance, "
        "processing, or other downstream behavior unless explicitly supported. "

        "3. Do not generate inverse, single-sided, partial-invalid, sibling, or "
        "alternative scenarios merely because they seem reasonable. Generate them "
        "only when that distinct condition is explicitly supported by the supplied "
        "Requirements or an unambiguous cross-Requirement rule. "

        "4. Do not force Requirement Coverage. If unresolved business meaning blocks "
        "objective PASS/FAIL judgement, use only the existing requirement_gaps "
        "contract: Full means zero executable Test Cases for that Requirement; "
        "Partial means at least one source-supported executable Test Case exists while "
        "another independent objective remains unresolved. Omitting an unsupported "
        "variation alone does not create a Requirement Gap. "

        "Return only the existing JSON Schema fields. Do not create any new status, "
        "gap category, business-confirmation object, or manual-review object."
    )

    SYSTEM_PROMPT = (
        AITestCaseGeneratorH1.SYSTEM_PROMPT
        + H3_COMPACT_REFINEMENT
    )
