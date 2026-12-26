"""Collect fresh 4-class Train/Val/Test sessions over the live VM1-routed topology.

Saves CSVs under data/raw/vm1_routed/ so the original non-VM1 dataset remains untouched.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
COLLECTOR = PROJECT_ROOT / "tools/thu_du_lieu_live.py"
OUT_DIR = PROJECT_ROOT / "data/raw/vm1_routed"

SESSIONS: list[tuple[str, str, list[str]]] = [
    # Train split (4 classes)
    ("VM1_NM_001", "normal", ["--rate", "3M"]),
    ("VM1_ISP_001", "isp", ["--delay", "80", "--loss", "3"]),
    ("VM1_BF_001", "brute", ["--brute-sleep", "0.3"]),
    ("VM1_BW_001", "bw", ["--rate", "20M"]),
    # Validation split (4 classes, varied intensities)
    ("VM1_NM_002", "normal", ["--rate", "1M"]),
    ("VM1_ISP_002", "isp", ["--delay", "45", "--loss", "1"]),
    ("VM1_BF_002", "brute", ["--brute-sleep", "0.5"]),
    ("VM1_BW_002", "bw", ["--rate", "30M"]),
    # Independent Test split (4 classes, varied intensities)
    ("VM1_NM_003", "normal", ["--rate", "5M"]),
    ("VM1_ISP_003", "isp", ["--delay", "150", "--loss", "5"]),
    ("VM1_BF_003", "brute", ["--brute-sleep", "0.2"]),
    ("VM1_BW_003", "bw", ["--rate", "40M"]),
]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for idx, (session, scenario, extra) in enumerate(SESSIONS, 1):
        csv_target = OUT_DIR / f"{session}.csv"
        if csv_target.is_file():
            print(f"[{idx}/{len(SESSIONS)}] Đã có {csv_target.name}, bỏ qua.", flush=True)
            continue
        cmd = [
            sys.executable,
            str(COLLECTOR),
            session,
            scenario,
            "--before",
            "12",
            "--load",
            "28",
            "--after",
            "10",
            "--save-all",
        ] + extra
        print(f"\n[{idx}/{len(SESSIONS)}] Thu phiên {session} ({scenario} {' '.join(extra)})...", flush=True)
        res = subprocess.run(cmd, cwd=OUT_DIR)
        if res.returncode != 0:
            raise SystemExit(f"Thu phiên {session} thất bại (exit {res.returncode}).")
    print(f"\nHoàn tất thu 12 phiên VM1-routed tại: {OUT_DIR}")


if __name__ == "__main__":
    main()
