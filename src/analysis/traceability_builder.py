from src.models.requirement import Requirement
from src.models.test_case import TestCase


class TraceabilityBuilder:

    @staticmethod
    def build(
        requirements: list[Requirement],
        test_cases: list[TestCase]
    ) -> dict:

        traceability_matrix = {}

        for requirement in requirements:

            related_test_cases = []

            for test_case in test_cases:

                if test_case.requirement_id == requirement.requirement_id:
                    related_test_cases.append(test_case.test_case_id)

            traceability_matrix[requirement.requirement_id] = related_test_cases

        return traceability_matrix