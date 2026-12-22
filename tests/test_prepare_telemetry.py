import csv
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from self_healing_aiops.telemetry_schema import CANONICAL_TELEMETRY_COLUMNS
from tools.prepare_telemetry import prepare_telemetry


class TelemetryPreparationTests(unittest.TestCase):
    def write_csv(
        self,
        path: Path,
        columns: list[str],
        rows: dict[str, object] | list[dict[str, object]],
    ) -> None:
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            if isinstance(rows, dict):
                writer.writerow(rows)
            else:
                writer.writerows(rows)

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
                [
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
                    {
                        "timestamp_utc": "2026-12-22T13:33:02Z",
                        "session_id": "normal_01",
                        "label": "Normal",
                        "rx_bytes": 9008,
                        "rx_packets": 88,
                        "tx_bytes": 2606,
                        "tx_packets": 35,
                        "load1": 0.5,
                        "mem_available_kb": 562176,
                    },
                ],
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
                [
                    {
                        "timestamp_utc": "2026-12-22T13:33:00.500Z",
                        "session_id": "normal_01",
                        "label": "Normal",
                        "cpu_pct": 12.5,
                        "available_memory_mb": 700,
                        "rx_bytes_total": 4000,
                        "tx_bytes_total": 5000,
                    },
                    {
                        "timestamp_utc": "2026-12-22T13:33:02.500Z",
                        "session_id": "normal_01",
                        "label": "Normal",
                        "cpu_pct": 25,
                        "available_memory_mb": 680,
                        "rx_bytes_total": 4040,
                        "tx_bytes_total": 5010,
                    },
                ],
            )

            output = root / "labeled.csv"
            summary = prepare_telemetry(
                [vm1, vm2], output, separate_captures=True
            )
            result = pd.read_csv(output)

            self.assertEqual(list(result.columns), CANONICAL_TELEMETRY_COLUMNS)
            self.assertEqual(summary["row_count"], 4)
            self.assertEqual(set(result["session_id"]), {"normal_01_VM1", "normal_01_VM2"})
            self.assertEqual(set(result["vm_id"]), {"VM1", "VM2"})
            vm1_rows = result[result["vm_id"] == "VM1"].reset_index(drop=True)
            vm2_rows = result[result["vm_id"] == "VM2"].reset_index(drop=True)
            self.assertEqual(vm1_rows.loc[0, "memory_available_mib"], 550)
            self.assertTrue(pd.isna(vm1_rows.loc[0, "rx_bytes_per_second"]))
            self.assertEqual(vm1_rows.loc[1, "rx_bytes_per_second"], 4)
            self.assertEqual(vm1_rows.loc[1, "rx_packets_per_second"], 1)
            self.assertEqual(vm1_rows.loc[1, "tx_bytes_per_second"], 3)
            self.assertEqual(vm2_rows.loc[1, "memory_available_mib"], 680)
            self.assertEqual(vm2_rows.loc[1, "rx_bytes_per_second"], 20)
            self.assertTrue(pd.isna(vm2_rows.loc[1, "rx_packets_per_second"]))
            self.assertEqual(
                summary["counter_resets"]["normal_01_vm1.csv"]["rx_bytes"], 0
            )

    def test_counter_reset_makes_only_reset_interval_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "normal_01_vm1.csv"
            columns = [
                "timestamp_utc",
                "session_id",
                "label",
                "rx_bytes",
                "rx_packets",
                "tx_bytes",
                "tx_packets",
                "load1",
                "mem_available_kb",
            ]
            rows = []
            for second, rx_bytes in enumerate((100, 90, 100)):
                rows.append(
                    {
                        "timestamp_utc": f"2026-12-22T13:33:0{second}Z",
                        "session_id": "normal_01",
                        "label": "Normal",
                        "rx_bytes": rx_bytes,
                        "rx_packets": 1,
                        "tx_bytes": 10,
                        "tx_packets": 1,
                        "load1": 0,
                        "mem_available_kb": 1024,
                    }
                )
            self.write_csv(source, columns, rows)

            output = root / "labeled.csv"
            summary = prepare_telemetry([source], output)
            result = pd.read_csv(output)

            self.assertTrue(pd.isna(result.loc[1, "rx_bytes_per_second"]))
            self.assertEqual(result.loc[2, "rx_bytes_per_second"], 10)
            self.assertEqual(
                summary["counter_resets"]["normal_01_vm1.csv"]["rx_bytes"], 1
            )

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
