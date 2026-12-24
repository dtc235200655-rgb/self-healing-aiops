import csv
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from self_healing_aiops.dataset import split_sessions, validate_dataset
from self_healing_aiops.ml import train_model


class DatasetValidationTests(unittest.TestCase):
    def write_csv(self, path: Path, session_count: int) -> None:
        labels = [
            "Normal",
            "ISP_Degradation",
            "Bandwidth_Hog",
            "BruteForce_Scan",
        ]
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(
                stream,
                fieldnames=["timestamp", "session_id", "label", "cpu_percent"],
            )
            writer.writeheader()
            for session_index in range(session_count):
                writer.writerow(
                    {
                        "timestamp": f"2026-01-{session_index + 1:02d}T00:00:00Z",
                        "session_id": f"session-{session_index}",
                        "label": labels[session_index % len(labels)],
                        "cpu_percent": session_index * 10,
                    }
                )

    def test_validation_reports_class_counts_and_session_splits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.csv"
            self.write_csv(path, 16)
            report = validate_dataset(path)
            self.assertTrue(report["trainable"])
            self.assertEqual(report["usable_rows"], 16)
            self.assertEqual(report["session_count"], 16)
            self.assertEqual(
                set(report["class_counts"]),
                {"Normal", "ISP_Degradation", "Bandwidth_Hog", "BruteForce_Scan"},
            )
            for split in report["split_counts"].values():
                self.assertEqual(
                    set(split["samples_by_class"]),
                    {"Normal", "ISP_Degradation", "Bandwidth_Hog", "BruteForce_Scan"},
                )
            self.assertEqual(
                sum(
                    split["session_count"]
                    for split in report["split_counts"].values()
                ),
                16,
            )

    def test_validation_blocks_too_few_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.csv"
            self.write_csv(path, 3)
            report = validate_dataset(path)
            self.assertFalse(report["trainable"])
            self.assertEqual(report["split_counts"], {})
            self.assertTrue(
                any("4 distinct sessions" in item for item in report["warnings"])
            )

    def test_numeric_metadata_ids_are_not_selected_as_features(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.csv"
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=[
                        "timestamp",
                        "session_id",
                        "label",
                        "cpu_percent",
                        "vm_id",
                        "scenario_id",
                        "event_code",
                    ],
                )
                writer.writeheader()
                writer.writerow(
                    {
                        "timestamp": "2026-01-01T00:00:00Z",
                        "session_id": "session-1",
                        "label": "Normal",
                        "cpu_percent": 12.5,
                        "vm_id": 2,
                        "scenario_id": 101,
                        "event_code": 4625,
                    }
                )

            report = validate_dataset(path)

            self.assertEqual(report["feature_columns"], ["cpu_percent"])
            self.assertEqual(
                report["metadata_columns_excluded"],
                ["event_code", "scenario_id", "vm_id"],
            )

    def test_split_keeps_sessions_disjoint(self) -> None:
        frame = pd.DataFrame(
            {
                "session_id": ["a", "a", "b", "b", "c", "c", "d", "d"],
                "label": ["Normal"] * 8,
                "timestamp": pd.to_datetime(
                    [
                        "2026-01-01T00:00:00Z",
                        "2026-01-01T00:00:01Z",
                        "2026-01-02T00:00:00Z",
                        "2026-01-02T00:00:01Z",
                        "2026-01-03T00:00:00Z",
                        "2026-01-03T00:00:01Z",
                        "2026-01-04T00:00:00Z",
                        "2026-01-04T00:00:01Z",
                    ],
                    utc=True,
                ),
            }
        )
        train, validation, test = split_sessions(frame, "session_id", "timestamp")
        self.assertFalse(train & validation)
        self.assertFalse(train & test)
        self.assertFalse(validation & test)
        self.assertEqual((len(train), len(validation), len(test)), (2, 1, 1))

    def test_split_keeps_mixed_normal_attack_sessions_together(self) -> None:
        labels = [
            "Normal",
            "ISP_Degradation",
            "Bandwidth_Hog",
            "BruteForce_Scan",
        ]
        rows = []
        for label in labels:
            for session_index in range(3):
                session_id = f"{label}-{session_index}"
                start = pd.Timestamp("2026-01-01T00:00:00Z") + pd.Timedelta(
                    days=session_index
                )
                session_labels = (
                    ["Normal"] if label == "Normal" else ["Normal", label]
                )
                for sample_index, sample_label in enumerate(session_labels):
                    rows.append(
                        {
                            "session_id": session_id,
                            "label": sample_label,
                            "timestamp": start + pd.Timedelta(seconds=sample_index),
                        }
                    )

        frame = pd.DataFrame(rows)
        train, validation, test = split_sessions(frame, "session_id", "timestamp")
        splits = (train, validation, test)

        self.assertFalse(train & validation)
        self.assertFalse(train & test)
        self.assertFalse(validation & test)
        for sessions in splits:
            split_frame = frame[frame["session_id"].isin(sessions)]
            self.assertEqual(set(split_frame["label"]), set(labels))
            for label in labels:
                self.assertEqual(
                    sum(session.startswith(label) for session in sessions),
                    1,
                )

    def test_split_rejects_sessions_with_multiple_attack_labels(self) -> None:
        frame = pd.DataFrame(
            {
                "session_id": ["mixed"] * 3 + ["normal-1", "normal-2", "normal-3"],
                "label": [
                    "Normal",
                    "Bandwidth_Hog",
                    "BruteForce_Scan",
                    "Normal",
                    "Normal",
                    "Normal",
                ],
                "timestamp": pd.date_range(
                    "2026-01-01T00:00:00Z", periods=6, freq="s"
                ),
            }
        )

        with self.assertRaisesRegex(ValueError, "at most one attack label"):
            split_sessions(frame, "session_id", "timestamp")

    def test_training_rejects_dataset_without_two_training_labels(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "normal-only.csv"
            artifact = Path(directory) / "model.joblib"
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=["timestamp", "session_id", "label", "cpu_percent"],
                )
                writer.writeheader()
                for session_index in range(4):
                    writer.writerow(
                        {
                            "timestamp": f"2026-01-{session_index + 1:02d}T00:00:00Z",
                            "session_id": f"normal-{session_index}",
                            "label": "Normal",
                            "cpu_percent": session_index * 10,
                        }
                    )

            with self.assertRaisesRegex(
                ValueError,
                "Dataset is not trainable",
            ):
                train_model(path, artifact)

            self.assertFalse(artifact.exists())

    def test_pilot_training_saves_only_labels_seen_in_training_sessions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "pilot.csv"
            artifact = Path(directory) / "pilot.joblib"
            rows = [
                ("normal-1", "Normal", 10),
                ("isp-1", "ISP_Degradation", 80),
                ("normal-2", "Normal", 12),
                ("bandwidth-1", "Bandwidth_Hog", 95),
                ("normal-3", "Normal", 11),
                ("isp-2", "ISP_Degradation", 75),
            ]
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(
                    stream,
                    fieldnames=["timestamp", "session_id", "label", "cpu_percent"],
                )
                writer.writeheader()
                for session_index, (session_id, label, cpu) in enumerate(rows):
                    writer.writerow(
                        {
                            "timestamp": f"2026-01-{session_index + 1:02d}T00:00:00Z",
                            "session_id": session_id,
                            "label": label,
                            "cpu_percent": cpu,
                        }
                    )

            metrics = train_model(path, artifact, pilot=True)

            self.assertTrue(artifact.exists())
            self.assertEqual(metrics["training_mode"], "pilot")
            self.assertEqual(
                set(metrics["class_labels"]),
                {"Normal", "ISP_Degradation", "Bandwidth_Hog"},
            )
            self.assertEqual(metrics["missing_expected_labels"], ["BruteForce_Scan"])
            self.assertEqual(
                metrics["training_labels_without_test_samples"],
                ["Bandwidth_Hog"],
            )
            self.assertEqual(
                set(metrics["evaluation_labels"]),
                {"Normal", "ISP_Degradation", "Bandwidth_Hog"},
            )
            self.assertEqual(metrics["macro_f1_labels"], metrics["test_labels"])
            self.assertNotIn("Bandwidth_Hog", metrics["per_class"])
            self.assertAlmostEqual(
                metrics["macro_f1"],
                metrics["per_class"]["macro avg"]["f1-score"],
            )
            self.assertEqual(
                sum(sum(row) for row in metrics["confusion_matrix"]),
                metrics["test_sample_count"],
            )


if __name__ == "__main__":
    unittest.main()
