from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
import shap
from lightgbm import LGBMClassifier
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import IsolationForest
from sklearn.frozen import FrozenEstimator
from sklearn.impute import SimpleImputer
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.preprocessing import StandardScaler

from .dataset import load_labeled_csv, split_sessions, validate_dataset

TEMPORAL_SUFFIXES = ("roll10_mean", "roll10_std", "delta_10s", "zscore_10s")


def _parse_timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def temporal_feature_names(base_features: list[str]) -> list[str]:
    names = list(base_features)
    for col in base_features:
        for suffix in TEMPORAL_SUFFIXES:
            names.append(f"{col}__{suffix}")
    return names


def build_temporal_features_df(
    frame: pd.DataFrame,
    base_features: list[str],
    session_column: str = "session_id",
    time_column: str = "timestamp",
) -> tuple[pd.DataFrame, list[str]]:
    """Expand raw telemetry columns with causal 10-sample rolling statistics per session."""
    ordered = frame.copy()
    ordered["_orig_idx"] = np.arange(len(ordered))
    ordered["_parsed_ts"] = pd.to_datetime(ordered[time_column], utc=True, errors="coerce")
    ordered = ordered.sort_values([session_column, "_parsed_ts", "_orig_idx"])

    derived_cols: dict[str, pd.Series] = {}
    grouped = ordered.groupby(session_column, sort=False)
    for col in base_features:
        series = pd.to_numeric(ordered[col], errors="coerce").astype(float)
        shifted = grouped[col].transform(lambda s: pd.to_numeric(s, errors="coerce").shift(1))
        roll_mean = shifted.groupby(ordered[session_column], sort=False).transform(
            lambda s: s.rolling(10, min_periods=1).mean()
        )
        roll_std = shifted.groupby(ordered[session_column], sort=False).transform(
            lambda s: s.rolling(10, min_periods=2).std()
        )
        roll_mean_filled = roll_mean.fillna(series)
        roll_std_filled = roll_std.fillna(0.0)
        delta = (series - roll_mean_filled).fillna(0.0)
        zscore = (delta / (roll_std_filled + 1e-6)).clip(-10.0, 10.0).fillna(0.0)

        derived_cols[f"{col}__roll10_mean"] = roll_mean_filled
        derived_cols[f"{col}__roll10_std"] = roll_std_filled
        derived_cols[f"{col}__delta_10s"] = delta
        derived_cols[f"{col}__zscore_10s"] = zscore

    derived_df = pd.DataFrame(derived_cols, index=ordered.index)
    result = pd.concat([ordered, derived_df], axis=1).sort_values("_orig_idx")
    result = result.drop(columns=["_orig_idx", "_parsed_ts"]).reset_index(drop=True)
    return result, temporal_feature_names(base_features)


def build_temporal_feature_row(
    row: dict[str, float],
    base_features: list[str],
    prior_rows: list[tuple[datetime, dict[str, Any]]],
) -> dict[str, float]:
    """Build the same causal temporal feature vector for a single live sample."""
    expanded = dict(row)
    for col in base_features:
        history_vals: list[float] = []
        for _, previous in prior_rows:
            try:
                val = float(previous[col])
                if not np.isnan(val):
                    history_vals.append(val)
            except (KeyError, TypeError, ValueError):
                continue
        current = row[col]
        if history_vals:
            arr = np.asarray(history_vals, dtype=float)
            roll_mean = float(np.mean(arr))
            roll_std = float(np.std(arr, ddof=1)) if len(arr) >= 2 else 0.0
        else:
            roll_mean = current
            roll_std = 0.0
        delta = current - roll_mean
        zscore = float(np.clip(delta / (roll_std + 1e-6), -10.0, 10.0))
        expanded[f"{col}__roll10_mean"] = roll_mean
        expanded[f"{col}__roll10_std"] = roll_std
        expanded[f"{col}__delta_10s"] = delta
        expanded[f"{col}__zscore_10s"] = zscore
    return expanded


def fit_isolation_forest(
    train_df: pd.DataFrame,
    model_features: list[str],
    label_column: str = "label",
    normal_label: str = "Normal",
    contamination: float = 0.02,
    random_state: int = 42,
) -> dict[str, Any] | None:
    """Fit an unsupervised IsolationForest solely on Normal training samples."""
    normal_df = train_df[train_df[label_column].astype(str) == normal_label]
    if len(normal_df) < 10:
        return None
    x_normal = normal_df[model_features].to_numpy(dtype=float)
    imputer = SimpleImputer(strategy="median")
    scaler = StandardScaler()
    x_scaled = scaler.fit_transform(imputer.fit_transform(x_normal))
    detector = IsolationForest(
        n_estimators=200,
        contamination=contamination,
        random_state=random_state,
        n_jobs=-1,
    )
    detector.fit(x_scaled)
    return {"imputer": imputer, "scaler": scaler, "detector": detector}


def score_isolation_forest(
    iso_bundle: dict[str, Any] | None,
    feature_frame: pd.DataFrame,
    model_features: list[str],
) -> tuple[float | None, bool | None]:
    if not iso_bundle:
        return None, None
    x = feature_frame[model_features].to_numpy(dtype=float)
    x_scaled = iso_bundle["scaler"].transform(iso_bundle["imputer"].transform(x))
    # Negate decision_function so higher means more anomalous; > 0 indicates OOD.
    score = float(-iso_bundle["detector"].decision_function(x_scaled)[0])
    is_ood = bool(iso_bundle["detector"].predict(x_scaled)[0] == -1)
    return score, is_ood


def fit_calibrator(
    model: LGBMClassifier,
    val_x: pd.DataFrame,
    val_y: pd.Series,
) -> CalibratedClassifierCV | None:
    """Calibrate multiclass probabilities on a held-out validation split."""
    if len(val_x) < 10 or val_y.nunique() < len(model.classes_):
        return None
    if val_y.value_counts().min() < 2:
        return None
    calibrator = CalibratedClassifierCV(FrozenEstimator(model), method="sigmoid")
    calibrator.fit(val_x, val_y)
    return calibrator


def _compute_uncertainty(probabilities: np.ndarray) -> dict[str, float]:
    clipped = np.clip(probabilities, 1e-12, 1.0)
    entropy = float(-np.sum(clipped * np.log2(clipped)))
    sorted_probs = np.sort(probabilities)[::-1]
    margin = float(sorted_probs[0] - sorted_probs[1]) if len(sorted_probs) > 1 else float(sorted_probs[0])
    return {"entropy": entropy, "margin": margin}


def train_model(
    csv_path: str | Path,
    artifact_path: str | Path,
    label_column: str = "label",
    session_column: str = "session_id",
    time_column: str = "timestamp",
    pilot: bool = False,
) -> dict[str, Any]:
<<<<<<< HEAD
    frame, base_features, _ = load_labeled_csv(
=======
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
>>>>>>> ea1a19f198f10edc7c15525751e3bfa23a43fa19
        csv_path, label_column, session_column, time_column
    )
    if frame[label_column].nunique() < 2:
        raise ValueError("Training requires at least two observed labels.")

<<<<<<< HEAD
    expanded_frame, model_features = build_temporal_features_df(
        frame, base_features, session_column, time_column
=======
    train_sessions, validation_sessions, test_sessions = split_sessions(
        frame, session_column, time_column, label_column
>>>>>>> ea1a19f198f10edc7c15525751e3bfa23a43fa19
    )

    train_sessions, validation_sessions, test_sessions = split_sessions(
        expanded_frame, session_column, time_column
    )
    train = expanded_frame[expanded_frame[session_column].isin(train_sessions)]
    validation = expanded_frame[expanded_frame[session_column].isin(validation_sessions)]
    test = expanded_frame[expanded_frame[session_column].isin(test_sessions)]
    if train[label_column].nunique() < 2:
        raise ValueError("Training sessions contain fewer than two labels.")
    if validation.empty or test.empty:
        raise ValueError("Training requires non-empty validation and test splits.")

    n_classes = int(train[label_column].nunique())
    model = LGBMClassifier(
        objective="multiclass" if n_classes > 2 else "binary",
        n_estimators=300,
        learning_rate=0.05,
        num_leaves=15,
        colsample_bytree=0.7,
        subsample=0.8,
        subsample_freq=1,
        min_child_samples=20,
        class_weight="balanced",
        random_state=42,
        verbosity=-1,
    )
<<<<<<< HEAD
    model.fit(train[model_features], train[label_column])

    calibrator = fit_calibrator(model, validation[model_features], validation[label_column])
    iso_bundle = fit_isolation_forest(train, model_features, label_column=label_column)

    predictor = calibrator if calibrator is not None else model
    predictions = predictor.predict(test[model_features])
    labels = sorted(expanded_frame[label_column].astype(str).unique())
=======
    model.fit(train[feature_columns], train[label_column])
    predictions = model.predict(test[feature_columns])
    trained_labels = sorted(train[label_column].astype(str).unique())
    test_labels = sorted(test[label_column].astype(str).unique())
    evaluation_labels = sorted(set(trained_labels) | set(test_labels))
>>>>>>> ea1a19f198f10edc7c15525751e3bfa23a43fa19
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
        "feature_columns": base_features,
        "model_feature_columns": model_features,
        "calibrated": calibrator is not None,
        "isolation_forest_enabled": iso_bundle is not None,
    }
    artifact = {
        "schema_version": 2,
        "model": model,
        "calibrator": calibrator,
        "isolation_forest": iso_bundle,
        "feature_columns": base_features,
        "model_feature_columns": model_features,
        "classes": [str(c) for c in model.classes_],
    }
<<<<<<< HEAD
=======
    artifact = {
        "model": model,
        "feature_columns": feature_columns,
        "training_mode": "pilot" if pilot else "full",
        "trained_labels": trained_labels,
    }
>>>>>>> ea1a19f198f10edc7c15525751e3bfa23a43fa19
    artifact_file = Path(artifact_path)
    artifact_file.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, artifact_file)
    return metrics


def load_model(path: str | Path) -> dict[str, Any]:
    artifact = joblib.load(path)
    if not isinstance(artifact, dict) or not {"model", "feature_columns"} <= artifact.keys():
        raise ValueError("Model artifact has an unsupported format.")
    return artifact


def _base_feature_name(feature_name: str) -> str:
    for suffix in TEMPORAL_SUFFIXES:
        token = f"__{suffix}"
        if feature_name.endswith(token):
            return feature_name[: -len(token)]
    return feature_name


def predict_context(
    artifact: dict[str, Any],
    telemetry: dict[str, Any],
    timestamp: str,
    history: list[dict[str, Any]],
) -> dict[str, Any]:
    base_features: list[str] = artifact["feature_columns"]
    model_features: list[str] = artifact.get("model_feature_columns", base_features)
    missing = [name for name in base_features if name not in telemetry]
    if missing:
        raise ValueError(f"Telemetry is missing model features: {missing}")
    try:
        base_row = {name: float(telemetry[name]) for name in base_features}
    except (TypeError, ValueError) as error:
        raise ValueError("All model telemetry features must be numeric.") from error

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
    for name in base_features:
        values = []
        for _, previous in prior_rows:
            try:
                values.append(float(previous[name]))
            except (KeyError, TypeError, ValueError):
                continue
        deltas[name] = base_row[name] - float(np.mean(values)) if values else None

    if model_features != base_features:
        expanded_row = build_temporal_feature_row(base_row, base_features, prior_rows)
        feature_frame = pd.DataFrame([expanded_row], columns=model_features)
    else:
        expanded_row = base_row
        feature_frame = pd.DataFrame([base_row], columns=base_features)

    model = artifact["model"]
    calibrator = artifact.get("calibrator")
    predictor = calibrator if calibrator is not None else model
    probabilities = predictor.predict_proba(feature_frame)[0]
    classes = [str(label) for label in model.classes_]
    selected_index = int(np.argmax(probabilities))
    selected_label = classes[selected_index]

    anomaly_score, is_ood = score_isolation_forest(
        artifact.get("isolation_forest"), feature_frame, model_features
    )
    uncertainty = _compute_uncertainty(probabilities)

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
    top_features = []
    for index in order:
        feat_name = model_features[index]
        base_name = _base_feature_name(feat_name)
        top_features.append(
            {
                "feature": feat_name,
                "value": float(expanded_row[feat_name]),
                "baseline_delta_10s": deltas.get(base_name),
                "shap_impact": float(contributions[index]),
            }
        )

    context: dict[str, Any] = {
        "timestamp": timestamp,
        "label": selected_label,
        "confidence": float(probabilities[selected_index]),
        "probabilities": {
            label: float(probability)
            for label, probability in zip(classes, probabilities)
        },
        "top_features": top_features,
        "baseline_delta": deltas,
        "uncertainty": uncertainty,
    }
    if anomaly_score is not None:
        context["anomaly_score"] = anomaly_score
        context["is_ood"] = is_ood

    public_prior = artifact.get("public_prior")
    if isinstance(public_prior, dict) and "model" in public_prior:
        prior_row = pd.DataFrame(
            [
                {
                    "tx_bytes_rate": float(base_row.get("vm3_tx_bytes_rate", base_row.get("vm2_tx_bytes_rate", 0.0))),
                    "rx_bytes_rate": float(base_row.get("vm2_rx_bytes_rate", base_row.get("vm3_rx_bytes_rate", 0.0))),
                    "rtt_ms": float(base_row.get("probe_rtt_ms", 0.0)),
                    "loss_pct": float(base_row.get("probe_lost", 0.0)),
                }
            ],
            columns=public_prior["feature_columns"],
        )
        prior_probs = public_prior["model"].predict_proba(prior_row)[0]
        prior_classes = [str(c) for c in public_prior["model"].classes_]
        prior_idx = int(np.argmax(prior_probs))
        context["public_benchmark_prior"] = {
            "dataset": public_prior.get("dataset", "UNSW-NB15"),
            "label": prior_classes[prior_idx],
            "confidence": float(prior_probs[prior_idx]),
        }
    return context
