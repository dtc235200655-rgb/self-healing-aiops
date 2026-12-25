import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMClassifier

from self_healing_aiops.ml import (
    build_temporal_feature_row,
    build_temporal_features_df,
    load_model,
    predict_context,
    train_model,
)


class Agent1MLTests(unittest.TestCase):
    def test_temporal_df_and_live_row_match(self) -> None:
        base_features = ["f1", "f2"]
        rows = [
            {"session_id": "s1", "timestamp": "2026-01-01T00:00:00Z", "f1": 10.0, "f2": 100.0},
            {"session_id": "s1", "timestamp": "2026-01-01T00:00:01Z", "f1": 12.0, "f2": 104.0},
            {"session_id": "s1", "timestamp": "2026-01-01T00:00:02Z", "f1": 20.0, "f2": 120.0},
        ]
        df = pd.DataFrame(rows)
        expanded_df, model_features = build_temporal_features_df(df, base_features)

        prior_rows = [
            (pd.Timestamp(r["timestamp"]).to_pydatetime(), {"f1": r["f1"], "f2": r["f2"]})
            for r in rows[:2]
        ]
        live_row = build_temporal_feature_row(
            {"f1": 20.0, "f2": 120.0}, base_features, prior_rows
        )
        for col in model_features:
            self.assertAlmostEqual(float(expanded_df.loc[2, col]), float(live_row[col]), places=6)

    def test_train_model_produces_v2_artifact_with_iforest_and_calibration(self) -> None:
        rng = np.random.default_rng(42)
        records = []
        for s_idx in range(6):
            session_id = f"sess_{s_idx}"
            for t in range(15):
                is_attack = s_idx % 2 == 1 and t >= 5
                records.append(
                    {
                        "timestamp": f"2026-01-01T00:0{s_idx}:{t:02d}Z",
                        "session_id": session_id,
                        "label": "BruteForce_Scan" if is_attack else "Normal",
                        "f1": float(50.0 + rng.normal(0, 2)) if is_attack else float(5.0 + rng.normal(0, 0.5)),
                        "f2": float(20.0 + rng.normal(0, 1)) if is_attack else float(0.0),
                    }
                )
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "train.csv"
            art_path = Path(tmpdir) / "model.joblib"
            pd.DataFrame(records).to_csv(csv_path, index=False)
            metrics = train_model(csv_path, art_path, pilot=True)
            self.assertTrue(metrics["isolation_forest_enabled"])
            self.assertGreater(len(metrics["model_feature_columns"]), len(metrics["feature_columns"]))

            artifact = load_model(art_path)
            self.assertEqual(artifact["schema_version"], 2)

            ctx = predict_context(
                artifact,
                {"f1": 52.0, "f2": 21.0},
                "2026-01-01T00:05:10Z",
                [{"timestamp": "2026-01-01T00:05:09Z", "telemetry": {"f1": 5.0, "f2": 0.0}}],
            )
            self.assertIn("anomaly_score", ctx)
            self.assertIn("is_ood", ctx)
            self.assertIn("uncertainty", ctx)
            self.assertIn("entropy", ctx["uncertainty"])
            self.assertIn("margin", ctx["uncertainty"])
            self.assertEqual(len(ctx["top_features"]), 3)

    def test_legacy_v1_artifact_still_supported(self) -> None:
        x = pd.DataFrame(
            [{"f1": 1.0, "f2": 0.0}, {"f1": 2.0, "f2": 0.0}, {"f1": 20.0, "f2": 10.0}, {"f1": 22.0, "f2": 12.0}]
        )
        y = pd.Series(["Normal", "Normal", "BruteForce_Scan", "BruteForce_Scan"])
        model = LGBMClassifier(n_estimators=10, min_child_samples=1, random_state=42, verbosity=-1).fit(x, y)
        legacy_artifact = {"model": model, "feature_columns": ["f1", "f2"]}
        ctx = predict_context(legacy_artifact, {"f1": 21.0, "f2": 11.0}, "2026-01-01T00:00:05Z", [])
        self.assertIn(ctx["label"], {"Normal", "BruteForce_Scan"})
        self.assertNotIn("anomaly_score", ctx)
        self.assertIn("uncertainty", ctx)


if __name__ == "__main__":
    unittest.main()
