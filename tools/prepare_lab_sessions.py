from __future__ import annotations

import argparse
import csv
import json
import math
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCENARIO_LABELS = {
    "normal": "Normal",
    "isp": "ISP_Degradation",
    "bw": "Bandwidth_Hog",
    "brute": "BruteForce_Scan",
}

FEATURE_COLUMNS = (
    "probe_rtt_ms",
    "probe_lost",
    "vm1_rx_bytes_per_second",
    "vm1_tx_bytes_per_second",
    "vm1_load_1m",
    "vm1_memory_available_mib",
    "vm2_rx_bytes_per_second",
    "vm2_tx_bytes_per_second",
    "vm2_cpu_pct",
    "vm2_memory_available_mib",
    "failed_login_10s",
    "vm3_rx_bytes_per_second",
    "vm3_tx_bytes_per_second",
    "vm3_load_1m",
    "vm3_memory_available_mib",
)

SOURCE_FEATURES = {
    "probe_rtt_ms": ("probe_rtt_ms", 1),
    "probe_lost": ("probe_lost", 1),
    "vm1_rx_bytes_per_second": ("vm1_rx_bytes_rate", 1),
    "vm1_tx_bytes_per_second": ("vm1_tx_bytes_rate", 1),
    "vm1_load_1m": ("vm1_load1", 1),
    "vm1_memory_available_mib": ("vm1_mem_available_kb", 1 / 1024),
    "vm2_rx_bytes_per_second": ("vm2_rx_bytes_rate", 1),
    "vm2_tx_bytes_per_second": ("vm2_tx_bytes_rate", 1),
    "vm2_cpu_pct": ("vm2_cpu_pct", 1),
    "vm2_memory_available_mib": ("vm2_mem_available_mb", 1),
    "failed_login_10s": ("failed_login_10s", 1),
    "vm3_rx_bytes_per_second": ("vm3_rx_bytes_rate", 1),
    "vm3_tx_bytes_per_second": ("vm3_tx_bytes_rate", 1),
    "vm3_load_1m": ("vm3_load1", 1),
    "vm3_memory_available_mib": ("vm3_mem_available_kb", 1 / 1024),
}

SOURCE_COLUMNS = {
    "ts",
    "session_id",
    "label",
    "scenario",
    *(source for source, _ in SOURCE_FEATURES.values()),
}
OUTPUT_COLUMNS = ("timestamp_utc", "session_id", "label", *FEATURE_COLUMNS)


def _parse_timestamp(value: str, source: Path, row_number: int) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise ValueError(
            f"{source.name}: invalid ts at row {row_number}: {value!r}."
        ) from error
    if timestamp.tzinfo is None:
        raise ValueError(
            f"{source.name}: ts must include a timezone at row {row_number}."
        )
    return timestamp.astimezone(timezone.utc)


def _read_session(path: str | Path) -> tuple[list[dict[str, Any]], str, str]:
    source = Path(path)
    with source.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if reader.fieldnames is None:
            raise ValueError(f"{source.name}: CSV is missing a header.")
        columns = set(reader.fieldnames)
        if columns != SOURCE_COLUMNS:
            missing = sorted(SOURCE_COLUMNS - columns)
            extra = sorted(columns - SOURCE_COLUMNS)
            details = []
            if missing:
                details.append(f"missing columns: {missing}")
            if extra:
                details.append(f"unmapped columns: {extra}")
            raise ValueError(f"{source.name}: " + "; ".join(details))
        raw_rows = list(reader)

    if not raw_rows:
        raise ValueError(f"{source.name}: CSV contains no samples.")

    session_ids = {row["session_id"].strip() for row in raw_rows}
    if "" in session_ids or len(session_ids) != 1:
        raise ValueError(f"{source.name}: each input must contain one non-empty session_id.")
    session_id = next(iter(session_ids))

    scenarios = {row["scenario"].strip().casefold() for row in raw_rows}
    if len(scenarios) != 1 or next(iter(scenarios)) not in SCENARIO_LABELS:
        raise ValueError(f"{source.name}: scenario must be one consistent supported value.")
    scenario = next(iter(scenarios))
    expected_attack_label = SCENARIO_LABELS[scenario]
    expected_labels = (
        {"Normal"}
        if scenario == "normal"
        else {"Normal", expected_attack_label}
    )

    normalized_rows: list[dict[str, Any]] = []
    observed_labels: set[str] = set()
    previous_timestamp: datetime | None = None
    for row_number, row in enumerate(raw_rows, start=2):
        label = row["label"].strip()
        if label not in expected_labels:
            raise ValueError(
                f"{source.name}: label {label!r} is inconsistent with "
                f"scenario {scenario!r} at row {row_number}."
            )
        observed_labels.add(label)
        timestamp = _parse_timestamp(row["ts"].strip(), source, row_number)
        if previous_timestamp is not None and timestamp <= previous_timestamp:
            raise ValueError(
                f"{source.name}: timestamps must be unique and increasing "
                f"at row {row_number}."
            )
        previous_timestamp = timestamp

        normalized: dict[str, Any] = {
            "timestamp_utc": timestamp.isoformat(timespec="microseconds").replace(
                "+00:00", "Z"
            ),
            "session_id": session_id,
            "label": label,
        }
        for feature, (source_column, scale) in SOURCE_FEATURES.items():
            raw_value = row[source_column].strip()
            if not raw_value:
                normalized[feature] = ""
                continue
            try:
                value = float(raw_value) * scale
            except ValueError as error:
                raise ValueError(
                    f"{source.name}: {source_column} must be numeric "
                    f"at row {row_number}."
                ) from error
            if not math.isfinite(value):
                raise ValueError(
                    f"{source.name}: {source_column} must be finite "
                    f"at row {row_number}."
                )
            normalized[feature] = value
        normalized_rows.append(normalized)

    if scenario != "normal" and expected_attack_label not in observed_labels:
        raise ValueError(
            f"{source.name}: scenario {scenario!r} contains no "
            f"{expected_attack_label!r} samples."
        )
    return normalized_rows, session_id, scenario


def prepare_lab_sessions(
    input_paths: list[str | Path], output_path: str | Path
) -> dict[str, Any]:
    if not input_paths:
        raise ValueError("At least one input CSV is required.")

    sources = [Path(path).resolve() for path in input_paths]
    output = Path(output_path)
    if output.resolve() in sources:
        raise ValueError("Output path must not overwrite an input CSV.")

    rows: list[dict[str, Any]] = []
    session_scenarios: dict[str, str] = {}
    for source in sources:
        session_rows, session_id, scenario = _read_session(source)
        if session_id in session_scenarios:
            raise ValueError(
                f"Duplicate session_id {session_id!r} in input files; "
                "each run must have a unique session."
            )
        session_scenarios[session_id] = scenario
        rows.extend(session_rows)

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=OUTPUT_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)

    return {
        "output": str(output),
        "source_files": [source.name for source in sources],
        "row_count": len(rows),
        "session_count": len(session_scenarios),
        "sessions_by_scenario": dict(sorted(Counter(session_scenarios.values()).items())),
        "labels": dict(sorted(Counter(row["label"] for row in rows).items())),
        "feature_columns": list(FEATURE_COLUMNS),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Normalize grouped lab session CSVs for pilot training."
    )
    parser.add_argument(
        "--input",
        action="append",
        required=True,
        help="Grouped lab session CSV; pass once per run.",
    )
    parser.add_argument("--output", default="data/lab_sessions_pilot.csv")
    args = parser.parse_args()
    print(
        json.dumps(
            prepare_lab_sessions(args.input, args.output),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
