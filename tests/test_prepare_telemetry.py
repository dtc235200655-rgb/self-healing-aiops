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

    def test_vm2_rx_only_export_maps_counter_and_leaves_uncollected_metrics_missing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "bw_BW_007_VM2.csv"
            self.write_csv(
                source,
                [
                    "timestamp_utc",
                    "session_id",
                    "label",
                    "bytes_received_total",
                    "bytes_received_delta",
                    "rx_bps",
                ],
                [
                    {
                        "timestamp_utc": "2026-12-23T16:12:14Z",
                        "session_id": "BW_007",
                        "label": "Bandwidth_Hog",
                        "bytes_received_total": 1000,
                        "bytes_received_delta": 0,
                        "rx_bps": 0,
                    },
                    {
                        "timestamp_utc": "2026-12-23T16:12:15Z",
                        "session_id": "BW_007",
                        "label": "Bandwidth_Hog",
                        "bytes_received_total": 1200,
                        "bytes_received_delta": 200,
                        "rx_bps": 1600,
                    },
                ],
            )

            output = root / "labeled.csv"
            prepare_telemetry([source], output)
            result = pd.read_csv(output)

            self.assertEqual(result["vm_id"].tolist(), ["VM2", "VM2"])
            self.assertTrue(result["cpu_pct"].isna().all())
            self.assertTrue(result["memory_available_mib"].isna().all())
            self.assertTrue(pd.isna(result.loc[0, "rx_bytes_per_second"]))
            self.assertEqual(result.loc[1, "rx_bytes_per_second"], 200)
            self.assertTrue(result["tx_bytes_per_second"].isna().all())

    def test_probe_features_are_joined_by_session_and_nearest_timestamp(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "isp_degradation_01_vm1.csv"
            source_columns = [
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
            self.write_csv(
                source,
                source_columns,
                [
                    {
                        "timestamp_utc": "2026-12-22T13:33:01Z",
                        "session_id": "isp_degradation_01",
                        "label": "ISP_Degradation",
                        "rx_bytes": 100,
                        "rx_packets": 10,
                        "tx_bytes": 100,
                        "tx_packets": 10,
                        "load1": 0,
                        "mem_available_kb": 1024,
                    },
                    {
                        "timestamp_utc": "2026-12-22T13:33:02Z",
                        "session_id": "isp_degradation_01",
                        "label": "ISP_Degradation",
                        "rx_bytes": 110,
                        "rx_packets": 11,
                        "tx_bytes": 110,
                        "tx_packets": 11,
                        "load1": 0,
                        "mem_available_kb": 1024,
                    },
                ],
            )
            probe = root / "isp_degradation_01_probe.csv"
            self.write_csv(
                probe,
                [
                    "ts",
                    "session_id",
                    "label",
                    "probe_rtt_ms",
                    "probe_packet_loss_pct",
                ],
                [
                    {
                        "ts": "2026-12-22T13:33:00.500Z",
                        "session_id": "isp_degradation_01",
                        "label": "ISP_Degradation",
                        "probe_rtt_ms": 12.5,
                        "probe_packet_loss_pct": 20,
                    },
                    {
                        "ts": "2026-12-22T13:33:01.500Z",
                        "session_id": "isp_degradation_01",
                        "label": "ISP_Degradation",
                        "probe_rtt_ms": 35,
                        "probe_packet_loss_pct": 40,
                    },
                ],
            )

            output = root / "labeled.csv"
            prepare_telemetry([source], output, probe_paths=[probe])
            result = pd.read_csv(output)

            self.assertEqual(result["rtt_ms"].tolist(), [12.5, 35])
            self.assertEqual(result["packet_loss_pct"].tolist(), [20, 40])

    def test_existing_legacy_dataset_is_preserved_with_new_features_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "isp_degradation_01_vm1.csv"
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
                ],
                {
                    "timestamp_utc": "2026-12-22T13:33:00Z",
                    "session_id": "isp_degradation_01",
                    "label": "ISP_Degradation",
                    "rx_bytes": 1,
                    "rx_packets": 1,
                    "tx_bytes": 1,
                    "tx_packets": 1,
                    "load1": 0,
                    "mem_available_kb": 1024,
                },
            )
            existing = root / "existing.csv"
            pd.DataFrame(
                [
                    {
                        column: (
                            "2026-12-22T13:32:00Z"
                            if column == "timestamp_utc"
                            else "normal_02_VM1"
                            if column == "session_id"
                            else "VM1"
                            if column == "vm_id"
                            else "Normal"
                            if column == "label"
                            else 1
                            if column == "memory_available_mib"
                            else None
                        )
                        for column in CANONICAL_TELEMETRY_COLUMNS
                        if column not in {"rtt_ms", "packet_loss_pct"}
                    }
                ]
            ).to_csv(existing, index=False)

            output = root / "combined.csv"
            prepare_telemetry([source], output, existing_path=existing)
            result = pd.read_csv(output)
            previous_rows = result[result["session_id"] == "normal_02_VM1"]

            self.assertEqual(len(previous_rows), 1)
            self.assertTrue(previous_rows["rtt_ms"].isna().all())
            self.assertTrue(previous_rows["packet_loss_pct"].isna().all())
            self.assertIn("isp_degradation_01", set(result["session_id"]))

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
