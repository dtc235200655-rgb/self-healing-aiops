from typing import Any

from .policy import check_action


def verify(
    context: dict[str, Any],
    diagnosis: dict[str, Any],
    action: dict[str, str],
    evidence: list[dict[str, str]],
    policy: dict[str, Any],
) -> dict[str, Any]:
    issues: list[str] = []
    expected_label = context["label"]
    if diagnosis.get("label") != expected_label:
        issues.append("Diagnosis label does not match the detector output.")

    evidence_by_id = {item["id"]: item for item in evidence}
    cited_ids = diagnosis.get("evidence_ids")
    if (
        not isinstance(cited_ids, list)
        or not cited_ids
        or not all(isinstance(item, str) for item in cited_ids)
    ):
        issues.append("Diagnosis must cite at least one evidence record.")
        cited_ids = []
    cited = [evidence_by_id[item] for item in cited_ids if item in evidence_by_id]
    if len(cited) != len(cited_ids):
        issues.append("Diagnosis cites an unknown evidence record.")
    if diagnosis.get("device") and (
        not isinstance(diagnosis["device"], str)
        or not any(
            diagnosis["device"] in item["text"] for item in cited
        )
    ):
        issues.append("Reported device is not present in the cited evidence.")
    if diagnosis.get("ip") and (
        not isinstance(diagnosis["ip"], str)
        or not any(
            diagnosis["ip"] in item["text"] for item in cited
        )
    ):
        issues.append("Reported IP is not present in the cited evidence.")
    if not isinstance(diagnosis.get("summary"), str) or not diagnosis["summary"].strip():
        issues.append("Diagnosis summary is empty.")
    confidence = diagnosis.get("confidence")
    if not isinstance(confidence, (int, float)) or not 0 <= confidence <= 1:
        issues.append("Diagnosis confidence must be between 0 and 1.")

    approved, reason = check_action(policy, expected_label, action.get("id", ""))
    if not approved:
        issues.append(reason)
    return {"passed": not issues, "issues": issues}
