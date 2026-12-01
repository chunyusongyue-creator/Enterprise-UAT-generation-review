from __future__ import annotations

from typing import Any


# ============================================================
# Default Evaluation Rules
# ============================================================

DEFAULT_EVALUATION_RULES: dict[str, Any] = {'name': 'UAT Case Quality Evaluation',
 'version': '1.2.1',
 'total_score': 100,
 'dimensions': [{'name': 'Requirement Alignment and Scenario Coverage',
                 'max_score': 25,
                 'description': 'Assess whether THIS Case tests the correct '
                                'business object, condition and '
                                'requirement-supported objective. When Base '
                                'evidence is available it is authoritative; '
                                'Enhanced or explicitly linked supporting '
                                'Requirements may clarify only applicable '
                                "context. Judge this Case's scenario, not missing "
                                'sibling cases or full-suite coverage. Do not '
                                'deduct in Alignment merely because the Expected '
                                'Result quotes an unconfirmed exact error-message '
                                'string when the core tested condition and '
                                'required class of response (for example, an '
                                'error) are supported. Assess that unsupported '
                                'wording in Expected Result Quality. Deduct in '
                                'Alignment only if the unsupported assertion '
                                'actually changes the claimed business rule, '
                                'objective, condition, or required behavior. '
                                'Never import unstated banking rules, '
                                'transactions, thresholds, downstream effects or '
                                'other Requirements without explicit applicable '
                                'evidence.'},
                {'name': 'Test Steps Quality',
                 'max_score': 20,
                 'description': 'Assess whether steps genuinely apply the claimed '
                                'test inputs and conditions, are ordered and '
                                'executable, exercise an appropriate validation '
                                'or business action, and give a checkable '
                                'observation point. Tab, moving focus, pressing '
                                'Submit, or navigating screens may be ordinary '
                                'test actions; do NOT deduct solely because the '
                                'Requirement did not specify that particular UI '
                                'action or its timing. However, do not ASSUME '
                                'that the action necessarily triggers the '
                                'relevant rule: deduct when the Case relies on an '
                                'unverified trigger so completely that the '
                                'required condition is never exercised or the '
                                'result cannot be distinguished from no '
                                'validation. Do not require a whole transaction '
                                'for a genuinely observable field-level test; '
                                'conversely, a transfer amount or submission step '
                                'essential to the claimed transaction condition '
                                'must be applied. Evaluate observable step '
                                'deficiencies here, rather than automatically '
                                'repeating an unsupported-message deduction '
                                'already accounted for in Expected Result '
                                'Quality.'},
                {'name': 'Expected Result Quality',
                 'max_score': 20,
                 'description': 'Assess the requirement-supported, observable '
                                "PASS/FAIL outcome for this Case's specific "
                                'condition, separating the core behavior from '
                                'optional details such as exact error-message '
                                'wording, UI location, timing, transaction '
                                'completion, balance change, or account creation. '
                                'An error/rejection check can be well supported '
                                'even when the source never fixes the literal '
                                'error-message string. Do not reward an '
                                'unconfirmed literal string as if it were '
                                'specified; consider its impact on this dimension '
                                'without automatically contaminating Alignment, '
                                'Traceability or Clarity. Do not require stronger '
                                'positive or downstream effects beyond the '
                                'confirmed rule. A rule-specific absence-of-error '
                                'observation may be acceptable when the test '
                                'genuinely exercises the rule, but a no-op or '
                                'unobservable outcome must not count as an '
                                'adequately verified pass. Apply the same '
                                'standard to Human and AI cases, with no '
                                'automatic score floor or fixed penalty.'},
                {'name': 'Preconditions and Test Data',
                 'max_score': 15,
                 'description': 'Assess whether the particular tested condition '
                                'can be set up reproducibly and isolated from '
                                'unrelated failures. Verify relationships among '
                                'test inputs, balances, quantities, thresholds, '
                                'identities, user roles and states only where the '
                                'Requirement makes them relevant. Concrete '
                                'example values may be illustrative fixtures, not '
                                'evidence that an account exists, a user is '
                                'authorized, or a balance is provisioned; where '
                                'validity/existence matters, require an explicit '
                                'test-environment setup or verification '
                                'condition. Do not invent or demand unsupported '
                                'account formats, thresholds, currencies, roles, '
                                'fees or business rules. Do not deduct merely for '
                                'omitting an irrelevant environment '
                                'implementation detail.'},
                {'name': 'Traceability',
                 'max_score': 10,
                 'description': 'Evaluate ONLY whether the Case identifies the '
                                'correct primary Requirement ID(s) and whether '
                                'the stated test objective can be traced '
                                'unambiguously to confirmed source evidence. Do '
                                'not subtract traceability points merely because '
                                'an exact error message is unverified, the steps '
                                'use Tab, an environment fixture is incomplete, '
                                'or another dimension has a weakness. When IDs '
                                'and objective are clearly and correctly matched, '
                                'full marks are permitted; do not assign a '
                                'habitual 9/10. Deduct for genuinely missing, '
                                'ambiguous, wrong or unsupported primary mapping, '
                                'and never count supporting Requirements as '
                                'primary coverage.'},
                {'name': 'Clarity and Consistency',
                 'max_score': 10,
                 'description': 'Evaluate independent consistency and '
                                'comprehensibility problems: contradictions '
                                'between scenario/data/steps/outcome, unresolved '
                                'placeholders, ambiguous execution instructions, '
                                'unclear test target, or conflicting conditions. '
                                'Do not reduce this dimension solely because a '
                                'literal error message or trigger was not '
                                'confirmed by Requirement evidence when that same '
                                'point has already been assessed under Expected '
                                'Result or Steps and the Case remains '
                                'understandable and internally coherent. If the '
                                'same issue independently creates a distinct '
                                'ambiguity or contradiction, explain that '
                                'separate impact. Do not reward verbosity or '
                                'penalize concise Human/AI Cases for style '
                                'alone.'}]}


# ============================================================
# Single Case Schema
# ============================================================

def build_uat_scoring_schema(
    rules: dict[str, Any],
) -> dict[str, Any]:
    """
    Build the JSON Schema for ONE UAT case evaluation.

    CodeBuddy only performs semantic scoring.

    Python will validate:
    - dimension names
    - score ranges
    - max scores
    - final total score
    """

    return {
        "type": "object",

        "properties": {

            # ------------------------------------------------
            # Case ID
            # ------------------------------------------------

            "case_id": {
                "type": "string",
            },

            # ------------------------------------------------
            # Dimension Scores
            # ------------------------------------------------

            "dimensions": {
                "type": "array",

                "items": {
                    "type": "object",

                    "properties": {

                        "name": {
                            "type": "string",
                        },

                        "score": {
                            "type": "number",
                        },

                        "max_score": {
                            "type": "number",
                        },

                        "reason": {
                            "type": "string",
                        },
                    },

                    "required": [
                        "name",
                        "score",
                        "max_score",
                        "reason",
                    ],

                    "additionalProperties": False,
                },
            },

            # ------------------------------------------------
            # Strengths
            # ------------------------------------------------

            "strengths": {
                "type": "array",

                "items": {
                    "type": "string",
                },
            },

            # ------------------------------------------------
            # Weaknesses
            # ------------------------------------------------

            "weaknesses": {
                "type": "array",

                "items": {
                    "type": "string",
                },
            },

            # ------------------------------------------------
            # Recommendations
            # ------------------------------------------------

            "recommendations": {
                "type": "array",

                "items": {
                    "type": "string",
                },
            },
        },

        # ----------------------------------------------------
        # Required Fields
        # ----------------------------------------------------

        "required": [
            "case_id",
            "dimensions",
            "strengths",
            "weaknesses",
            "recommendations",
        ],

        "additionalProperties": False,
    }


# ============================================================
# Batch Schema
# ============================================================

def build_batch_uat_scoring_schema(
    rules: dict[str, Any],
) -> dict[str, Any]:
    """
    Build the JSON Schema for BATCH UAT evaluation.

    Example:

        10 UAT cases
        -> 1 CodeBuddy call
        -> {
               "results": [
                   {...case 1 score...},
                   {...case 2 score...},
                   ...
               ]
           }

    Each item inside "results" follows the same schema
    as a single UAT case evaluation.
    """

    single_case_schema = (
        build_uat_scoring_schema(
            rules
        )
    )

    return {
        "type": "object",

        "properties": {

            "results": {
                "type": "array",

                "items": (
                    single_case_schema
                ),
            },
        },

        "required": [
            "results",
        ],

        "additionalProperties": False,
    }