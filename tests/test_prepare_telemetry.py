import csv
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from self_healing_aiops.telemetry_schema import CANONICAL_TELEMETRY_COLUMNS
from tools.prepare_telemetry import prepare_telemetry


class TelemetryPreparationTests(unittest.TestCase):
    def write_csv(self, path: Path, columns: list[str], row: dict[str, object]) -> None:
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerow(row)

    def test_prepare_normalizes_linux_and_windows_features(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            vm1 = root / "normal_01_vm1.csv"
            vm2 = root / "normal_01_vm2.csv"
            self.write_csv(
                vm1,
                [
                    "timestamp_utc",
                    "session_id",
                    "label",
                    "rx_bytes",
                    "rx_packets",
                    "tx_bytes",
                    "tx_packets",
                    "load1",
                    "mem_available_kb",
                ],
                {
                    "timestamp_utc": "2026-12-22T13:33:00Z",
                    "session_id": "normal_01",
                    "label": "Normal",
                    "rx_bytes": 9000,
                    "rx_packets": 86,
                    "tx_bytes": 2600,
                    "tx_packets": 33,
                    "load1": 0.25,
                    "mem_available_kb": 563200,
                },
            )
            self.write_csv(
                vm2,
                [
                    "timestamp_utc",
                    "session_id",
                    "label",
                    "cpu_pct",
                    "available_memory_mb",
                    "rx_bytes_total",
                    "tx_bytes_total",
                ],
                {
                    "timestamp_utc": "2026-12-22T13:33:00.500Z",
                    "session_id": "normal_01",
                    "label": "Normal",
                    "cpu_pct": 12.5,
                    "available_memory_mb": 700,
                    "rx_bytes_total": 4000,
                    "tx_bytes_total": 5000,
                },
            )

            output = root / "labeled.csv"
            summary = prepare_telemetry([vm1, vm2], output)
            result = pd.read_csv(output)

            self.assertEqual(list(result.columns), CANONICAL_TELEMETRY_COLUMNS)
            self.assertEqual(summary["row_count"], 2)
            self.assertEqual(set(result["session_id"]), {"normal_01"})
            self.assertEqual(set(result["vm_id"]), {"VM1", "VM2"})
            vm1_row = result[result["vm_id"] == "VM1"].iloc[0]
            vm2_row = result[result["vm_id"] == "VM2"].iloc[0]
            self.assertEqual(vm1_row["memory_available_mib"], 550)
            self.assertEqual(vm1_row["cpu_pct"] if pd.notna(vm1_row["cpu_pct"]) else None, None)
            self.assertEqual(vm2_row["memory_available_mib"], 700)
            self.assertTrue(pd.isna(vm2_row["rx_packets_counter"]))

    def test_prepare_rejects_unmapped_source_columns(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "normal_01_vm1.csv"
            self.write_csv(
                source,
                [
                    "timestamp_utc",
                    "session_id",
                    "label",
                    "rx_bytes",
                    "rx_packets",
                    "tx_bytes",
                    "tx_packets",
                    "load1",
                    "mem_available_kb",
                    "unmapped_metric",
                ],
                {
                    "timestamp_utc": "2026-12-22T13:33:00Z",
                    "session_id": "normal_01",
                    "label": "Normal",
                    "rx_bytes": 1,
                    "rx_packets": 1,
                    "tx_bytes": 1,
                    "tx_packets": 1,
                    "load1": 0,
                    "mem_available_kb": 1024,
                    "unmapped_metric": 1,
                },
            )
            with self.assertRaisesRegex(ValueError, "unmapped columns"):
                prepare_telemetry([source], root / "labeled.csv")


if __name__ == "__main__":
    unittest.main()
