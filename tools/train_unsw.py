"""Train UNSW-NB15 public benchmark model and aligned network-rate prior for Agent 1.

Usage:
    python tools/train_unsw.py
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.metrics import classification_report, f1_score

PROJECT_ROOT = Path(__file__).resolve().parents[1]
ALIGNED_FEATURES = ["tx_bytes_rate", "rx_bytes_rate", "rtt_ms", "loss_pct"]


def _extract_aligned_rate_df(df: pd.DataFrame) -> pd.DataFrame:
    total_pkts = (df["spkts"] + df["dpkts"]).clip(lower=1)
    total_loss = df["sloss"] + df["dloss"]
    return pd.DataFrame(
        {
            "tx_bytes_rate": pd.to_numeric(df["sload"], errors="coerce").fillna(0.0) / 8.0,
            "rx_bytes_rate": pd.to_numeric(df["dload"], errors="coerce").fillna(0.0) / 8.0,
            "rtt_ms": pd.to_numeric(df["tcprtt"], errors="coerce").fillna(0.0) * 1000.0,
            "loss_pct": (total_loss / total_pkts) * 100.0,
        }
    )


def _map_prior_label(attack_cat: str) -> str:
    cat = str(attack_cat).strip()
    if cat == "Normal":
        return "Normal"
    if cat == "DoS":
        return "DoS_Bandwidth"
    if cat == "Reconnaissance":
        return "Recon_Scan"
    return "Other_Attack"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--train-csv", default=str(PROJECT_ROOT / "data/public/UNSW_NB15_training-set.csv"))
    ap.add_argument("--test-csv", default=str(PROJECT_ROOT / "data/public/UNSW_NB15_testing-set.csv"))
    ap.add_argument("--flow-artifact", default=str(PROJECT_ROOT / "models/unsw_flow_model.joblib"))
    ap.add_argument("--prior-artifact", default=str(PROJECT_ROOT / "models/unsw_rate_prior.joblib"))
    ap.add_argument("--attach-to", default=str(PROJECT_ROOT / "models/anomaly_model_live.joblib"))
    ap.add_argument("--report", default=str(PROJECT_ROOT / "reports/unsw_nb15_metrics.json"))
    args = ap.parse_args()

    train_df = pd.read_csv(args.train_csv)
    test_df = pd.read_csv(args.test_csv)

    drop_cols = {"id", "label", "attack_cat"}
    cat_cols = ["proto", "service", "state"]
    feature_cols = [c for c in train_df.columns if c not in drop_cols]

    x_train = train_df[feature_cols].copy()
    x_test = test_df[feature_cols].copy()
    for col in cat_cols:
        x_train[col] = x_train[col].astype("category")
        x_test[col] = pd.Categorical(x_test[col], categories=x_train[col].cat.categories)

    # 1. Full UNSW-NB15 binary benchmark (Normal=0 vs Attack=1)
    bin_model = LGBMClassifier(
        n_estimators=300,
        learning_rate=0.05,
        num_leaves=31,
        class_weight="balanced",
        random_state=42,
        n_jobs=-1,
        verbose=-1,
    )
    bin_model.fit(x_train, train_df["label"])
    bin_pred = bin_model.predict(x_test)
    bin_macro_f1 = float(f1_score(test_df["label"], bin_pred, average="macro"))
    bin_report = classification_report(test_df["label"], bin_pred, output_dict=True, zero_division=0)

    # 2. Full UNSW-NB15 multiclass benchmark (10 attack_cat classes)
    multi_model = LGBMClassifier(
        objective="multiclass",
        n_estimators=300,
        learning_rate=0.05,
        num_leaves=31,
        class_weight="balanced",
        random_state=42,
        n_jobs=-1,
        verbose=-1,
    )
    multi_model.fit(x_train, train_df["attack_cat"])
    multi_pred = multi_model.predict(x_test)
    multi_macro_f1 = float(f1_score(test_df["attack_cat"], multi_pred, average="macro"))
    multi_report = classification_report(test_df["attack_cat"], multi_pred, output_dict=True, zero_division=0)

    flow_path = Path(args.flow_artifact)
    flow_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(
        {
            "dataset": "UNSW-NB15",
            "feature_columns": feature_cols,
            "categorical_columns": cat_cols,
            "binary_model": bin_model,
            "multiclass_model": multi_model,
        },
        flow_path,
    )

    # 3. Aligned 4-feature network-rate prior for live 3-VM telemetry bridge
    x_prior_tr = _extract_aligned_rate_df(train_df)
    y_prior_tr = train_df["attack_cat"].map(_map_prior_label)
    x_prior_te = _extract_aligned_rate_df(test_df)
    y_prior_te = test_df["attack_cat"].map(_map_prior_label)

    prior_model = LGBMClassifier(
        objective="multiclass",
        n_estimators=200,
        learning_rate=0.05,
        num_leaves=15,
        class_weight="balanced",
        random_state=42,
        n_jobs=-1,
        verbose=-1,
    )
    prior_model.fit(x_prior_tr, y_prior_tr)
    prior_pred = prior_model.predict(x_prior_te)
    prior_macro_f1 = float(f1_score(y_prior_te, prior_pred, average="macro"))

    prior_bundle = {
        "dataset": "UNSW-NB15",
        "feature_columns": ALIGNED_FEATURES,
        "model": prior_model,
        "classes": [str(c) for c in prior_model.classes_],
    }
    prior_path = Path(args.prior_artifact)
    prior_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(prior_bundle, prior_path)

    attach_path = Path(args.attach_to)
    attached = False
    if attach_path.is_file():
        live_artifact = joblib.load(attach_path)
        if isinstance(live_artifact, dict):
            live_artifact["public_prior"] = prior_bundle
            joblib.dump(live_artifact, attach_path)
            attached = True

    summary = {
        "dataset": "UNSW-NB15",
        "train_rows": int(len(train_df)),
        "test_rows": int(len(test_df)),
        "binary_macro_f1": bin_macro_f1,
        "binary_report": bin_report,
        "multiclass_macro_f1": multi_macro_f1,
        "multiclass_report": multi_report,
        "aligned_rate_prior_macro_f1": prior_macro_f1,
        "attached_to_live_artifact": attached,
    }
    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"UNSW-NB15 Binary (Normal vs Attack) macro-F1: {bin_macro_f1:.4f}")
    print(f"UNSW-NB15 Multiclass (10 classes) macro-F1:  {multi_macro_f1:.4f}")
    print(f"UNSW-NB15 Aligned 4-feature Prior macro-F1:  {prior_macro_f1:.4f}")
    print(f"Attached public_prior to {attach_path}: {attached}")
    print(f"Saved report: {report_path}")


if __name__ == "__main__":
    main()
