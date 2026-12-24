import math
import csv
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tools.collect_kali_probe import collect_probe, probe_windows


class KaliProbeCollectionTests(unittest.TestCase):
    def test_probe_windows_average_rtt_and_count_missing_sequences_as_loss(self) -> None:
        output = "\n".join(
            [
                "64 bytes from target: icmp_seq=1 ttl=64 time=2.0 ms",
                "64 bytes from target: icmp_seq=2 ttl=64 time=4.0 ms",
                "64 bytes from target: icmp_seq=4 ttl=64 time=8.0 ms",
                "64 bytes from target: icmp_seq=5 ttl=64 time=10.0 ms",
                "10 packets transmitted, 4 received, 60% packet loss",
            ]
        )

        rows = probe_windows(
            output,
            datetime(2026, 12, 22, tzinfo=timezone.utc),
            "isp_degradation_01",
            "ISP_Degradation",
            duration_seconds=2,
            window_seconds=1,
            probes_per_window=5,
        )

        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["rtt_ms"], 6)
        self.assertEqual(rows[0]["packet_loss_pct"], 20)
        self.assertTrue(math.isnan(rows[1]["rtt_ms"]))
        self.assertEqual(rows[1]["packet_loss_pct"], 100)

    @patch("tools.collect_kali_probe.subprocess.run")
    def test_collector_binds_ping_to_interface_and_writes_probe_csv(self, run_ping) -> None:
        replies = [
            f"64 bytes from target: icmp_seq={sequence} ttl=64 time={sequence}.0 ms"
            for sequence in range(1, 6)
        ]
        run_ping.return_value = SimpleNamespace(
            returncode=0,
            stdout="\n".join(replies + ["5 packets transmitted, 5 received, 0% packet loss"]),
            stderr="",
        )
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "probe.csv"

            count = collect_probe(
                "eth0",
                "192.168.10.10",
                "isp_degradation_01",
                "ISP_Degradation",
                output,
                duration_seconds=1,
            )

            command = run_ping.call_args.args[0]
            self.assertEqual(count, 1)
            self.assertEqual(command[command.index("-I") + 1], "eth0")
            self.assertEqual(command[-1], "192.168.10.10")
            self.assertEqual(command[command.index("-i") + 1], "0.2")
            self.assertTrue(output.is_file())
            with output.open(newline="", encoding="utf-8") as stream:
                reader = csv.DictReader(stream)
                self.assertEqual(
                    reader.fieldnames,
                    [
                        "ts",
                        "session_id",
                        "label",
                        "probe_rtt_ms",
                        "probe_packet_loss_pct",
                    ],
                )


if __name__ == "__main__":
    unittest.main()
