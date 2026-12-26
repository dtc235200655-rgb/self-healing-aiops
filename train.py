"""Huan luyen LightGBM 4 lop (temporal features + calibration + Isolation Forest), giai thich bang SHAP.
Chay: python train.py --data <thu muc chua CSV (ke ca thu muc con)>
"""
import argparse, json, sys
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier, early_stopping
import shap
from sklearn.metrics import classification_report, confusion_matrix

PROJECT_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_ROOT / "src"))
from self_healing_aiops.ml import (
    build_temporal_features_df,
    fit_calibrator,
    fit_isolation_forest,
)

FEATURES = ["probe_rtt_ms", "probe_lost", "vm1_rx_bytes_rate", "vm1_tx_bytes_rate", "vm1_load1",
            "vm2_rx_bytes_rate", "vm2_tx_bytes_rate", "vm2_cpu_pct", "failed_login_10s",
            "vm3_rx_bytes_rate", "vm3_tx_bytes_rate", "vm3_load1"]
SPLIT = {"train": ["NM_001", "ISP_001", "BF_001", "BW_013"],
         "val":   ["NM_002", "ISP_002", "BF_002", "BW_014"],
         "test":  ["NM_003", "ISP_003", "BF_003", "BW_015"]}
VM1_SPLIT = {"train": ["VM1_NM_001", "VM1_ISP_001", "VM1_BF_001", "VM1_BW_001"],
             "val":   ["VM1_NM_002", "VM1_ISP_002", "VM1_BF_002", "VM1_BW_002"],
             "test":  ["VM1_NM_003", "VM1_ISP_003", "VM1_BF_003", "VM1_BW_003"]}

ap = argparse.ArgumentParser()
ap.add_argument("--data", default=".")
ap.add_argument("--vm1-routed", action="store_true",
                help="Dùng 12 phiên VM1_* định tuyến qua Router VM1 thay cho bộ split cũ.")
ap.add_argument("--artifact", default="models/anomaly_model_live.joblib",
                help="Đường dẫn artifact joblib để workflow live nạp.")
ap.add_argument("--joblib-only", action="store_true",
                help="Chỉ ghi artifact joblib; giữ nguyên model_lgbm.txt và alerts_sample.json hiện có.")
args = ap.parse_args()
if args.vm1_routed:
    SPLIT = VM1_SPLIT

files = {p.stem: p for p in Path(args.data).rglob("*.csv")}
missing = [s for v in SPLIT.values() for s in v if s not in files]
if missing:
    raise SystemExit(f"Thieu file: {missing}")

def load(sessions):
    frames = []
    for s in sessions:
        d = pd.read_csv(files[s]).sort_values("ts")
        if "session_id" not in d.columns:
            d["session_id"] = s
        frames.append(d)
    combined = pd.concat(frames, ignore_index=True)
    expanded, model_features = build_temporal_features_df(
        combined, FEATURES, session_column="session_id", time_column="ts"
    )
    return expanded, model_features

def clean(d):  # bo dong Normal con dinh cua so dem dang nhap sai
    return d[~((d.label == "Normal") & (d.failed_login_10s > 0))]

loaded = {k: load(v) for k, v in SPLIT.items()}
MODEL_FEATURES = loaded["train"][1]
data = {k: loaded[k][0] for k in SPLIT}
tr, va, te = (clean(data[k]) for k in ("train", "val", "test"))

model = LGBMClassifier(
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
)
model.fit(
    tr[MODEL_FEATURES],
    tr.label,
    eval_set=[(va[MODEL_FEATURES], va.label)],
    callbacks=[early_stopping(30, verbose=False)],
)
classes = [str(c) for c in model.classes_]

calibrator = fit_calibrator(model, va[MODEL_FEATURES], va.label)
iso_bundle = fit_isolation_forest(tr, MODEL_FEATURES, label_column="label")
predictor = calibrator if calibrator is not None else model

for name, d in [("val", va), ("test", te), ("test (chua loc)", data["test"])]:
    pred = predictor.predict(d[MODEL_FEATURES])
    print(f"\n=== {name}: {len(d)} mau (calibrated={calibrator is not None}) ===")
    print(classification_report(d.label, pred, digits=3, zero_division=0))
    print(classes)
    print(confusion_matrix(d.label, pred, labels=classes))

if iso_bundle is not None:
    x_te = iso_bundle["scaler"].transform(iso_bundle["imputer"].transform(te[MODEL_FEATURES].to_numpy(dtype=float)))
    ood_preds = iso_bundle["detector"].predict(x_te) == -1
    print("\n=== Isolation Forest OOD rate on test ===")
    for lbl in classes:
        mask = te.label.astype(str).to_numpy() == lbl
        print(f"  {lbl}: {ood_preds[mask].mean():.3f} ({int(ood_preds[mask].sum())}/{int(mask.sum())})")

explainer = shap.TreeExplainer(model)

def explain(row):
    x = row[MODEL_FEATURES].to_frame().T.astype(float)
    proba = predictor.predict_proba(x)[0]
    k = int(np.argmax(proba))
    sv = explainer.shap_values(x)
    contrib = sv[k][0] if isinstance(sv, list) else sv[0, :, k]
    num = lambda v: None if pd.isna(v) else round(float(v), 3)
    return {
        "session_id": row.session_id,
        "ts": row.ts,
        "label": classes[k],
        "confidence": round(float(proba[k]), 4),
        "predict_proba": {c: round(float(p), 4) for c, p in zip(classes, proba)},
        "top_features": [
            {
                "feature": MODEL_FEATURES[i],
                "value": num(row[MODEL_FEATURES[i]]),
                "shap_impact": round(float(contrib[i]), 4),
            }
            for i in np.argsort(-np.abs(contrib))[:3]
        ],
    }

alerts = te[(te.label != "Normal") & (predictor.predict(te[MODEL_FEATURES]) == te.label)]
samples = [explain(g.iloc[0]) for _, g in alerts.groupby("label")]
artifact_path = Path(args.artifact)
artifact_path.parent.mkdir(parents=True, exist_ok=True)
joblib.dump(
    {
        "schema_version": 2,
        "model": model,
        "calibrator": calibrator,
        "isolation_forest": iso_bundle,
        "feature_columns": FEATURES,
        "model_feature_columns": MODEL_FEATURES,
        "classes": classes,
    },
    artifact_path,
)
print(f"\nDa luu workflow artifact: {artifact_path}")
if not args.joblib_only:
    Path("alerts_sample.json").write_text(json.dumps(samples, indent=2, ensure_ascii=False), encoding="utf-8")
    model.booster_.save_model("model_lgbm.txt")
    print("Da cap nhat model_lgbm.txt va alerts_sample.json")
