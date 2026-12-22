import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml


class PolicyError(ValueError):
    pass


ALERT_SEVERITIES = ("Critical", "High", "Medium", "Low")


def load_policy(path: str | Path) -> dict[str, Any]:
    with Path(path).open(encoding="utf-8") as policy_file:
        policy = yaml.safe_load(policy_file)
    if not isinstance(policy, dict):
        raise PolicyError("Policy must be a YAML mapping.")
    if policy.get("version") != 1:
        raise PolicyError("Unsupported policy version.")
    if policy.get("execution_enabled") is not False:
        raise PolicyError("MVP policy must keep execution_enabled set to false.")
    if not isinstance(policy.get("allowed_actions"), list):
        raise PolicyError("Policy must define an allowed_actions list.")
    if not isinstance(policy.get("recommendations"), dict):
        raise PolicyError("Policy must define a recommendations mapping.")
    action_ids: set[str] = set()
    for action in policy["allowed_actions"]:
        if not isinstance(action, dict) or not isinstance(action.get("id"), str):
            raise PolicyError("Each allowed action must have a string id.")
        if action["id"] in action_ids:
            raise PolicyError(f"Duplicate action id: {action['id']}")
        if not isinstance(action.get("labels"), list):
            raise PolicyError(f"Action {action['id']} must define labels.")
        action_ids.add(action["id"])
    for label, action_id in policy["recommendations"].items():
        if action_id not in action_ids:
            raise PolicyError(f"Recommendation for {label} is not allowlisted.")
    alert_recommendations = policy.get("alert_recommendations")
    if not isinstance(alert_recommendations, dict) or not alert_recommendations:
        raise PolicyError("Policy must define alert_recommendations.")
    actions_by_id = {action["id"]: action for action in policy["allowed_actions"]}
    for label, severity_actions in alert_recommendations.items():
        if not isinstance(label, str) or not isinstance(severity_actions, dict):
            raise PolicyError("Each alert label must map severities to actions.")
        if set(severity_actions) != set(ALERT_SEVERITIES):
            raise PolicyError(
                f"Alert recommendations for {label} must define every severity: "
                + ", ".join(ALERT_SEVERITIES)
            )
        for action_id in severity_actions.values():
            action = actions_by_id.get(action_id)
            if action is None:
                raise PolicyError(
                    f"Alert recommendation for {label} is not allowlisted."
                )
            if label not in action["labels"]:
                raise PolicyError(
                    f"Alert action {action_id} is not approved for {label}."
                )
    return policy


def recommend_alert_action(
    alert: dict[str, Any], policy: dict[str, Any]
) -> dict[str, str]:
    for field in ("scenario_id", "timestamp", "label", "severity"):
        value = alert.get(field)
        if not isinstance(value, str) or not value.strip():
            raise PolicyError(f"Alert field {field} must be a non-empty string.")

    label = alert["label"]
    severity = alert["severity"]
    try:
        datetime.fromisoformat(alert["timestamp"].replace("Z", "+00:00"))
    except ValueError as error:
        raise PolicyError("Alert timestamp must be ISO 8601.") from error
    severity_actions = policy["alert_recommendations"].get(label)
    if severity_actions is None:
        raise PolicyError(f"No alert recommendations are configured for {label}.")
    if severity not in ALERT_SEVERITIES:
        raise PolicyError(
            "Alert severity must be one of: " + ", ".join(ALERT_SEVERITIES)
        )

    action_id = severity_actions[severity]
    action = next(
        (item for item in policy["allowed_actions"] if item["id"] == action_id),
        None,
    )
    if action is None or label not in action["labels"]:
        raise PolicyError(f"Alert action {action_id} is not allowlisted for {label}.")
    return {"id": action_id, "description": action.get("description", "")}


def check_action(
    policy: dict[str, Any], label: str, action_id: str
) -> tuple[bool, str]:
    action = next(
        (item for item in policy["allowed_actions"] if item["id"] == action_id),
        None,
    )
    if action is None:
        return False, "Action is not allowlisted."
    if label not in action["labels"]:
        return False, "Action is not approved for this anomaly label."
    if policy["recommendations"].get(label) != action_id:
        return False, "Action does not match the policy recommendation."
    return True, "Approved for dry-run only."


def dry_run(
    policy: dict[str, Any],
    label: str,
    action_id: str,
    audit_path: str | Path,
) -> dict[str, Any]:
    approved, reason = check_action(policy, label, action_id)
    decision = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "label": label,
        "action_id": action_id,
        "approved": approved,
        "execution": "dry_run",
        "executed": False,
        "reason": reason,
    }
    audit_file = Path(audit_path)
    audit_file.parent.mkdir(parents=True, exist_ok=True)
    with audit_file.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(decision, ensure_ascii=False) + "\n")
    return decision


def dry_run_alert(
    alert: dict[str, Any],
    policy: dict[str, Any],
    audit_path: str | Path,
) -> dict[str, Any]:
    action = recommend_alert_action(alert, policy)
    decision = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "scenario_id": alert["scenario_id"],
        "alert_timestamp": alert["timestamp"],
        "label": alert["label"],
        "severity": alert["severity"],
        "proposed_action": action,
        "approved": True,
        "execution": "dry_run",
        "executed": False,
        "reason": "Allowlisted proposal only; no command was run.",
    }
    audit_file = Path(audit_path)
    audit_file.parent.mkdir(parents=True, exist_ok=True)
    with audit_file.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(decision, ensure_ascii=False) + "\n")
    return decision
