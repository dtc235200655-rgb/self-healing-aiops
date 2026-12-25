from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.model_selection import StratifiedGroupKFold


FEATURE_COLUMNS = [
    "probe_rtt_ms",
    "probe_lost",
    "vm1_rx_bytes_rate",
    "vm1_tx_bytes_rate",
    "vm1_load1",
    "vm1_mem_available_kb",
    "vm2_rx_bytes_rate",
    "vm2_tx_bytes_rate",
    "vm2_cpu_pct",
    "vm2_mem_available_mb",
    "failed_login_10s",
    "vm3_rx_bytes_rate",
    "vm3_tx_bytes_rate",
    "vm3_load1",
    "vm3_mem_available_kb",
]


def load_pilot_csvs(data_dir: Path) -> tuple[pd.DataFrame, list[str], dict[str, Any]]:
    files = sorted(data_dir.rglob("*.csv"))
    manual_bw_files = [
        data_dir.parent / "BW_011" / "BW_011_merged.csv",
        data_dir.parent / "BW_012" / "BW_012_merged.csv",
    ]
    files.extend(path for path in manual_bw_files if path.is_file())
    if not files:
        raise ValueError(f"No CSV files found under {data_dir}")

    frames = []
    for path in files:
        frame = pd.read_csv(path)
        aliases = {
            "ts": "timestamp",
            "probe_packet_loss_pct": "probe_lost",
            "vm2_available_memory_mb": "vm2_mem_available_mb",
            "vm2_rx_bytes_total_rate": "vm2_rx_bytes_rate",
            "vm2_tx_bytes_total_rate": "vm2_tx_bytes_rate",
        }
        frame = frame.rename(columns={key: value for key, value in aliases.items() if key in frame})
        required = {"timestamp", "session_id", "label"}
        missing = required - set(frame.columns)
        if missing:
            raise ValueError(f"{path.name} is missing columns: {sorted(missing)}")
        frame["session_id"] = frame["session_id"].astype("string").str.strip()
        frame["label"] = frame["label"].astype("string").str.strip()
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], utc=True, errors="coerce")
        frames.append(frame)

    data = pd.concat(frames, ignore_index=True)
    invalid = data["timestamp"].isna() | data["session_id"].isna() | data["label"].isna()
    if invalid.any():
        raise ValueError(f"Required fields are missing/invalid in {int(invalid.sum())} rows")
    if data[["session_id", "label"]].eq("").any(axis=None):
        raise ValueError("Blank session_id or label values found")

    feature_columns = [column for column in FEATURE_COLUMNS if column in data.columns]
    missing_features = sorted(set(FEATURE_COLUMNS) - set(feature_columns))
    if missing_features:
        raise ValueError(f"Pilot inputs are missing canonical features: {missing_features}")
    for column in feature_columns:
        data[column] = pd.to_numeric(data[column], errors="coerce")

    summary = {
        "input_files": [str(path) for path in files],
        "row_count": int(len(data)),
        "session_count": int(data["session_id"].nunique()),
        "class_counts": {
            str(key): int(value) for key, value in data["label"].value_counts().sort_index().items()
        },
        "sessions_by_class": {},
        "feature_columns": feature_columns,
        "feature_missing_counts": {
            column: int(data[column].isna().sum()) for column in feature_columns
        },
    }
    for label, group in data.groupby("label"):
        summary["sessions_by_class"][str(label)] = sorted(
            str(value) for value in group["session_id"].unique()
        )
    return data.sort_values(["timestamp", "session_id"]).reset_index(drop=True), feature_columns, summary


def make_model() -> LGBMClassifier:
    return LGBMClassifier(
        objective="multiclass",
        n_estimators=200,
        learning_rate=0.05,
        num_leaves=15,
        class_weight="balanced",
        random_state=42,
        verbosity=-1,
    )


def train_pilot(data_dir: Path, dataset_path: Path, artifact_path: Path, report_path: Path) -> dict[str, Any]:
    frame, feature_columns, summary = load_pilot_csvs(data_dir)
    labels = sorted(frame["label"].astype(str).unique())
    if len(labels) < 2:
        raise ValueError("Pilot training requires at least two classes")
    if frame["session_id"].nunique() < 3:
        raise ValueError("Three-fold session-grouped pilot evaluation requires at least 3 sessions")

    dataset_path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(dataset_path, index=False)

    X = frame[feature_columns]
    y = frame["label"].astype(str)
    groups = frame["session_id"].astype(str)
    splitter = StratifiedGroupKFold(n_splits=3, shuffle=False)
    out_of_fold = np.empty(len(frame), dtype=object)
    folds = []

    for fold_index, (train_indices, test_indices) in enumerate(splitter.split(X, y, groups), start=1):
        train_labels = set(y.iloc[train_indices])
        test_labels = set(y.iloc[test_indices])
        if train_labels != set(labels) or test_labels != set(labels):
            raise ValueError(
                f"Fold {fold_index} lacks a class: train={sorted(train_labels)}, test={sorted(test_labels)}"
            )
        model = make_model()
        model.fit(X.iloc[train_indices], y.iloc[train_indices])
        predictions = model.predict(X.iloc[test_indices]).astype(str)
        out_of_fold[test_indices] = predictions
        folds.append(
            {
                "fold": fold_index,
                "train_sessions": sorted(groups.iloc[train_indices].unique().tolist()),
                "test_sessions": sorted(groups.iloc[test_indices].unique().tolist()),
                "train_rows": int(len(train_indices)),
                "test_rows": int(len(test_indices)),
                "test_samples_by_class": {
                    str(key): int(value)
                    for key, value in y.iloc[test_indices].value_counts().sort_index().items()
                },
            }
        )

    report = classification_report(y, out_of_fold, labels=labels, output_dict=True, zero_division=0)
    metrics = {
        **summary,
        "pilot_scope": "four-class pilot from the provided scenario-bench CSVs",
        "evaluation": "3-fold StratifiedGroupKFold; sessions are kept wholly within one fold",
        "macro_f1_oof": float(f1_score(y, out_of_fold, labels=labels, average="macro", zero_division=0)),
        "per_class_oof": report,
        "confusion_matrix_oof": confusion_matrix(y, out_of_fold, labels=labels).tolist(),
        "class_labels": labels,
        "folds": folds,
        "limitations": [
            "The scenario-bench inputs contain three distinct sessions for each attack class; BW_011 and BW_012 add two manually collected Bandwidth_Hog sessions.",
            "BW_012 has only 47 time-aligned merged rows because its probe started late.",
            "BW_011/BW_012 lack failed_login_10s; those feature values remain missing for those sessions.",
            "ISP_001 contains three missing probe_rtt_ms values; LightGBM receives them as missing values.",
            "No public benchmark dataset is included in this training input.",
        ],
    }

    final_model = make_model()
    final_model.fit(X, y)
    artifact_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "model": final_model,
            "feature_columns": feature_columns,
            "classes": labels,
            "training_summary": metrics,
        },
        artifact_path,
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(metrics, indent=2, ensure_ascii=False), encoding="utf-8")
    return metrics


def main() -> None:
    parser = argparse.ArgumentParser(description="Train a four-class, session-grouped AIOps pilot.")
    parser.add_argument("--data-dir", type=Path, default=Path("data/raw/sa_ban"))
    parser.add_argument("--dataset", type=Path, default=Path("data/labeled_pilot.csv"))
    parser.add_argument("--artifact", type=Path, default=Path("models/anomaly_model_pilot.joblib"))
    parser.add_argument("--report", type=Path, default=Path("reports/pilot_metrics.json"))
    args = parser.parse_args()
    print(json.dumps(train_pilot(args.data_dir, args.dataset, args.artifact, args.report), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
