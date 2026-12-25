from typing import Any, NotRequired, TypedDict


class Evidence(TypedDict):
    id: str
    source: str
    text: str


class AnomalyContext(TypedDict):
    timestamp: str
    label: str
    confidence: float
    probabilities: dict[str, float]
    top_features: list[dict[str, Any]]
    baseline_delta: dict[str, float | None]
    anomaly_score: NotRequired[float | None]
    is_ood: NotRequired[bool | None]
    uncertainty: NotRequired[dict[str, float]]


class Diagnosis(TypedDict):
    label: str
    summary: str
    device: str | None
    ip: str | None
    evidence_ids: list[str]
    confidence: float


class WorkflowState(TypedDict, total=False):
    request: dict[str, Any]
    context: AnomalyContext
    diagnosis: Diagnosis
    action: dict[str, str]
    guardian: dict[str, Any]
    feedback: str
    retry_count: int
    retry_requested: bool
    decision: dict[str, Any]
    error: NotRequired[str]
