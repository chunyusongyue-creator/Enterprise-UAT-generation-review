from dataclasses import dataclass, field
from typing import List, Dict


@dataclass
class TestCase:
    test_case_id: str
    requirement_id: str
    scenario: str

    preconditions: List[str] = field(default_factory=list)
    test_data: Dict[str, str] = field(default_factory=dict)
    test_steps: List[str] = field(default_factory=list)

    expected_result: str = ""
    test_type: str = ""
    priority: str = ""
    review_status: str = "待审核"

    # Acceptance-criterion attribution. The Generator fills these in the SAME
    # model call that writes the case, so no second judging call is needed.
    # They are kept out of the frozen 10-column Excel and stored in the
    # bank_v1/ac_ref.json sidecar instead.
    ac_ref: str = ""
    ac_reason: str = ""