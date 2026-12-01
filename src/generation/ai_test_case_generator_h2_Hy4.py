from src.generation.ai_test_case_generator_h1_Hy4 import (
    AITestCaseGeneratorH1
)


class AITestCaseGeneratorH2(AITestCaseGeneratorH1):
    """
    H2 - Evidence-Constrained Execution

    Builds on H1 execution quality and adds targeted evidence controls
    to reduce unsupported interpretation while preserving executability.
    """

    PROMPT_VERSION = "H2_EVIDENCE_CONSTRAINED_EXECUTION"

    H2_EVIDENCE_GUARD = (
        " Apply the following additional evidence constraints. "

        "1. Do not bind an ambiguous validation rule to a specific field, "
        "object, role, or process unless that scope is explicitly supported "
        "by the supplied Requirements or by an unambiguous cross-Requirement rule. "

        "2. Do not silently narrow ambiguous terminology. "
        "For example, do not interpret 'characters' as 'alphabetic characters', "
        "'invalid account' as 'non-existent account', or another narrower meaning "
        "unless the supplied Requirements explicitly support that interpretation. "

        "3. Concrete test data may illustrate a confirmed rule, but it must not "
        "create or define a missing business rule. If the meaning or scope of the "
        "rule is unresolved, preserve that ambiguity instead of choosing one "
        "interpretation as fact. "

        "4. Expected Result must not be stronger than the Requirement evidence. "
        "If the Requirement states only an error condition, do not additionally "
        "assert rejection, non-processing, record changes, balance changes, or a "
        "complete success outcome unless those outcomes are explicitly supported. "

        "5. Do not force Requirement Coverage. If an unresolved business "
        "interpretation prevents objective PASS/FAIL judgement, use only the "
        "existing requirement_gaps contract. Full means no executable Test Case "
        "can be produced for that Requirement. Partial means at least one "
        "source-supported executable Test Case exists while another independent "
        "objective remains unresolved. Do not create any new gap category, "
        "business-confirmation object, manual-review object, or output field. "
    )

    SYSTEM_PROMPT = (
        AITestCaseGeneratorH1.SYSTEM_PROMPT
        + H2_EVIDENCE_GUARD
    )
