"""DeepSeek V4.1 Flash — H1: Observable Results and Execution Verification.

Only the Generator system prompt changes. H0 schema, batching, gap handling,
validation and downstream pipeline are inherited without modification.
"""
from src.generation.ai_test_case_generator import AITestCaseGenerator


class AITestCaseGeneratorH1DeepSeek(AITestCaseGenerator):
    """Lightweight DeepSeek H1 focused on observable results and execution verification."""

    PROMPT_VERSION = "H1_DEEPSEEK_OBSERVABLE_RESULTS"

    H1_REFINEMENT = """
DEEPSEEK H1 — OBSERVABLE UAT RESULTS (LIGHTWEIGHT)
Follow the original H0 rules and JSON schema without changing gap criteria.

1. Each Test Case tests ONE requirement-backed condition. Name the specific
   documented module/field where known; never invent an unspecified field.
2. Test Steps must include (a) setting up the known test condition and its
   example input, (b) the user action, and (c) a distinct observation or
   verification step after that action. State what the tester must inspect.
3. Expected Result must say what observable requirement-specific response
   constitutes PASS/FAIL. Never stop at 'system accepts/rejects the input'.
   For documented mandatory/invalid/error rules, describe a visible validation
   error or the absence of that specific error, only as supported by evidence.
   Do not assume that 'no validation error' implies successful transaction,
   navigation, saved records, or completed account creation.
4. Test Data: connect each example value to the specific field and a matching
   precondition. An example account number is NOT proof that it exists or is
   valid: use a confirmed fixture where existence or validity matters.
   For a documented numeric threshold, give threshold-specific data without
   inventing other business rules, currency, account formats, or fees.
5. If the source does not define 'special characters', prohibited fields or
   account invalidity, do not arbitrarily define those rules. Keep the H0
   Full/Partial Gap policy, and test independent supported outcomes where
   objectively possible; no dummy cases merely for higher coverage.
6. Keep steps short, avoid duplicating cases, and check that scenario, data,
   steps and expected result refer to the SAME rule and test condition.
Return ONLY JSON matching the original schema; no explanations or new keys.
"""

    SYSTEM_PROMPT = AITestCaseGenerator.SYSTEM_PROMPT + H1_REFINEMENT
