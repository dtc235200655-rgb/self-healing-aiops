from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import shap
from lightgbm import LGBMClassifier
from sklearn.metrics import classification_report, confusion_matrix, f1_score

from .dataset import load_labeled_csv, split_sessions, validate_dataset


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def train_model(
    csv_path: str | Path,
    artifact_path: str | Path,
    label_column: str = "label",
    session_column: str = "session_id",
    time_column: str = "timestamp",
    pilot: bool = False,
) -> dict[str, Any]:
    readiness = validate_dataset(
        csv_path,
        label_column=label_column,
        session_column=session_column,
        time_column=time_column,
    )
    if not readiness["trainable"] and not pilot:
        raise ValueError(
            "Dataset is not trainable. "
            + " ".join(readiness["warnings"])
        )
    if not readiness["split_counts"]:
        raise ValueError(
            "Pilot training still requires at least 4 distinct sessions "
            "for non-empty train/validation/test splits."
        )

    frame, feature_columns, _ = load_labeled_csv(
        csv_path, label_column, session_column, time_column
    )
    if frame[label_column].nunique() < 2:
        raise ValueError("Training requires at least two observed labels.")

    train_sessions, validation_sessions, test_sessions = split_sessions(
        frame, session_column, time_column, label_column
    )
    train = frame[frame[session_column].isin(train_sessions)]
    validation = frame[frame[session_column].isin(validation_sessions)]
    test = frame[frame[session_column].isin(test_sessions)]
    if train[label_column].nunique() < 2:
        raise ValueError("Training sessions contain fewer than two labels.")
    if validation.empty or test.empty:
        raise ValueError("Training requires non-empty validation and test splits.")

    model = LGBMClassifier(
        objective="multiclass",
        n_estimators=300,
        class_weight="balanced",
        random_state=42,
        verbosity=-1,
    )
    model.fit(train[feature_columns], train[label_column])
    predictions = model.predict(test[feature_columns])
    trained_labels = sorted(train[label_column].astype(str).unique())
    test_labels = sorted(test[label_column].astype(str).unique())
    evaluation_labels = sorted(set(trained_labels) | set(test_labels))
    report = classification_report(
        test[label_column],
        predictions,
        labels=test_labels,
        output_dict=True,
        zero_division=0,
    )
    metrics = {
        "macro_f1": float(
            f1_score(
                test[label_column],
                predictions,
                labels=test_labels,
                average="macro",
                zero_division=0,
            )
        ),
        "per_class": report,
        "confusion_matrix": confusion_matrix(
            test[label_column], predictions, labels=evaluation_labels
        ).tolist(),
        "class_labels": trained_labels,
        "evaluation_labels": evaluation_labels,
        "test_labels": test_labels,
        "macro_f1_labels": test_labels,
        "training_labels_without_test_samples": sorted(
            set(trained_labels) - set(test_labels)
        ),
        "test_labels_not_seen_in_training": sorted(
            set(test_labels) - set(trained_labels)
        ),
        "missing_expected_labels": readiness["missing_expected_labels"],
        "training_mode": "pilot" if pilot else "full",
        "test_sample_count": int(len(test)),
        "test_samples_by_class": {
            str(label): int(count)
            for label, count in test[label_column].value_counts().items()
        },
        "train_session_count": len(train_sessions),
        "validation_session_count": len(validation_sessions),
        "test_session_count": len(test_sessions),
        "validation_sample_count": int(len(validation)),
        "feature_columns": feature_columns,
    }
    artifact = {
        "model": model,
        "feature_columns": feature_columns,
        "training_mode": "pilot" if pilot else "full",
        "trained_labels": trained_labels,
    }
    artifact_file = Path(artifact_path)
    artifact_file.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, artifact_file)
    return metrics


def load_model(path: str | Path) -> dict[str, Any]:
    artifact = joblib.load(path)
    if not isinstance(artifact, dict) or not {"model", "feature_columns"} <= artifact.keys():
        raise ValueError("Model artifact has an unsupported format.")
    return artifact


def predict_context(
    artifact: dict[str, Any],
    telemetry: dict[str, Any],
    timestamp: str,
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    feature_columns: list[str] = artifact["feature_columns"]
    missing = [name for name in feature_columns if name not in telemetry]
    if missing:
        raise ValueError(f"Telemetry is missing model features: {missing}")
    try:
        row = {name: float(telemetry[name]) for name in feature_columns}
    except (TypeError, ValueError) as error:
        raise ValueError("All model telemetry features must be numeric.") from error
    feature_frame = pd.DataFrame([row], columns=feature_columns)
    model = artifact["model"]
    probabilities = model.predict_proba(feature_frame)[0]
    classes = [str(label) for label in model.classes_]
    selected_index = int(np.argmax(probabilities))
    selected_label = classes[selected_index]

    prior_rows: list[tuple[datetime, dict[str, Any]]] = []
    now = _parse_timestamp(timestamp)
    for item in history:
        try:
            prior_time = _parse_timestamp(str(item["timestamp"]))
            values = item["telemetry"]
        except (KeyError, TypeError, ValueError):
            continue
        if 0 < (now - prior_time).total_seconds() <= 10:
            prior_rows.append((prior_time, values))
    deltas: dict[str, float | None] = {}
    for name in feature_columns:
        values = []
        for _, previous in prior_rows:
            try:
                values.append(float(previous[name]))
            except (KeyError, TypeError, ValueError):
                continue
        deltas[name] = (
            row[name] - float(np.mean(values)) if values else None
        )

    explainer = shap.TreeExplainer(model)
    shap_values = explainer.shap_values(feature_frame)
    if isinstance(shap_values, list):
        contributions = np.asarray(shap_values[selected_index])[0]
    else:
        values = np.asarray(shap_values)
        if values.ndim == 3:
            if values.shape[-1] == len(classes):
                contributions = values[0, :, selected_index]
            elif values.shape[1] == len(classes):
                contributions = values[0, selected_index, :]
            else:
                raise ValueError("Unexpected SHAP output shape for multiclass model.")
        elif values.ndim == 2:
            contributions = values[0]
        else:
            raise ValueError("Unexpected SHAP output dimensions.")
    order = np.argsort(np.abs(contributions))[::-1][:3]
    top_features = [
        {
            "feature": feature_columns[index],
            "value": row[feature_columns[index]],
            "baseline_delta_10s": deltas[feature_columns[index]],
            "shap_impact": float(contributions[index]),
        }
        for index in order
    ]
    return {
        "timestamp": timestamp,
        "label": selected_label,
        "confidence": float(probabilities[selected_index]),
        "probabilities": {
            label: float(probability)
            for label, probability in zip(classes, probabilities)
        },
        "top_features": top_features,
        "baseline_delta": deltas,
    }
