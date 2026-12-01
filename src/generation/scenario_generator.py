from src.models.requirement import Requirement
from src.models.scenario import Scenario


class ScenarioGenerator:

    @staticmethod
    def generate(requirement: Requirement) -> list[Scenario]:

        scenarios = []

        # 从 REQ-001 中取得 001
        requirement_number = requirement.requirement_id.replace("REQ-", "")

        positive = Scenario(
            scenario_id=f"SC-{requirement_number}-01",
            requirement_id=requirement.requirement_id,
            title=f"{requirement.title} - 正常场景",
            description=f"验证用户能够按照正常业务流程完成：{requirement.title}",
            scenario_type="Positive"
        )

        negative = Scenario(
            scenario_id=f"SC-{requirement_number}-02",
            requirement_id=requirement.requirement_id,
            title=f"{requirement.title} - 异常场景",
            description=f"验证输入或业务条件不满足时，系统能够正确处理：{requirement.title}",
            scenario_type="Negative"
        )

        boundary = Scenario(
            scenario_id=f"SC-{requirement_number}-03",
            requirement_id=requirement.requirement_id,
            title=f"{requirement.title} - 边界场景",
            description=f"验证边界条件下系统处理是否正确：{requirement.title}",
            scenario_type="Boundary"
        )

        scenarios.append(positive)
        scenarios.append(negative)
        scenarios.append(boundary)

        return scenarios