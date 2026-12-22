from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from self_healing_aiops.dataset import EXPECTED_LABELS
from self_healing_aiops.telemetry_schema import CANONICAL_TELEMETRY_COLUMNS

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


def _counter_rate(
    timestamps: pd.Series,
    session_ids: pd.Series,
    counters: pd.Series,
    path: Path,
    source_column: str,
) -> tuple[pd.Series, int]:
    rates = pd.Series(np.nan, index=counters.index, dtype="float64")
    reset_count = 0
    for _, indices in session_ids.groupby(session_ids, sort=False).groups.items():
        session_timestamps = timestamps.loc[indices]
        if session_timestamps.duplicated().any():
            raise ValueError(
                f"{path.name}: duplicate timestamps prevent deriving {source_column} rates."
            )
        elapsed_seconds = session_timestamps.diff().dt.total_seconds()
        delta = counters.loc[indices].diff()
        resets = delta < 0
        reset_count += int(resets.sum())
        valid_intervals = delta.ge(0) & elapsed_seconds.gt(0)
        rates.loc[indices] = delta.div(elapsed_seconds).where(valid_intervals)
    return rates, reset_count


def normalize_source(
    path: str | Path, separate_captures: bool = False
) -> pd.DataFrame:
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
    frame = frame.assign(_parsed_timestamp=timestamps).sort_values(
        ["session_id", "_parsed_timestamp"], kind="stable"
    ).reset_index(drop=True)
    timestamps = frame.pop("_parsed_timestamp")

    normalized = pd.DataFrame(index=frame.index)
    normalized["timestamp_utc"] = timestamps.dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    normalized["session_id"] = frame["session_id"].astype(str)
    if separate_captures:
        normalized["session_id"] = normalized["session_id"] + "_" + vm_id
    normalized["vm_id"] = vm_id
    normalized["label"] = frame["label"].astype(str)

    for column in ("cpu_pct", "load_1m", "memory_available_mib"):
        normalized[column] = np.nan
    for column in (
        "rx_bytes_per_second",
        "rx_packets_per_second",
        "tx_bytes_per_second",
        "tx_packets_per_second",
    ):
        normalized[column] = np.nan

    source_counters: dict[str, tuple[str, pd.Series]] = {}
    if vm_id == "VM2":
        cpu = _numeric(frame, "cpu_pct", source)
        if ((cpu < 0) | (cpu > 100)).any():
            raise ValueError(f"{source.name}: cpu_pct must be between 0 and 100.")
        normalized["cpu_pct"] = cpu
        memory = _numeric(frame, "available_memory_mb", source)
        if (memory < 0).any():
            raise ValueError(f"{source.name}: available_memory_mb cannot be negative.")
        normalized["memory_available_mib"] = memory
        source_counters = {
            "rx_bytes_per_second": (
                "rx_bytes_total",
                _counter(frame, "rx_bytes_total", source),
            ),
            "tx_bytes_per_second": (
                "tx_bytes_total",
                _counter(frame, "tx_bytes_total", source),
            ),
        }
    else:
        load = _numeric(frame, "load1", source)
        if (load < 0).any():
            raise ValueError(f"{source.name}: load1 cannot be negative.")
        normalized["load_1m"] = load
        memory_kib = _numeric(frame, "mem_available_kb", source)
        if (memory_kib < 0).any():
            raise ValueError(f"{source.name}: mem_available_kb cannot be negative.")
        normalized["memory_available_mib"] = memory_kib / 1024
        source_counters = {
            target_column: (source_column, _counter(frame, source_column, source))
            for source_column, target_column in (
                ("rx_bytes", "rx_bytes_per_second"),
                ("rx_packets", "rx_packets_per_second"),
                ("tx_bytes", "tx_bytes_per_second"),
                ("tx_packets", "tx_packets_per_second"),
            )
        }

    counter_resets: dict[str, int] = {}
    for target_column, (source_column, counter_values) in source_counters.items():
        rates, reset_count = _counter_rate(
            timestamps,
            normalized["session_id"],
            counter_values,
            source,
            source_column,
        )
        normalized[target_column] = rates
        counter_resets[source_column] = reset_count

    result = normalized[CANONICAL_TELEMETRY_COLUMNS]
    result.attrs["counter_resets"] = counter_resets
    return result


def prepare_telemetry(
    input_paths: list[str | Path],
    output_path: str | Path,
    separate_captures: bool = False,
) -> dict[str, Any]:
    if not input_paths:
        raise ValueError("At least one input CSV is required.")
    sources = [Path(path).resolve() for path in input_paths]
    output = Path(output_path)
    if output.resolve() in sources:
        raise ValueError("Output path must not overwrite an input CSV.")

    normalized_sources = [
        normalize_source(path, separate_captures=separate_captures)
        for path in sources
    ]
    counter_resets = {
        source.name: normalized.attrs["counter_resets"]
        for source, normalized in zip(sources, normalized_sources)
    }
    combined = pd.concat(normalized_sources, ignore_index=True)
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
        "memory_unit": "available_memory_mb is mapped to MiB for VM2.",
        "network_rates": "Counter deltas divided by elapsed seconds; first sample and reset intervals are missing.",
        "counter_resets": counter_resets,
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
    parser.add_argument(
        "--separate-captures",
        action="store_true",
        help="Give each input capture a distinct session ID, even if source IDs match.",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            prepare_telemetry(
                args.input,
                args.output,
                separate_captures=args.separate_captures,
            ),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
