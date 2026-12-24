import csv
import tempfile
import unittest
from pathlib import Path

import pandas as pd

from tools.prepare_lab_sessions import (
    FEATURE_COLUMNS,
    SOURCE_COLUMNS,
    prepare_lab_sessions,
)


class LabSessionPreparationTests(unittest.TestCase):
    def write_session(
        self,
        path: Path,
        session_id: str,
        scenario: str,
        labels: list[str],
    ) -> None:
        columns = sorted(SOURCE_COLUMNS)
        rows = []
        for index, label in enumerate(labels):
            row = {column: "" for column in columns}
            row.update(
                {
                    "ts": f"2026-12-24T12:00:{index:02d}+00:00",
                    "session_id": session_id,
                    "label": label,
                    "scenario": scenario,
                }
            )
            for column in SOURCE_COLUMNS - {"ts", "session_id", "label", "scenario"}:
                row[column] = "1024"
            rows.append(row)
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=columns)
            writer.writeheader()
            writer.writerows(rows)

    def test_normalizes_grouped_session_and_memory_units(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "BF_001.csv"
            output = root / "pilot.csv"
            self.write_session(
                source,
                "BF_001",
                "brute",
                ["Normal", "BruteForce_Scan", "Normal"],
            )

            summary = prepare_lab_sessions([source], output)
            frame = pd.read_csv(output)

            self.assertEqual(summary["row_count"], 3)
            self.assertEqual(summary["session_count"], 1)
            self.assertEqual(list(frame.columns), [
                "timestamp_utc",
                "session_id",
                "label",
                *FEATURE_COLUMNS,
            ])
            self.assertEqual(set(frame["session_id"]), {"BF_001"})
            self.assertEqual(
                list(frame["label"]),
                ["Normal", "BruteForce_Scan", "Normal"],
            )
            self.assertEqual(frame.loc[0, "vm1_memory_available_mib"], 1)
            self.assertEqual(frame.loc[0, "vm2_memory_available_mib"], 1024)

    def test_rejects_attack_label_in_wrong_scenario(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "BF_001.csv"
            self.write_session(source, "BF_001", "brute", ["Normal", "Bandwidth_Hog"])

            with self.assertRaisesRegex(ValueError, "inconsistent with scenario"):
                prepare_lab_sessions([source], root / "pilot.csv")


if __name__ == "__main__":
    unittest.main()
