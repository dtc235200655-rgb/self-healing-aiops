"""Run unified evaluation on both Public Dataset (UNSW-NB15) and 3-VM Sandbox.

Usage:
    python tools/test_all.py
"""
from __future__ import annotations

import json
from pathlib import Path

import joblib
import pandas as pd
from sklearn.metrics import accuracy_score, f1_score

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def test_public_unsw() -> None:
    print("\n=== 1. KIỂM TRA DATASET CÔNG KHAI (UNSW-NB15) ===")
    report_path = PROJECT_ROOT / "reports/unsw_nb15_metrics.json"
    flow_path = PROJECT_ROOT / "models/unsw_flow_model.joblib"
    test_csv = PROJECT_ROOT / "data/public/UNSW_NB15_testing-set.csv"
    if not (flow_path.is_file() and test_csv.is_file()):
        print("Chưa có dữ liệu/model UNSW-NB15; chạy tools/train_unsw.py trước.")
        return

    bundle = joblib.load(flow_path)
    test_df = pd.read_csv(test_csv)
    x_test = test_df[bundle["feature_columns"]].copy()
    for col in bundle["categorical_columns"]:
        cats = bundle["binary_model"].booster_.pandas_categorical
        x_test[col] = x_test[col].astype("category")

    bin_pred = bundle["binary_model"].predict(x_test)
    multi_pred = bundle["multiclass_model"].predict(x_test)
    print(f"Số mẫu test độc lập: {len(test_df):,}")
    print(f"- Nhị phân (Normal vs Attack): accuracy={accuracy_score(test_df['label'], bin_pred):.4f}, "
          f"macro-F1={f1_score(test_df['label'], bin_pred, average='macro'):.4f}")
    print(f"- Đa lớp (10 loại tấn công):   accuracy={accuracy_score(test_df['attack_cat'], multi_pred):.4f}, "
          f"macro-F1={f1_score(test_df['attack_cat'], multi_pred, average='macro'):.4f}")
    if report_path.is_file():
        rep = json.loads(report_path.read_text(encoding="utf-8"))
        print(f"- Nhánh cầu nối 4-feature Prior macro-F1: {rep.get('aligned_rate_prior_macro_f1', 0.0):.4f}")


def test_sandbox_3vm() -> None:
    print("\n=== 2. KIỂM TRA SA BÀN 3 VM (HOST + TEMPORAL + ISOLATION FOREST) ===")
    import sys
    sys.path.insert(0, str(PROJECT_ROOT / "src"))
    from self_healing_aiops.ml import build_temporal_features_df, load_model

    art_path = PROJECT_ROOT / "models/anomaly_model_live.joblib"
    if not art_path.is_file():
        print("Chưa có models/anomaly_model_live.joblib; chạy train.py trước.")
        return
    art = load_model(art_path)
    base_features = art["feature_columns"]
    model_features = art.get("model_feature_columns", base_features)
    predictor = art.get("calibrator") or art["model"]

    test_sessions = ["VM1_NM_003", "VM1_ISP_003", "VM1_BF_003", "VM1_BW_003"]
    files = {p.stem: p for p in (PROJECT_ROOT / "data/raw/vm1_routed").rglob("*.csv")}
    if not all(s in files for s in test_sessions):
        test_sessions = ["NM_003", "ISP_003", "BF_003", "BW_015"]
        files = {p.stem: p for p in (PROJECT_ROOT / "data/raw/normal_01/data sa bàn").rglob("*.csv")}
    frames = []
    for s in test_sessions:
        if s in files:
            d = pd.read_csv(files[s]).sort_values("ts")
            if "session_id" not in d.columns:
                d["session_id"] = s
            frames.append(d)
    if not frames:
        print("Không tìm thấy các file test sa bàn.")
        return

    combined = pd.concat(frames, ignore_index=True)
    expanded, _ = build_temporal_features_df(combined, base_features, session_column="session_id", time_column="ts")
    clean = expanded[~((expanded.label == "Normal") & (expanded.failed_login_10s > 0))]
    preds = predictor.predict(clean[model_features])
    print(f"Số mẫu test sa bàn (4 phiên giữ riêng: {', '.join(test_sessions)}): {len(clean)}")
    print(f"- Accuracy={accuracy_score(clean['label'], preds):.4f}, "
          f"macro-F1={f1_score(clean['label'], preds, average='macro'):.4f}")

    for live_name in ["DEMO_BF_001.csv", "LIVE_BF_002.csv", "LIVE_TEST_V2_001.csv"]:
        live_file = PROJECT_ROOT / live_name
        if live_file.is_file():
            ldf = pd.read_csv(live_file)
            print(f"- File live {live_name}: {len(ldf)} dòng | phân bố nhãn: {ldf['label'].value_counts().to_dict()}")


def main() -> None:
    test_public_unsw()
    test_sandbox_3vm()


if __name__ == "__main__":
    main()
