from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from self_healing_aiops.dataset import EXPECTED_LABELS


CANONICAL_COLUMNS = [
    "timestamp_utc",
    "session_id",
    "vm_id",
    "label",
    "cpu_pct",
    "load_1m",
    "memory_available_mib",
    "rx_bytes_counter",
    "rx_packets_counter",
    "tx_bytes_counter",
    "tx_packets_counter",
]

LINUX_COLUMNS = {
    "timestamp_utc",
    "session_id",
    "label",
    "rx_bytes",
    "rx_packets",
    "tx_bytes",
    "tx_packets",
    "load1",
    "mem_available_kb",
}
WINDOWS_COLUMNS = {
    "timestamp_utc",
    "session_id",
    "label",
    "cpu_pct",
    "available_memory_mb",
    "rx_bytes_total",
    "tx_bytes_total",
}


def _vm_id(path: Path) -> str:
    match = re.search(r"(?:^|_)vm([123])(?:_|$)", path.stem, re.IGNORECASE)
    if match is None:
        raise ValueError(f"Cannot determine VM1/VM2/VM3 from filename: {path.name}")
    return f"VM{match.group(1)}"


def _numeric(frame: pd.DataFrame, column: str, path: Path) -> pd.Series:
    try:
        values = pd.to_numeric(frame[column], errors="raise")
    except (TypeError, ValueError) as error:
        raise ValueError(f"{path.name}: {column} must contain numeric values.") from error
    if values.isna().any() or not np.isfinite(values.to_numpy(dtype=float)).all():
        raise ValueError(f"{path.name}: {column} contains missing or non-finite values.")
    return values


def _counter(frame: pd.DataFrame, column: str, path: Path) -> pd.Series:
    values = _numeric(frame, column, path)
    if (values < 0).any() or (values % 1 != 0).any():
        raise ValueError(f"{path.name}: {column} must contain non-negative integers.")
    return values.astype("int64")


def normalize_source(path: str | Path) -> pd.DataFrame:
    source = Path(path)
    vm_id = _vm_id(source)
    frame = pd.read_csv(source, encoding="utf-8-sig")
    expected_columns = WINDOWS_COLUMNS if vm_id == "VM2" else LINUX_COLUMNS
    missing = expected_columns - set(frame.columns)
    extra = set(frame.columns) - expected_columns
    if missing or extra:
        details = []
        if missing:
            details.append(f"missing columns: {sorted(missing)}")
        if extra:
            details.append(f"unmapped columns: {sorted(extra)}")
        raise ValueError(f"{source.name}: " + "; ".join(details))

    for column in ("session_id", "label"):
        frame[column] = frame[column].astype("string").str.strip()
    invalid_metadata = (
        frame["session_id"].isna()
        | frame["session_id"].eq("")
        | frame["label"].isna()
        | frame["label"].eq("")
    )
    if invalid_metadata.any():
        raise ValueError(f"{source.name}: session_id and label must not be empty.")
    unexpected_labels = sorted(set(frame["label"].astype(str)) - set(EXPECTED_LABELS))
    if unexpected_labels:
        raise ValueError(f"{source.name}: unsupported labels: {unexpected_labels}")

    timestamps = pd.to_datetime(frame["timestamp_utc"], utc=True, errors="coerce")
    if timestamps.isna().any():
        raise ValueError(f"{source.name}: timestamp_utc contains invalid timestamps.")

    normalized = pd.DataFrame(index=frame.index)
    normalized["timestamp_utc"] = timestamps.dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    normalized["session_id"] = frame["session_id"].astype(str)
    normalized["vm_id"] = vm_id
    normalized["label"] = frame["label"].astype(str)

    for column in ("cpu_pct", "load_1m", "memory_available_mib"):
        normalized[column] = np.nan
    for column in (
        "rx_bytes_counter",
        "rx_packets_counter",
        "tx_bytes_counter",
        "tx_packets_counter",
    ):
        normalized[column] = np.nan

    if vm_id == "VM2":
        cpu = _numeric(frame, "cpu_pct", source)
        if ((cpu < 0) | (cpu > 100)).any():
            raise ValueError(f"{source.name}: cpu_pct must be between 0 and 100.")
        normalized["cpu_pct"] = cpu
        memory = _numeric(frame, "available_memory_mb", source)
        if (memory < 0).any():
            raise ValueError(f"{source.name}: available_memory_mb cannot be negative.")
        normalized["memory_available_mib"] = memory
        normalized["rx_bytes_counter"] = _counter(frame, "rx_bytes_total", source)
        normalized["tx_bytes_counter"] = _counter(frame, "tx_bytes_total", source)
    else:
        load = _numeric(frame, "load1", source)
        if (load < 0).any():
            raise ValueError(f"{source.name}: load1 cannot be negative.")
        normalized["load_1m"] = load
        memory_kib = _numeric(frame, "mem_available_kb", source)
        if (memory_kib < 0).any():
            raise ValueError(f"{source.name}: mem_available_kb cannot be negative.")
        normalized["memory_available_mib"] = memory_kib / 1024
        for source_column, target_column in (
            ("rx_bytes", "rx_bytes_counter"),
            ("rx_packets", "rx_packets_counter"),
            ("tx_bytes", "tx_bytes_counter"),
            ("tx_packets", "tx_packets_counter"),
        ):
            normalized[target_column] = _counter(frame, source_column, source)

    return normalized[CANONICAL_COLUMNS]


def prepare_telemetry(
    input_paths: list[str | Path], output_path: str | Path
) -> dict[str, Any]:
    if not input_paths:
        raise ValueError("At least one input CSV is required.")
    sources = [Path(path).resolve() for path in input_paths]
    output = Path(output_path)
    if output.resolve() in sources:
        raise ValueError("Output path must not overwrite an input CSV.")

    combined = pd.concat(
        [normalize_source(path) for path in sources],
        ignore_index=True,
    )
    combined = combined.sort_values(
        ["timestamp_utc", "session_id", "vm_id"], kind="stable"
    ).reset_index(drop=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(output, index=False, na_rep="")

    return {
        "output": str(output),
        "source_files": [path.name for path in sources],
        "row_count": int(len(combined)),
        "sessions": int(combined["session_id"].nunique()),
        "rows_by_vm": {
            str(vm): int(count)
            for vm, count in combined["vm_id"].value_counts().sort_index().items()
        },
        "labels": {
            str(label): int(count)
            for label, count in combined["label"].value_counts().sort_index().items()
        },
        "memory_unit_assumption": "available_memory_mb is treated as MiB for VM2.",
        "network_values": "Raw counters are preserved; no rates or deltas are derived.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Normalize approved VM telemetry CSVs to the common schema."
    )
    parser.add_argument(
        "--input",
        action="append",
        required=True,
        help="Source CSV; pass once for each file.",
    )
    parser.add_argument("--output", default="data/labeled.csv")
    args = parser.parse_args()
    print(
        json.dumps(
            prepare_telemetry(args.input, args.output),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
