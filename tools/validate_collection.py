from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from self_healing_aiops.dataset import EXPECTED_LABELS, load_labeled_csv, split_sessions
from self_healing_aiops.telemetry_schema import CANONICAL_TELEMETRY_COLUMNS


MIN_SESSIONS_PER_LABEL = 4
MIN_SAMPLES_PER_VM_SESSION = 120
MIN_PROBE_COVERAGE = 0.80
EXPECTED_VMS = {"VM1", "VM2", "VM3"}


def validate_collection(csv_path: str | Path) -> dict[str, Any]:
    headers = set(pd.read_csv(csv_path, nrows=0).columns)
    missing_columns = sorted(set(CANONICAL_TELEMETRY_COLUMNS) - headers)
    extra_columns = sorted(headers - set(CANONICAL_TELEMETRY_COLUMNS))
    if missing_columns or extra_columns:
        details = []
        if missing_columns:
            details.append(f"missing columns: {missing_columns}")
        if extra_columns:
            details.append(f"unexpected columns: {extra_columns}")
        raise ValueError("CSV does not match the common schema: " + "; ".join(details))

    frame, feature_columns, row_counts = load_labeled_csv(
        csv_path,
        label_column="label",
        session_column="session_id",
        time_column="timestamp_utc",
    )
    issues: list[str] = []
    if "vm_id" not in frame.columns:
        raise ValueError("Normalized telemetry CSV must include vm_id.")
    if row_counts["rows_dropped_missing_required"]:
        issues.append("Rows with missing timestamp, session_id or label were dropped.")
    if row_counts["rows_dropped_invalid_timestamp"]:
        issues.append("Rows with invalid timestamps were dropped.")
    unexpected_vms = sorted(set(frame["vm_id"].astype(str)) - EXPECTED_VMS)
    if unexpected_vms:
        issues.append(f"Unexpected vm_id values: {unexpected_vms}")

    rtt_values = frame["rtt_ms"].dropna().to_numpy(dtype=float)
    if not np.isfinite(rtt_values).all() or (rtt_values < 0).any():
        issues.append("rtt_ms values must be finite and non-negative.")
    loss_values = frame["packet_loss_pct"].dropna().to_numpy(dtype=float)
    if ((loss_values < 0) | (loss_values > 100)).any():
        issues.append("packet_loss_pct values must be between 0 and 100.")

    label_counts = {
        str(label): int(count)
        for label, count in frame["label"].value_counts().sort_index().items()
    }
    sessions_by_label: dict[str, int] = {}
    for label in EXPECTED_LABELS:
        label_frame = frame[frame["label"] == label]
        session_count = int(label_frame["session_id"].nunique())
        sessions_by_label[label] = session_count
        if session_count < MIN_SESSIONS_PER_LABEL:
            issues.append(
                f"{label} has {session_count} sessions; "
                f"requires {MIN_SESSIONS_PER_LABEL}."
            )

    session_label_counts = frame.groupby("session_id")["label"].nunique()
    mixed_sessions = sorted(
        str(session_id)
        for session_id in session_label_counts[session_label_counts != 1].index
    )
    if mixed_sessions:
        issues.append(f"Each session must have one label; mixed sessions: {mixed_sessions}")

    session_summaries: dict[str, Any] = {}
    for session_id, session_frame in frame.groupby("session_id", sort=False):
        rows_by_vm: dict[str, int] = {}
        probe_coverage_by_vm: dict[str, dict[str, int]] = {}
        ranges: list[tuple[pd.Timestamp, pd.Timestamp]] = []
        for vm_id in sorted(EXPECTED_VMS):
            vm_frame = session_frame[session_frame["vm_id"] == vm_id]
            row_count = int(len(vm_frame))
            rows_by_vm[vm_id] = row_count
            probe_coverage_by_vm[vm_id] = {
                feature: int(vm_frame[feature].notna().sum())
                for feature in ("rtt_ms", "packet_loss_pct")
            }
            for feature, valid_count in probe_coverage_by_vm[vm_id].items():
                if feature == "rtt_ms" and row_count and valid_count == 0:
                    issues.append(
                        f"Session {session_id}, {vm_id} has no {feature} measurements."
                    )
                elif (
                    feature == "packet_loss_pct"
                    and row_count
                    and valid_count < math.ceil(row_count * MIN_PROBE_COVERAGE)
                ):
                    minimum_matches = math.ceil(row_count * MIN_PROBE_COVERAGE)
                    issues.append(
                        f"Session {session_id}, {vm_id} has "
                        f"{valid_count}/{row_count} matched probe samples; "
                        f"requires at least {minimum_matches} "
                        f"({MIN_PROBE_COVERAGE:.0%})."
                    )
            if row_count < MIN_SAMPLES_PER_VM_SESSION:
                issues.append(
                    f"Session {session_id}, {vm_id} has {row_count} samples; "
                    f"requires {MIN_SAMPLES_PER_VM_SESSION}."
                )
            if row_count:
                ranges.append((vm_frame["timestamp_utc"].min(), vm_frame["timestamp_utc"].max()))
        if len(ranges) == len(EXPECTED_VMS):
            overlap_start = max(start for start, _ in ranges)
            overlap_end = min(end for _, end in ranges)
            if overlap_start > overlap_end:
                issues.append(f"Session {session_id} has no timestamp overlap across VMs.")
        else:
            issues.append(f"Session {session_id} is missing one or more VM captures.")
        session_summaries[str(session_id)] = {
            "label": str(session_frame["label"].iloc[0]),
            "rows_by_vm": rows_by_vm,
            "probe_coverage_by_vm": probe_coverage_by_vm,
        }

    split_coverage: dict[str, list[str]] = {}
    session_count = int(frame["session_id"].nunique())
    if session_count < 4:
        issues.append(
            f"Only {session_count} sessions; at least 4 are needed for non-empty splits."
        )
    else:
        try:
            train_sessions, validation_sessions, test_sessions = split_sessions(
                frame, "session_id", "timestamp_utc", "label"
            )
        except ValueError as error:
            issues.append(str(error))
        else:
            for split_name, sessions in (
                ("train", train_sessions),
                ("validation", validation_sessions),
                ("test", test_sessions),
            ):
                present = set(
                    frame[frame["session_id"].isin(sessions)]["label"].astype(str)
                )
                absent = sorted(set(EXPECTED_LABELS) - present)
                split_coverage[split_name] = sorted(present)
                if absent:
                    issues.append(f"{split_name} split is missing labels: {absent}")

    return {
        **row_counts,
        "requirements": {
            "sessions_per_label": MIN_SESSIONS_PER_LABEL,
            "samples_per_vm_session": MIN_SAMPLES_PER_VM_SESSION,
            "minimum_probe_coverage": MIN_PROBE_COVERAGE,
        },
        "ready": not issues,
        "session_count": session_count,
        "sample_count": int(len(frame)),
        "labels": label_counts,
        "sessions_by_label": sessions_by_label,
        "feature_columns": feature_columns,
        "split_coverage": split_coverage,
        "session_summaries": session_summaries,
        "issues": issues,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Check per-label collection targets before model training."
    )
    parser.add_argument("--csv", required=True, help="Normalized common-schema CSV.")
    args = parser.parse_args()
    report = validate_collection(args.csv)
    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
    if not report["ready"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
