from src.models.requirement import Requirement


class RequirementValidator:

    @staticmethod
    def validate(requirement: Requirement) -> list[str]:
        errors = []

        if not requirement.requirement_id:
            errors.append("Requirement ID 不能为空")

        if not requirement.requirement_id.startswith("REQ-"):
            errors.append("Requirement ID 格式不正确，应以 REQ- 开头")

        if not requirement.title:
            errors.append("Requirement 标题不能为空")

        if not requirement.description:
            errors.append("Requirement 描述不能为空")

        return errors