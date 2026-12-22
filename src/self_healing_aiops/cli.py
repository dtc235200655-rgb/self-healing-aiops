import argparse
import json
from pathlib import Path
from typing import Any

from .dataset import validate_dataset
from .ml import train_model
from .workflow import build_workflow


def _write_json(data: dict[str, Any]) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))


def main() -> None:
    parser = argparse.ArgumentParser(prog="self-healing-aiops")
    commands = parser.add_subparsers(dest="command", required=True)

    train = commands.add_parser("train", help="Train/evaluate on a labeled CSV.")
    train.add_argument("--csv", required=True)
    train.add_argument("--artifact", default="models/anomaly_model.joblib")
    train.add_argument("--time-column", default="timestamp")

    validate = commands.add_parser(
        "validate-data", help="Check CSV labels, sessions, features and split coverage."
    )
    validate.add_argument("--csv", required=True)
    validate.add_argument("--time-column", default="timestamp")

    run = commands.add_parser("run", help="Run the read-only, dry-run workflow.")
    run.add_argument("--input", required=True, help="JSON telemetry/evidence request.")
    run.add_argument("--model", default="models/anomaly_model.joblib")
    run.add_argument("--policy", default="configs/policy.yaml")
    run.add_argument("--audit", default="data/audit.jsonl")
    run.add_argument("--ollama-model", default="qwen2.5:7b")
    run.add_argument("--ollama-url", default="http://localhost:11434")
    args = parser.parse_args()

    if args.command == "validate-data":
        report = validate_dataset(args.csv, time_column=args.time_column)
        _write_json(report)
        if not report["trainable"]:
            raise SystemExit(2)
        return
    if args.command == "train":
        _write_json(
            train_model(args.csv, args.artifact, time_column=args.time_column)
        )
        return
    request_path = Path(args.input)
    with request_path.open(encoding="utf-8") as stream:
        request = json.load(stream)
    workflow = build_workflow(
        args.model,
        args.policy,
        args.audit,
        args.ollama_model,
        args.ollama_url,
    )
    _write_json(workflow.invoke({"request": request, "retry_count": 0}))


if __name__ == "__main__":
    main()
