from dataclasses import dataclass


@dataclass
class Scenario:
    scenario_id: str
    requirement_id: str
    title: str
    description: str
    scenario_type: str