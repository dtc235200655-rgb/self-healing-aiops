"""Benchmark ML models, calibration quality, and Leave-One-Attack-Out OOD detection.

Usage:
    python tools/benchmark_models.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, f1_score, log_loss
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from self_healing_aiops.ml import (
    build_temporal_features_df,
    fit_calibrator,
    fit_isolation_forest,
)

BASE_FEATURES = [
    "probe_rtt_ms",
    "probe_lost",
    "vm1_rx_bytes_rate",
    "vm1_tx_bytes_rate",
    "vm1_load1",
    "vm2_rx_bytes_rate",
    "vm2_tx_bytes_rate",
    "vm2_cpu_pct",
    "failed_login_10s",
    "vm3_rx_bytes_rate",
    "vm3_tx_bytes_rate",
    "vm3_load1",
]
SPLIT = {
    "train": ["NM_001", "ISP_001", "BF_001", "BW_013"],
    "val": ["NM_002", "ISP_002", "BF_002", "BW_014"],
    "test": ["NM_003", "ISP_003", "BF_003", "BW_015"],
}
VM1_SPLIT = {
    "train": ["VM1_NM_001", "VM1_ISP_001", "VM1_BF_001", "VM1_BW_001"],
    "val": ["VM1_NM_002", "VM1_ISP_002", "VM1_BF_002", "VM1_BW_002"],
    "test": ["VM1_NM_003", "VM1_ISP_003", "VM1_BF_003", "VM1_BW_003"],
}


def _multiclass_brier(y_true: pd.Series, probs: np.ndarray, classes: list[str]) -> float:
    class_to_idx = {c: i for i, c in enumerate(classes)}
    y_idx = y_true.astype(str).map(class_to_idx).to_numpy()
    one_hot = np.zeros_like(probs, dtype=float)
    one_hot[np.arange(len(y_idx)), y_idx] = 1.0
    return float(np.mean(np.sum((probs - one_hot) ** 2, axis=1)))


def _load_split(data_dir: Path, split_map: dict[str, list[str]]) -> tuple[dict[str, pd.DataFrame], list[str]]:
    files = {p.stem: p for p in data_dir.rglob("*.csv")}
    missing = [s for v in split_map.values() for s in v if s not in files]
    if missing:
        raise SystemExit(f"Thiếu file dữ liệu sa bàn: {missing}")

    loaded: dict[str, pd.DataFrame] = {}
    temporal_cols: list[str] = []
    for split_name, sessions in split_map.items():
        frames = []
        for s in sessions:
            d = pd.read_csv(files[s]).sort_values("ts")
            if "session_id" not in d.columns:
                d["session_id"] = s
            frames.append(d)
        combined = pd.concat(frames, ignore_index=True)
        expanded, temporal_cols = build_temporal_features_df(
            combined, BASE_FEATURES, session_column="session_id", time_column="ts"
        )
        # Remove Normal rows that still carry non-zero failed_login_10s trailing window.
        loaded[split_name] = expanded[
            ~((expanded["label"] == "Normal") & (expanded["failed_login_10s"] > 0))
        ].reset_index(drop=True)
    return loaded, temporal_cols


def _eval_model(
    name: str,
    estimator: Any,
    x_train: pd.DataFrame,
    y_train: pd.Series,
    x_test: pd.DataFrame,
    y_test: pd.Series,
    cal_val: tuple[pd.DataFrame, pd.Series] | None = None,
) -> dict[str, Any]:
    estimator.fit(x_train, y_train)
    predictor = estimator
    if cal_val is not None:
        cal = fit_calibrator(estimator, cal_val[0], cal_val[1])
        if cal is not None:
            predictor = cal

    t0 = time.perf_counter()
    probs = predictor.predict_proba(x_test)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    classes = [str(c) for c in predictor.classes_]
    preds = [classes[int(i)] for i in np.argmax(probs, axis=1)]

    return {
        "model": name,
        "features": int(x_train.shape[1]),
        "accuracy": round(float(accuracy_score(y_test, preds)), 4),
        "macro_f1": round(float(f1_score(y_test, preds, average="macro")), 4),
        "log_loss": round(float(log_loss(y_test, probs, labels=classes)), 4),
        "brier_score": round(_multiclass_brier(y_test, probs, classes), 4),
        "latency_ms_per_sample": round(elapsed_ms / max(len(x_test), 1), 4),
    }


def _eval_leave_one_attack_out(
    data: dict[str, pd.DataFrame],
    temporal_cols: list[str],
) -> list[dict[str, Any]]:
    """Measure how well IsolationForest catches an attack class hidden during training."""
    tr, te = data["train"], data["test"]
    iso_bundle = fit_isolation_forest(tr, temporal_cols, label_column="label")
    if iso_bundle is None:
        return []

    results = []
    for unseen_cls in ["BruteForce_Scan", "Bandwidth_Hog", "ISP_Degradation"]:
        tr_seen = tr[tr["label"] != unseen_cls]
        sup = LGBMClassifier(
            objective="multiclass",
            n_estimators=200,
            learning_rate=0.05,
            num_leaves=15,
            class_weight="balanced",
            random_state=42,
            verbose=-1,
        )
        sup.fit(tr_seen[temporal_cols], tr_seen["label"])

        te_unseen = te[te["label"] == unseen_cls]
        sup_preds = sup.predict(te_unseen[temporal_cols])
        missed_as_normal = float(np.mean(sup_preds == "Normal"))

        x_unseen = iso_bundle["scaler"].transform(
            iso_bundle["imputer"].transform(te_unseen[temporal_cols].to_numpy(dtype=float))
        )
        iso_ood_rate = float(np.mean(iso_bundle["detector"].predict(x_unseen) == -1))

        results.append(
            {
                "unseen_attack": unseen_cls,
                "test_samples": int(len(te_unseen)),
                "supervised_missed_as_normal_rate": round(missed_as_normal, 4),
                "isolation_forest_ood_detection_rate": round(iso_ood_rate, 4),
            }
        )
    return results


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vm1-routed", action="store_true", help="Benchmark trên 12 phiên VM1_* định tuyến qua Router VM1.")
    args = ap.parse_args()

    if args.vm1_routed:
        data_dir = PROJECT_ROOT / "data/raw/vm1_routed"
        split_map = VM1_SPLIT
    else:
        data_dir = PROJECT_ROOT / "data/raw/normal_01/data sa bàn"
        split_map = SPLIT
    data, temporal_cols = _load_split(data_dir, split_map)
    tr, va, te = data["train"], data["val"], data["test"]

    candidates = [
        (
            "LogisticRegression (12 raw)",
            Pipeline(
                [
                    ("imp", SimpleImputer(strategy="median")),
                    ("sc", StandardScaler()),
                    ("clf", LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42)),
                ]
            ),
            BASE_FEATURES,
            None,
        ),
        (
            "LogisticRegression (60 temporal)",
            Pipeline(
                [
                    ("imp", SimpleImputer(strategy="median")),
                    ("sc", StandardScaler()),
                    ("clf", LogisticRegression(max_iter=1000, class_weight="balanced", random_state=42)),
                ]
            ),
            temporal_cols,
            None,
        ),
        (
            "RandomForest (12 raw)",
            Pipeline(
                [
                    ("imp", SimpleImputer(strategy="median")),
                    ("clf", RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42, n_jobs=-1)),
                ]
            ),
            BASE_FEATURES,
            None,
        ),
        (
            "RandomForest (60 temporal)",
            Pipeline(
                [
                    ("imp", SimpleImputer(strategy="median")),
                    ("clf", RandomForestClassifier(n_estimators=200, class_weight="balanced", random_state=42, n_jobs=-1)),
                ]
            ),
            temporal_cols,
            None,
        ),
        (
            "LightGBM (12 raw, uncalibrated)",
            LGBMClassifier(n_estimators=300, learning_rate=0.05, num_leaves=15, class_weight="balanced", random_state=42, verbose=-1),
            BASE_FEATURES,
            None,
        ),
        (
            "LightGBM (60 temporal, uncalibrated)",
            LGBMClassifier(
                n_estimators=300,
                learning_rate=0.05,
                num_leaves=15,
                colsample_bytree=0.7,
                subsample=0.8,
                subsample_freq=1,
                min_child_samples=20,
                class_weight="balanced",
                random_state=42,
                verbose=-1,
            ),
            temporal_cols,
            None,
        ),
        (
            "LightGBM (60 temporal + Calibration) [Agent 1]",
            LGBMClassifier(
                n_estimators=300,
                learning_rate=0.05,
                num_leaves=15,
                colsample_bytree=0.7,
                subsample=0.8,
                subsample_freq=1,
                min_child_samples=20,
                class_weight="balanced",
                random_state=42,
                verbose=-1,
            ),
            temporal_cols,
            (va[temporal_cols], va["label"]),
        ),
    ]

    model_rows = [
        _eval_model(name, est, tr[cols], tr["label"], te[cols], te["label"], cal)
        for name, est, cols, cal in candidates
    ]
    loao_rows = _eval_leave_one_attack_out(data, temporal_cols)

    print(f"\n=== SO SÁNH ĐA MÔ HÌNH TRÊN TẬP TEST SA BÀN ({len(te)} MẪU, CHIA THEO PHIÊN) ===")
    print(pd.DataFrame(model_rows).to_string(index=False))

    print("\n=== KIỂM TRA LEAVE-ONE-ATTACK-OUT (ISOLATION FOREST OOD) ===")
    print(pd.DataFrame(loao_rows).to_string(index=False))

    out_json = PROJECT_ROOT / "reports/benchmark_models.json"
    out_md = PROJECT_ROOT / "reports/benchmark_models.md"
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(
        json.dumps({"model_comparison": model_rows, "leave_one_attack_out": loao_rows}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    md_lines = [
        "# Kết quả đối chứng đa mô hình & Leave-One-Attack-Out",
        "",
        f"## 1. So sánh mô hình trên tập test sa bàn ({len(te)} mẫu, chia theo phiên)",
        "",
        "| Mô hình | Số feature | Accuracy | Macro-F1 | Log-Loss | Brier Score | Độ trễ (ms/mẫu) |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for r in model_rows:
        md_lines.append(
            f"| {r['model']} | {r['features']} | {r['accuracy']:.4f} | {r['macro_f1']:.4f} | "
            f"{r['log_loss']:.4f} | {r['brier_score']:.4f} | {r['latency_ms_per_sample']:.4f} |"
        )
    md_lines.extend(
        [
            "",
            "## 2. Kiểm tra Leave-One-Attack-Out (bắt tấn công chưa từng thấy)",
            "",
            "| Lớp tấn công bị ẩn khi train | Số mẫu test | Tỷ lệ bị model có giám sát bỏ sót thành Normal | Tỷ lệ Isolation Forest bắt OOD |",
            "|---|---:|---:|---:|",
        ]
    )
    for r in loao_rows:
        md_lines.append(
            f"| {r['unseen_attack']} | {r['test_samples']} | "
            f"{r['supervised_missed_as_normal_rate']:.4f} | {r['isolation_forest_ood_detection_rate']:.4f} |"
        )
    out_md.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"\nĐã lưu báo cáo: {out_json} và {out_md}")


if __name__ == "__main__":
    main()
