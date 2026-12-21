import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import yaml


class PolicyError(ValueError):
    pass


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
    return policy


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
