"""Response models shared by every endpoint of the /api/v1 contract (XC-FND-06, IF-01).

``ErrorResponse`` is DS-24 exactly as ``jude_api.platform.errors.error_body`` produces it;
every /api/v1 operation declares it as its ``default`` response, so the generated client
knows the error shape.
"""

from datetime import datetime
from typing import Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field

StepTarget = Literal[
    "S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "S9", "S10", "S11", "S12",
    "SIGN_IN", "ADMIN", "CURRENT",
]  # fmt: skip
STEP_DESCRIPTION = (
    "Where the user resolves the code (FN-UIX-03): a WF-MVP-01 step S1..S12, SIGN_IN, ADMIN, "
    "or CURRENT (the current screen)"
)


class Gate(BaseModel):
    """One failed gate or field (DS-24 ``gates[]``)."""

    model_config = ConfigDict(extra="forbid")
    code: str
    detail: str | None = None
    link: str | None = None
    message_ru: str = Field(description="Russian message for code (NFR-05)")
    step: StepTarget = Field(description=STEP_DESCRIPTION)


class ErrorResponse(BaseModel):
    """DS-24 error envelope. ``error`` is a code from the error catalogue (IDR-05)."""

    model_config = ConfigDict(extra="forbid")
    error: str = Field(description="Error catalogue code (error/1, IDR-05)")
    http_status: int
    message_ru: str = Field(description="User-facing message, Russian (NFR-05)")
    step: StepTarget = Field(description=STEP_DESCRIPTION)
    gates: list[Gate]
    correlation_id: str | None = Field(
        description="Same value as the X-Correlation-ID response header (XC-FND-11)"
    )


ERROR_RESPONSES: dict[int | str, dict[str, object]] = {
    "default": {"model": ErrorResponse, "description": "Error (DS-24)"},
}


class HealthChecks(BaseModel):
    model_config = ConfigDict(extra="forbid")
    database: Literal["ok", "fail"]


class HealthResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Literal["ok", "unavailable"]
    service: Literal["api"]
    checks: HealthChecks


class JobResultSummary(BaseModel):
    """Summary of the job-result/1 envelope: the kernel report, never the geometry itself."""

    op_type: str
    op_version: int
    status: Literal["ok", "rejected", "failed"]
    reason_code: str | None
    output_names: list[str]
    report: dict[str, Any]


class JobStatusResponse(BaseModel):
    """FN-JOB-03: what the UI polls while a job runs."""

    model_config = ConfigDict(extra="forbid")
    job_id: uuid.UUID
    type: str
    status: Literal["queued", "running", "succeeded", "failed"]
    attempts: int
    progress: float | None = Field(
        description="0..1 when the job reports progress; null otherwise", ge=0.0, le=1.0
    )
    result: JobResultSummary | None
    error_code: str | None = Field(description="Error catalogue code when status is failed")
    message_ru: str | None = Field(description="Russian message for error_code (NFR-05)")
    step: StepTarget | None = Field(
        description="Where the user resolves error_code, or the rejected op's reason_code "
        "(FN-UIX-03); null when neither is set"
    )
    correlation_id: str | None
    created_at: datetime
    finished_at: datetime | None


class DisplayLodResponse(BaseModel):
    """FN-UIX-02: the display LOD of a case mesh (jude-mesh/1, display_only, INV-10)."""

    model_config = ConfigDict(extra="forbid")
    sha256: str = Field(pattern="^[0-9a-f]{64}$", description="Fetch it from href (FN-BLB-02)")
    source_sha256: str = Field(pattern="^[0-9a-f]{64}$")
    format: Literal["jude-mesh/1"]
    faces: int = Field(ge=0)
    vertices: int = Field(ge=0)
    source_faces: int = Field(ge=0)
    decimated: bool
    target_faces: int = Field(ge=1, description="The deployment's display budget (PM-10)")
    frame: Literal["F_file", "F_scan", "F_anat", "F_export"] | None
    size_bytes: int = Field(ge=0)
    href: str
