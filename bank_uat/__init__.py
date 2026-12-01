"""BANK_V1: a synthetic, evidence-first banking UAT research extension.

This package is NOT affiliated with or a statement of Bank of China's rules.
"""
from .knowledge import load_knowledge, compare_mock_facts, extract_explicit_thresholds
from .planner import plan_requirements, render_generator_context
from .validation import validate_cases, extract_case_records
from .integration import prepare_bank_v1, BankV1GeneratorClient, BankV1ReviewerClient

__all__ = [
    "load_knowledge", "compare_mock_facts", "extract_explicit_thresholds",
    "plan_requirements", "render_generator_context", "validate_cases",
    "extract_case_records", "prepare_bank_v1", "BankV1GeneratorClient", "BankV1ReviewerClient",
]
