from dataclasses import dataclass, field
from typing import List


@dataclass
class Requirement:
    # 需求基本信息
    requirement_id: str
    title: str
    description: str

    # 需求分类
    requirement_type: str = ""

    # 业务信息
    user_roles: List[str] = field(default_factory=list)
    preconditions: List[str] = field(default_factory=list)
    business_process: List[str] = field(default_factory=list)
    business_rules: List[str] = field(default_factory=list)

    # 输入输出
    inputs: List[str] = field(default_factory=list)
    outputs: List[str] = field(default_factory=list)

    # 场景
    normal_scenarios: List[str] = field(default_factory=list)
    exception_scenarios: List[str] = field(default_factory=list)

    # 验收标准
    acceptance_criteria: List[str] = field(default_factory=list)

    # 来源追溯
    source_section: str = ""