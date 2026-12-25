from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd


EXPECTED_LABELS = (
    "Normal",
    "ISP_Degradation",
    "Bandwidth_Hog",
    "BruteForce_Scan",
)

_METADATA_COLUMN_NAMES = {
    "class",
    "device",
    "event",
    "host",
    "id",
    "record",
    "run",
    "scenario",
    "severity",
    "source",
    "target",
    "vm",
}


def _is_metadata_column(column: str) -> bool:
    normalized = column.strip().casefold()
    return normalized in _METADATA_COLUMN_NAMES or normalized.endswith(
        ("_id", "_label", "_class", "_code")
    )


def load_labeled_csv(
    csv_path: str | Path,
    label_column: str = "label",
    session_column: str = "session_id",
    time_column: str = "timestamp",
) -> tuple[pd.DataFrame, list[str], dict[str, int]]:
    frame = pd.read_csv(csv_path)
    required = {label_column, session_column, time_column}
    missing_columns = required - set(frame.columns)
    if missing_columns:
        raise ValueError(f"CSV is missing required columns: {sorted(missing_columns)}")

    input_rows = len(frame)
    frame[label_column] = frame[label_column].astype("string").str.strip()
    frame[session_column] = frame[session_column].astype("string").str.strip()
    missing_required = frame[list(required)].isna().any(axis=1)
    blank_required = frame[[label_column, session_column]].eq("").any(axis=1)
    missing_required_rows = int((missing_required | blank_required).sum())
    frame = frame.loc[~(missing_required | blank_required)].copy()

    frame[time_column] = pd.to_datetime(frame[time_column], utc=True, errors="coerce")
    invalid_timestamp_rows = int(frame[time_column].isna().sum())
    frame = frame.dropna(subset=[time_column]).copy()
    if frame.empty:
        raise ValueError("No usable rows remain after validating labels, sessions and timestamps.")

    frame[label_column] = frame[label_column].astype(str)
    frame[session_column] = frame[session_column].astype(str)
    excluded = {label_column, session_column, time_column}
    metadata_columns = {
        column
        for column in frame.columns
        if column not in excluded and _is_metadata_column(column)
    }
    feature_columns = [
        column
        for column in frame.select_dtypes(include=[np.number]).columns
        if column not in excluded and column not in metadata_columns
    ]
    if not feature_columns:
        raise ValueError("CSV must contain at least one numeric telemetry feature.")
    counts = {
        "input_rows": input_rows,
        "rows_dropped_missing_required": missing_required_rows,
        "rows_dropped_invalid_timestamp": invalid_timestamp_rows,
        "usable_rows": len(frame),
    }
    return frame, feature_columns, counts


def split_sessions(
    frame: pd.DataFrame,
    session_column: str,
    time_column: str,
    label_column: str = "label",
) -> tuple[set[str], set[str], set[str]]:
    session_labels = frame.groupby(session_column, sort=False)[label_column].agg(
        lambda values: set(values.astype(str))
    )
    session_summary = frame.groupby(session_column, sort=False).agg(
        start_time=(time_column, "min")
    )
    if len(session_summary) < 4:
        raise ValueError("At least 4 distinct sessions are required for train/validation/test splits.")
    invalid_sessions = {
        session: sorted(labels - {"Normal"})
        for session, labels in session_labels.items()
        if len(labels - {"Normal"}) > 1
    }
    if invalid_sessions:
        raise ValueError(
            "Each session may contain Normal and at most one attack label; "
            f"found multiple attack labels: {invalid_sessions}"
        )
    session_summary["session_label"] = session_labels.map(
        lambda labels: next(iter(labels - {"Normal"}), "Normal")
    )

    train_sessions: set[str] = set()
    validation_sessions: set[str] = set()
    test_sessions: set[str] = set()
    for _, label_sessions in session_summary.groupby(
        "session_label", sort=True
    ):
        ordered_sessions = list(
            label_sessions.sort_values("start_time", kind="stable").index
        )
        session_count = len(ordered_sessions)
        if session_count >= 4:
            train_count = max(2, int(session_count * 0.70))
            validation_count = max(1, int(session_count * 0.15))
            if train_count + validation_count >= session_count:
                train_count = session_count - 2
                validation_count = 1
        elif session_count == 3:
            train_count = 1
            validation_count = 1
        elif session_count == 2:
            train_count = 1
            validation_count = 0
        else:
            train_count = 1
            validation_count = 0

        train_sessions.update(ordered_sessions[:train_count])
        validation_sessions.update(
            ordered_sessions[train_count : train_count + validation_count]
        )
        test_sessions.update(ordered_sessions[train_count + validation_count :])

    return train_sessions, validation_sessions, test_sessions


def validate_dataset(
    csv_path: str | Path,
    label_column: str = "label",
    session_column: str = "session_id",
    time_column: str = "timestamp",
) -> dict[str, Any]:
    frame, feature_columns, row_counts = load_labeled_csv(
        csv_path, label_column, session_column, time_column
    )
    class_counts = {
        str(label): int(count)
        for label, count in frame[label_column].value_counts().sort_index().items()
    }
    labels = set(class_counts)
    missing_expected = sorted(set(EXPECTED_LABELS) - labels)
    unexpected_labels = sorted(labels - set(EXPECTED_LABELS))
    warnings: list[str] = []
    if missing_expected:
        warnings.append(
            "Expected labels absent from this CSV: " + ", ".join(missing_expected)
        )
    if unexpected_labels:
        warnings.append(
            "Labels outside the MVP target set: " + ", ".join(unexpected_labels)
        )
    if row_counts["rows_dropped_missing_required"]:
        warnings.append("Rows without a label, session id or timestamp were excluded.")
    if row_counts["rows_dropped_invalid_timestamp"]:
        warnings.append("Rows with invalid timestamps were excluded.")

    split_counts: dict[str, Any] = {}
    trainable = False
    session_count = int(frame[session_column].nunique())
    if session_count >= 4:
        try:
            train_sessions, validation_sessions, test_sessions = split_sessions(
                frame, session_column, time_column, label_column
            )
        except ValueError as error:
            warnings.append(str(error))
        else:
            for name, sessions in (
                ("train", train_sessions),
                ("validation", validation_sessions),
                ("test", test_sessions),
            ):
                subset = frame[frame[session_column].isin(sessions)]
                split_counts[name] = {
                    "session_count": len(sessions),
                    "sample_count": len(subset),
                    "samples_by_class": {
                        str(label): int(count)
                        for label, count in subset[label_column]
                        .value_counts()
                        .sort_index()
                        .items()
                    },
                }
            split_labels: dict[str, set[str]] = {}
            for split_name in ("train", "validation", "test"):
                present = set(split_counts[split_name]["samples_by_class"])
                split_labels[split_name] = present
                absent = sorted(set(EXPECTED_LABELS) - present)
                if absent:
                    warnings.append(
                        f"{split_name} split is missing expected labels: "
                        + ", ".join(absent)
                    )
            trainable = (
                not missing_expected
                and not unexpected_labels
                and all(
                    set(EXPECTED_LABELS) <= present
                    for present in split_labels.values()
                )
            )
    else:
        warnings.append(
            "At least 4 distinct sessions are required to create non-empty "
            "train/validation/test splits."
        )

    metadata_columns = sorted(
        column
        for column in frame.columns
        if column not in {label_column, session_column, time_column}
        and _is_metadata_column(column)
    )
    non_numeric_columns = [
        column
        for column in frame.columns
        if column not in {label_column, session_column, time_column}
        and column not in feature_columns
        and column not in metadata_columns
    ]
    if metadata_columns:
        warnings.append(
            "Metadata/ID columns are excluded from model features: "
            + ", ".join(metadata_columns)
        )
    if non_numeric_columns:
        warnings.append(
            "Non-numeric columns are not used as model features: "
            + ", ".join(non_numeric_columns)
        )
    if not trainable:
        warnings.append(
            "Dataset is not ready to train: all expected labels must be present "
            "in the train, validation and test session splits."
        )

    return {
        **row_counts,
        "trainable": trainable,
        "session_count": session_count,
        "class_counts": class_counts,
        "missing_expected_labels": missing_expected,
        "unexpected_labels": unexpected_labels,
        "feature_columns": feature_columns,
        "metadata_columns_excluded": metadata_columns,
        "feature_missing_counts": {
            column: int(frame[column].isna().sum()) for column in feature_columns
        },
        "split_counts": split_counts,
        "warnings": warnings,
    }
