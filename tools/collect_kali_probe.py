from __future__ import annotations

import argparse
import csv
import math
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path


PROBE_COLUMNS = (
    "ts",
    "session_id",
    "label",
    "probe_rtt_ms",
    "probe_packet_loss_pct",
)
SEQUENCE_PATTERN = re.compile(r"\bicmp_seq=(\d+)\b")
RTT_PATTERN = re.compile(r"\btime=(\d+(?:\.\d+)?)\s*ms\b")
TRANSMITTED_PATTERN = re.compile(r"\b(\d+)\s+packets transmitted\b")


def probe_windows(
    output: str,
    start_time: datetime,
    session_id: str,
    label: str,
    duration_seconds: int,
    window_seconds: int,
    probes_per_window: int,
) -> list[dict[str, str | float]]:
    probe_count = duration_seconds * probes_per_window // window_seconds
    received: dict[int, float] = {}
    for line in output.splitlines():
        sequence_match = SEQUENCE_PATTERN.search(line)
        if sequence_match is None:
            continue
        sequence = int(sequence_match.group(1))
        rtt_match = RTT_PATTERN.search(line)
        if rtt_match is None:
            raise ValueError(f"Cannot parse RTT from ping reply: {line}")
        if sequence < 1 or sequence > probe_count:
            raise ValueError(f"Unexpected ping sequence number: {sequence}")
        if sequence in received:
            raise ValueError(f"Duplicate ping reply for sequence {sequence}.")
        received[sequence] = float(rtt_match.group(1))

    expected_match = TRANSMITTED_PATTERN.search(output)
    if expected_match is None or int(expected_match.group(1)) != probe_count:
        raise ValueError(
            f"ping did not report all {probe_count} transmitted probes."
        )

    windows = []
    for window_index in range(duration_seconds // window_seconds):
        first_sequence = window_index * probes_per_window + 1
        last_sequence = first_sequence + probes_per_window
        window_rtts = [
            received[sequence]
            for sequence in range(first_sequence, last_sequence)
            if sequence in received
        ]
        lost_count = probes_per_window - len(window_rtts)
        timestamp = start_time + timedelta(
            seconds=(window_index + 1) * window_seconds
        )
        windows.append(
            {
                "timestamp_utc": timestamp.isoformat(timespec="milliseconds").replace(
                    "+00:00", "Z"
                ),
                "session_id": session_id,
                "label": label,
                "rtt_ms": (
                    sum(window_rtts) / len(window_rtts) if window_rtts else math.nan
                ),
                "packet_loss_pct": 100 * lost_count / probes_per_window,
            }
        )
    return windows


def collect_probe(
    interface: str,
    target: str,
    session_id: str,
    label: str,
    output_path: str | Path,
    duration_seconds: int = 120,
    window_seconds: int = 1,
    probes_per_window: int = 5,
) -> int:
    if not interface.strip() or not target.strip():
        raise ValueError("interface and target must not be empty.")
    if not session_id.strip() or not label.strip():
        raise ValueError("session_id and label must not be empty.")
    if duration_seconds <= 0 or window_seconds <= 0 or probes_per_window <= 0:
        raise ValueError("duration, window and probes per window must be positive.")
    if duration_seconds % window_seconds:
        raise ValueError("duration_seconds must be divisible by window_seconds.")

    interval_seconds = window_seconds / probes_per_window
    probe_count = duration_seconds * probes_per_window // window_seconds
    command = [
        "ping",
        "-n",
        "-D",
        "-3",
        "-I",
        interface,
        "-i",
        f"{interval_seconds:.6g}",
        "-c",
        str(probe_count),
        "-W",
        str(max(1, window_seconds)),
        target,
    ]
    environment = os.environ.copy()
    environment["LC_ALL"] = "C"
    environment["LANG"] = "C"
    start_time = datetime.now(timezone.utc)
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=False,
            env=environment,
            text=True,
            timeout=duration_seconds + max(10, duration_seconds // 5),
        )
    except FileNotFoundError as error:
        raise RuntimeError("ping was not found; install iputils-ping on Kali.") from error
    except subprocess.TimeoutExpired as error:
        raise RuntimeError("ping exceeded the expected collection duration.") from error
    if result.returncode not in (0, 1):
        details = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"ping failed with exit code {result.returncode}: {details}")

    rows = probe_windows(
        result.stdout,
        start_time,
        session_id.strip(),
        label.strip(),
        duration_seconds,
        window_seconds,
        probes_per_window,
    )
    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=PROBE_COLUMNS)
        writer.writeheader()
        writer.writerows(
            {
                "ts": row["timestamp_utc"],
                "session_id": row["session_id"],
                "label": row["label"],
                "probe_rtt_ms": row["rtt_ms"],
                "probe_packet_loss_pct": row["packet_loss_pct"],
            }
            for row in rows
        )
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect one-second RTT and packet-loss windows from a Kali lab interface."
    )
    parser.add_argument("--interface", required=True, help="Kali lab interface, e.g. eth0.")
    parser.add_argument("--target", required=True, help="IP or hostname to probe.")
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--duration-seconds", type=int, default=120)
    parser.add_argument("--window-seconds", type=int, default=1)
    parser.add_argument("--probes-per-window", type=int, default=5)
    args = parser.parse_args()

    count = collect_probe(
        args.interface,
        args.target,
        args.session_id,
        args.label,
        args.output,
        duration_seconds=args.duration_seconds,
        window_seconds=args.window_seconds,
        probes_per_window=args.probes_per_window,
    )
    print(f"Wrote {count} RTT/packet-loss windows to {args.output}.")


if __name__ == "__main__":
    main()
