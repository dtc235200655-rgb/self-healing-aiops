"""Suggest actions locally. Never execute commands."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FIELDS = {"alert_id", "label", "severity", "target"}
SEVERITIES = {"low", "medium", "high", "critical"}


def reject(reason):
    return {"status": "REJECTED", "execution_mode": "dry_run",
            "executed": False, "reason": reason}


def propose(alert, policy):
    if not isinstance(policy, dict) or policy.get("execution_mode") != "dry_run":
        return reject("Unsafe policy mode")
    if not isinstance(alert, dict) or set(alert) != FIELDS:
        return reject("Expected alert_id, label, severity, target only")
    if any(not isinstance(alert[k], str) or not alert[k].strip() for k in FIELDS):
        return reject("Fields must be non-empty strings")
    if alert["severity"] not in SEVERITIES:
        return reject("Unknown severity")
    if alert["target"] not in policy["targets"]:
        return reject("Target not allowlisted")
    rule = policy["rules"].get(alert["label"])
    if not isinstance(rule, dict):
        return reject("Label not allowlisted")
    action = rule.get(alert["severity"])
    if not isinstance(action, str) or action not in policy["actions"]:
        return reject("Action not allowlisted")
    return dict(alert, status="DRY_RUN_SUCCESS", proposed_action=action,
                description=policy["actions"][action], execution_mode="dry_run",
                executed=False, requires_human_review=True)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser()
    parser.add_argument("--alert", type=Path, required=True)
    parser.add_argument("--policy", type=Path, default=ROOT / "config/policy.yaml")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        alert = json.loads(args.alert.read_text(encoding="utf-8-sig"))
        policy = json.loads(args.policy.read_text(encoding="utf-8-sig"))
        result = propose(alert, policy)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        result = reject("Invalid input or policy: " + str(exc))
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.output:
        try:
            with args.output.open("x", encoding="utf-8") as f:
                f.write(text + "\n")
        except OSError as exc:
            print(json.dumps(reject("Output error: " + str(exc)), ensure_ascii=False))
            return 2
    print(text)
    return 0 if result["status"] == "DRY_RUN_SUCCESS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
