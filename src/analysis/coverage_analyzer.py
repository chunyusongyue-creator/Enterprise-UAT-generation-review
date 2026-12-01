from src.models.requirement import Requirement
from src.models.test_case import TestCase


class CoverageAnalyzer:

    @staticmethod
    def calculate(
        requirements: list[Requirement],
        test_cases: list[TestCase]
    ) -> dict:

        total_requirements = len(requirements)

        covered_requirement_ids = {
            test_case.requirement_id
            for test_case in test_cases
        }

        covered_requirements = [
            requirement
            for requirement in requirements
            if requirement.requirement_id in covered_requirement_ids
        ]

        uncovered_requirements = [
            requirement
            for requirement in requirements
            if requirement.requirement_id not in covered_requirement_ids
        ]

        if total_requirements == 0:
            coverage_rate = 0.0
        else:
            coverage_rate = (
                len(covered_requirements)
                / total_requirements
                * 100
            )

        return {
            "total_requirements": total_requirements,
            "covered_requirements": len(covered_requirements),
            "uncovered_requirements": len(uncovered_requirements),
            "coverage_rate": coverage_rate,
            "uncovered_requirement_ids": [
                requirement.requirement_id
                for requirement in uncovered_requirements
            ]
        }