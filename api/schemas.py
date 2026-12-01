"""Explicit request/response schemas (validated, no free-form commands)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

BACKENDS = ("codebuddy_cli", "direct_api")
MODELS = ("hy4-preview", "glm-5.3", "deepseek-v4.1-flash")
PROMPT_VERSIONS = ("H0", "H1", "H2", "H3", "H4")


class UploadOut(BaseModel):
    upload_id: str
    name: str
    size: int
    sha256: str
    created_at: str


class WorkspaceSwitchIn(BaseModel):
    run_id: str = Field(min_length=1, max_length=200)
    mode: Literal["preview", "edit"] = "preview"


class PreferencesIn(BaseModel):
    language: Literal["zh", "en"] | None = None
    backend: Literal["codebuddy_cli", "direct_api"] | None = None
    model: str | None = None
    prompt_version: str | None = None
    bank_v1: bool | None = None
    react: bool | None = None
    issue_agent: bool | None = None

    @field_validator("model")
    @classmethod
    def _model(cls, value):
        if value is not None and value not in MODELS:
            raise ValueError("unsupported model")
        return value

    @field_validator("prompt_version")
    @classmethod
    def _prompt(cls, value):
        if value is not None and value not in PROMPT_VERSIONS:
            raise ValueError("unsupported generator prompt version")
        return value


class TaskCreateIn(BaseModel):
    upload_id: str = Field(min_length=1, max_length=100)
    backend: Literal["codebuddy_cli", "direct_api"] = "codebuddy_cli"
    model: str = "hy4-preview"
    prompt_version: str = "H2"
    bank_v1: bool = True
    react: bool = False
    issue_agent: bool = False
    language: Literal["zh", "en"] = "zh"
    estimated_requirement_count: int = Field(default=5, ge=1, le=10000)
    preflight_confirmed: bool = False

    @field_validator("model")
    @classmethod
    def _model(cls, value):
        if value not in MODELS:
            raise ValueError("unsupported model")
        return value

    @field_validator("prompt_version")
    @classmethod
    def _prompt(cls, value):
        if value not in PROMPT_VERSIONS:
            raise ValueError("unsupported generator prompt version")
        return value


class ClarificationAnswersIn(BaseModel):
    answers: dict[str, str] = Field(default_factory=dict)


class CasePayloadIn(BaseModel):
    requirement_id: str = Field(min_length=1, max_length=200)
    scenario: str = Field(min_length=1, max_length=20000)
    preconditions: list[str] | str = Field(default_factory=list)
    test_data: str = ""
    test_steps: list[str] | str = Field(default_factory=list)
    expected_result: str = Field(min_length=1, max_length=20000)
    test_type: str = ""
    priority: str = ""
    review_status: str | None = None


class CasePatchIn(BaseModel):
    scenario: str | None = None
    preconditions: list[str] | str | None = None
    test_data: str | None = None
    test_steps: list[str] | str | None = None
    expected_result: str | None = None
    test_type: str | None = None
    priority: str | None = None
    review_status: str | None = None

    @field_validator("review_status")
    @classmethod
    def _status(cls, value):
        if value is not None and value not in ("待审核", "已确认", "需修改"):
            raise ValueError("unsupported review status")
        return value


class WorkspaceSupplementIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    requirement_id: str = Field(default="", max_length=200)


class CaseSaveIn(BaseModel):    expected_rows_hash: str = ""


class RegenerateIn(BaseModel):
    instruction: str = Field(default="", max_length=8000)
    model: str | None = None
    prompt_version: str | None = None


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=20000)
    model: str | None = None
    prompt_version: str | None = None
    language: Literal["zh", "en"] | None = None
    case_id: str = ""
    case_version: int | None = None


class ChatConfirmIn(BaseModel):
    model: str | None = None
    prompt_version: str | None = None
    language: Literal["zh", "en"] | None = None


class DraftReviewIn(BaseModel):
    case: dict[str, Any]
    case_id: str = ""
    requirement_id: str = ""
    action: Literal["edit", "add", "delete"] = "edit"


class ScoringCompareIn(BaseModel):
    runs: list[str] = Field(min_length=1, max_length=3)
    requirement_count: int = Field(default=20, ge=1, le=10000)


class RunDeleteIn(BaseModel):
    confirm: str = Field(min_length=1, max_length=200)
    mode: Literal["quarantine"] = "quarantine"


class GlobalStopIn(BaseModel):
    reason: str = Field(default="", max_length=500)


class LimitsIn(BaseModel):
    concurrency_limit: int | None = Field(default=None, ge=1, le=2)
    codebuddy_limit: int | None = Field(default=None, ge=0, le=1)
    task_time_limit_minutes: int | None = Field(default=None, ge=0, le=1440)


class RunRenameIn(BaseModel):
    new_name: str = Field(min_length=1, max_length=120)


class HumanDecisionIn(BaseModel):
    case_id: str = Field(min_length=1, max_length=200)
    requirement_id: str = Field(min_length=1, max_length=200)
    candidate: dict[str, Any]
    decision: Literal["CONFIRMED", "REJECTED", "PENDING"]
    note: str = Field(default="", max_length=3000)


class AcReviewIn(BaseModel):
    case_id: str = Field(min_length=1, max_length=200)
    decision: Literal["AGREE", "DISAGREE", "PENDING"]
    note: str = Field(default="", max_length=1000)


class EstimateOut(BaseModel):
    requirement_count: int
    test_case_count: int | None = None
    estimate_seconds: float | None = None
    estimate_mode: str = ""
    estimate_basis: str = ""
    lower_seconds: float | None = None
    upper_seconds: float | None = None
    range_low: str = ""
    range_high: str = ""
    source: str = "app.py _estimate_total_runtime (extracted verbatim)"


class ScoringUploadOut(BaseModel):
    upload_id: str
    kind: str
    name: str
    size: int
    sha256: str
    created_at: str


class ScoringGroupIn(BaseModel):
    label: str = Field(min_length=1, max_length=120)
    evaluation_upload: str = Field(min_length=1, max_length=64)
    uat_upload: str = Field(min_length=1, max_length=64)
    usage_upload: str | None = None
    timing_upload: str | None = None
    plan_upload: str | None = None
    metadata_upload: str | None = None


class CaseScoringStartIn(BaseModel):
    run_id: str = Field(default="", max_length=200)
    uat_upload: str = Field(default="", max_length=64)
    requirements_upload: str = Field(default="", max_length=64)
    model: Literal["kimi-k3", "deepseek-v4.1-flash"] = "kimi-k3"
    timeout: int = Field(default=600, ge=60, le=3600)
    batch_size: int = Field(default=10, ge=1, le=10)


class ScoringCompareUploadsIn(BaseModel):
    groups: list[ScoringGroupIn] = Field(min_length=2, max_length=3)
    requirement_count: int = Field(default=20, ge=1, le=10000)
