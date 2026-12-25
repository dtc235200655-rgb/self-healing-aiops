import tempfile
import unittest
from pathlib import Path

import pandas as pd

from self_healing_aiops.dataset import EXPECTED_LABELS
from self_healing_aiops.telemetry_schema import CANONICAL_TELEMETRY_COLUMNS
from tools.validate_collection import validate_collection


class CollectionValidationTests(unittest.TestCase):
    def write_ready_dataset(self, path: Path) -> None:
        rows = []
        for session_index in range(16):
            label = EXPECTED_LABELS[session_index % len(EXPECTED_LABELS)]
            start = pd.Timestamp("2026-01-01T00:00:00Z") + pd.Timedelta(
                days=session_index
            )
            for vm_id in ("VM1", "VM2", "VM3"):
                for sample_index in range(120):
                    row = {column: None for column in CANONICAL_TELEMETRY_COLUMNS}
                    row.update(
                        {
                            "timestamp_utc": start
                            + pd.Timedelta(seconds=sample_index),
                            "session_id": f"run-{session_index:02d}",
                            "vm_id": vm_id,
                            "label": label,
                            "memory_available_mib": 700,
                            "rtt_ms": 12.5,
                            "packet_loss_pct": 0,
                        }
                    )
                    rows.append(row)
        pd.DataFrame(rows, columns=CANONICAL_TELEMETRY_COLUMNS).to_csv(path, index=False)

    def test_collection_gate_accepts_balanced_sessions_and_samples(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "labeled.csv"
            self.write_ready_dataset(path)
            report = validate_collection(path)
            self.assertTrue(report["ready"], report["issues"])
            self.assertEqual(report["session_count"], 16)
            self.assertEqual(report["sessions_by_label"], {
                label: 4 for label in EXPECTED_LABELS
            })
            self.assertEqual(report["requirements"]["minimum_probe_coverage"], 0.8)
            self.assertEqual(
                set(report["split_coverage"]),
                {"train", "validation", "test"},
            )
            self.assertEqual(
                set(report["split_coverage"]["train"]),
                set(EXPECTED_LABELS),
            )
            self.assertEqual(
                set(report["split_coverage"]["validation"]),
                set(EXPECTED_LABELS),
            )
            self.assertEqual(
                set(report["split_coverage"]["test"]),
                set(EXPECTED_LABELS),
            )

    def test_collection_gate_rejects_insufficient_realistic_capture(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "labeled.csv"
            rows = []
            for vm_id in ("VM1", "VM2", "VM3"):
                for sample_index in range(120):
                    rows.append(
                        {
                            "timestamp_utc": pd.Timestamp(
                                "2026-12-22T13:33:00Z"
                            )
                            + pd.Timedelta(seconds=sample_index),
                            "session_id": "normal_01",
                            "vm_id": vm_id,
                            "label": "Normal",
                            "memory_available_mib": 700,
                        }
                    )
            pd.DataFrame(rows, columns=CANONICAL_TELEMETRY_COLUMNS).to_csv(path, index=False)
            report = validate_collection(path)
            self.assertFalse(report["ready"])
            self.assertTrue(
                any("BruteForce_Scan has 0 sessions" in issue for issue in report["issues"])
            )
            self.assertTrue(
                any("at least 4 are needed" in issue for issue in report["issues"])
            )

    def test_collection_gate_rejects_missing_canonical_columns(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "incomplete.csv"
            pd.DataFrame(
                [{"timestamp_utc": "2026-12-22T13:33:00Z", "label": "Normal"}]
            ).to_csv(path, index=False)
            with self.assertRaisesRegex(ValueError, "missing columns"):
                validate_collection(path)

    def test_collection_gate_accepts_exact_minimum_probe_coverage(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "labeled.csv"
            self.write_ready_dataset(path)
            frame = pd.read_csv(path)
            vm1_indices = frame.index[
                (frame["session_id"] == "run-00") & (frame["vm_id"] == "VM1")
            ]
            frame.loc[list(vm1_indices[:24]), "packet_loss_pct"] = None
            frame.to_csv(path, index=False)

            report = validate_collection(path)

            self.assertTrue(report["ready"], report["issues"])

    def test_collection_gate_rejects_probe_coverage_below_minimum(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "labeled.csv"
            self.write_ready_dataset(path)
            frame = pd.read_csv(path)
            vm1_indices = frame.index[
                (frame["session_id"] == "run-00") & (frame["vm_id"] == "VM1")
            ]
            frame.loc[list(vm1_indices[:25]), "packet_loss_pct"] = None
            frame.to_csv(path, index=False)

            report = validate_collection(path)

            self.assertFalse(report["ready"])
            self.assertTrue(
                any(
                    "95/120 matched probe samples; requires at least 96 (80%)"
                    in issue
                    for issue in report["issues"]
                )
            )


if __name__ == "__main__":
    unittest.main()
