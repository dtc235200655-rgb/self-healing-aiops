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

PROBE_COLUMNS = {
    "timestamp_utc",
    "session_id",
    "label",
    "rtt_ms",
    "packet_loss_pct",
}
MERGED_PROBE_COLUMNS = {
    "ts",
    "session_id",
    "label",
    "probe_rtt_ms",
    "probe_packet_loss_pct",
}
LEGACY_CANONICAL_COLUMNS = [
    column
    for column in CANONICAL_TELEMETRY_COLUMNS
    if column not in {"rtt_ms", "packet_loss_pct"}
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
WINDOWS_RX_ONLY_COLUMNS = {
    "timestamp_utc",
    "session_id",
    "label",
    "bytes_received_total",
    "bytes_received_delta",
    "rx_bps",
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


def _load_probe_data(paths: list[str | Path]) -> pd.DataFrame | None:
    if not paths:
        return None

    frames = []
    for path in paths:
        source = Path(path)
        frame = pd.read_csv(source, encoding="utf-8-sig")
        if frame.empty:
            raise ValueError(f"{source.name}: probe CSV contains no samples.")
        source_columns = set(frame.columns)
        if source_columns == MERGED_PROBE_COLUMNS:
            frame = frame.rename(
                columns={
                    "ts": "timestamp_utc",
                    "probe_rtt_ms": "rtt_ms",
                    "probe_packet_loss_pct": "packet_loss_pct",
                }
            )
        elif source_columns != PROBE_COLUMNS:
            missing = PROBE_COLUMNS - source_columns
            extra = source_columns - (PROBE_COLUMNS | MERGED_PROBE_COLUMNS)
            details = []
            if missing:
                details.append("missing or unmapped columns")
            if extra:
                details.append(f"unmapped columns: {sorted(extra)}")
            raise ValueError(f"{source.name}: " + "; ".join(details))

        missing = PROBE_COLUMNS - set(frame.columns)
        extra = set(frame.columns) - PROBE_COLUMNS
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
        frame["timestamp_utc"] = timestamps
        for column in ("rtt_ms", "packet_loss_pct"):
            try:
                frame[column] = pd.to_numeric(frame[column], errors="raise")
            except (TypeError, ValueError) as error:
                raise ValueError(f"{source.name}: {column} must contain numeric values.") from error

        rtt_values = frame["rtt_ms"].dropna().to_numpy(dtype=float)
        if not np.isfinite(rtt_values).all() or (rtt_values < 0).any():
            raise ValueError(f"{source.name}: rtt_ms must be finite and non-negative.")
        loss_values = frame["packet_loss_pct"].to_numpy(dtype=float)
        if (
            frame["packet_loss_pct"].isna().any()
            or not np.isfinite(loss_values).all()
            or ((loss_values < 0) | (loss_values > 100)).any()
        ):
            raise ValueError(f"{source.name}: packet_loss_pct must be between 0 and 100.")
        frames.append(frame)

    probes = pd.concat(frames, ignore_index=True)
    duplicate_samples = probes.duplicated(["session_id", "timestamp_utc"], keep=False)
    if duplicate_samples.any():
        duplicates = probes.loc[
            duplicate_samples, ["session_id", "timestamp_utc"]
        ].to_dict("records")
        raise ValueError(f"Probe samples must be unique per session and timestamp: {duplicates}")
    return probes.sort_values(
        ["session_id", "timestamp_utc"], kind="stable"
    ).reset_index(drop=True)


def _median_interval_seconds(timestamps: pd.Series) -> float:
    parsed = pd.to_datetime(timestamps, utc=True)
    intervals = parsed.sort_values(kind="stable").diff().dt.total_seconds()
    positive_intervals = intervals[intervals > 0]
    if positive_intervals.empty:
        return 0.0
    return float(positive_intervals.median())


def _attach_probe_data(
    normalized: pd.DataFrame,
    source_session_ids: pd.Series,
    probe_data: pd.DataFrame | None,
    path: Path,
) -> None:
    if probe_data is None:
        return

    for session_id, indices in source_session_ids.groupby(
        source_session_ids, sort=False
    ).groups.items():
        session_probes = probe_data[probe_data["session_id"] == session_id]
        if session_probes.empty:
            continue
        labels = set(normalized.loc[indices, "label"].astype(str))
        probe_labels = set(session_probes["label"].astype(str))
        if labels != probe_labels:
            raise ValueError(
                f"{path.name}: probe label for session {session_id} does not match "
                "the telemetry capture."
            )

        source_rows = normalized.loc[indices, ["timestamp_utc"]].copy()
        source_rows["timestamp_utc"] = pd.to_datetime(
            source_rows["timestamp_utc"], utc=True
        )
        source_rows["_row_index"] = source_rows.index
        probe_rows = session_probes[
            ["timestamp_utc", "rtt_ms", "packet_loss_pct"]
        ].copy()
        source_interval = _median_interval_seconds(source_rows["timestamp_utc"])
        probe_interval = _median_interval_seconds(probe_rows["timestamp_utc"])
        tolerance_seconds = max(1.0, (source_interval + probe_interval) / 2)
        joined = pd.merge_asof(
            source_rows.sort_values("timestamp_utc", kind="stable"),
            probe_rows.sort_values("timestamp_utc", kind="stable"),
            on="timestamp_utc",
            direction="nearest",
            tolerance=pd.Timedelta(seconds=tolerance_seconds),
        )
        matched = joined["packet_loss_pct"].notna()
        row_indices = joined.loc[matched, "_row_index"].astype(int)
        normalized.loc[row_indices, ["rtt_ms", "packet_loss_pct"]] = joined.loc[
            matched, ["rtt_ms", "packet_loss_pct"]
        ].to_numpy()


def _load_existing(path: str | Path) -> pd.DataFrame:
    source = Path(path)
    frame = pd.read_csv(source, encoding="utf-8-sig")
    columns = set(frame.columns)
    if columns not in (
        set(LEGACY_CANONICAL_COLUMNS),
        set(CANONICAL_TELEMETRY_COLUMNS),
    ):
        missing = sorted(set(CANONICAL_TELEMETRY_COLUMNS) - columns)
        extra = sorted(columns - set(CANONICAL_TELEMETRY_COLUMNS))
        details = []
        if missing:
            details.append(f"missing columns: {missing}")
        if extra:
            details.append(f"unexpected columns: {extra}")
        raise ValueError(f"{source.name}: existing CSV does not match the common schema: " + "; ".join(details))

    if columns == set(LEGACY_CANONICAL_COLUMNS):
        frame["rtt_ms"] = np.nan
        frame["packet_loss_pct"] = np.nan
    return frame[CANONICAL_TELEMETRY_COLUMNS]


def normalize_source(
    path: str | Path,
    separate_captures: bool = False,
    probe_data: pd.DataFrame | None = None,
) -> pd.DataFrame:
    source = Path(path)
    vm_id = _vm_id(source)
    frame = pd.read_csv(source, encoding="utf-8-sig")
    source_columns = set(frame.columns)
    vm2_rx_only_schema = (
        vm_id == "VM2" and source_columns == WINDOWS_RX_ONLY_COLUMNS
    )
    if vm_id == "VM2":
        if source_columns not in (WINDOWS_COLUMNS, WINDOWS_RX_ONLY_COLUMNS):
            raise ValueError(
                f"{source.name}: expected the full VM2 schema or the supported "
                "RX-only schema; "
                f"found columns: {sorted(source_columns)}"
            )
    else:
        missing = LINUX_COLUMNS - source_columns
        extra = source_columns - LINUX_COLUMNS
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
    normalized["rtt_ms"] = np.nan
    normalized["packet_loss_pct"] = np.nan
    for column in (
        "rx_bytes_per_second",
        "rx_packets_per_second",
        "tx_bytes_per_second",
        "tx_packets_per_second",
    ):
        normalized[column] = np.nan

    source_counters: dict[str, tuple[str, pd.Series]] = {}
    if vm_id == "VM2":
        if vm2_rx_only_schema:
            source_counters = {
                "rx_bytes_per_second": (
                    "bytes_received_total",
                    _counter(frame, "bytes_received_total", source),
                )
            }
        else:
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

    _attach_probe_data(normalized, frame["session_id"], probe_data, source)
    result = normalized[CANONICAL_TELEMETRY_COLUMNS]
    result.attrs["counter_resets"] = counter_resets
    return result


def prepare_telemetry(
    input_paths: list[str | Path],
    output_path: str | Path,
    separate_captures: bool = False,
    probe_paths: list[str | Path] | None = None,
    existing_path: str | Path | None = None,
) -> dict[str, Any]:
    if not input_paths:
        raise ValueError("At least one input CSV is required.")
    sources = [Path(path).resolve() for path in input_paths]
    output = Path(output_path)
    protected_inputs = sources.copy()
    if existing_path is not None:
        protected_inputs.append(Path(existing_path).resolve())
    if output.resolve() in protected_inputs:
        raise ValueError("Output path must not overwrite an input CSV.")

    probe_data = _load_probe_data(probe_paths or [])
    source_session_ids = set()
    for source in sources:
        source_ids = pd.read_csv(source, usecols=["session_id"])["session_id"]
        source_session_ids.update(source_ids.astype("string").str.strip().dropna())
    if probe_data is not None:
        unused_probe_sessions = sorted(
            set(probe_data["session_id"].astype(str)) - source_session_ids
        )
        if unused_probe_sessions:
            raise ValueError(
                f"Probe data has no matching telemetry source sessions: {unused_probe_sessions}"
            )

    normalized_sources = [
        normalize_source(
            path,
            separate_captures=separate_captures,
            probe_data=probe_data,
        )
        for path in sources
    ]
    counter_resets = {
        source.name: normalized.attrs["counter_resets"]
        for source, normalized in zip(sources, normalized_sources)
    }
    combined_sources = normalized_sources
    if existing_path is not None:
        combined_sources = [_load_existing(existing_path), *combined_sources]
    combined = pd.concat(combined_sources, ignore_index=True)
    combined = combined.sort_values(
        ["timestamp_utc", "session_id", "vm_id"], kind="stable"
    ).reset_index(drop=True)
    output.parent.mkdir(parents=True, exist_ok=True)
    combined.to_csv(output, index=False, na_rep="")

    return {
        "output": str(output),
        "source_files": [path.name for path in sources],
        "existing_file": str(existing_path) if existing_path is not None else None,
        "probe_files": [Path(path).name for path in (probe_paths or [])],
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
    parser.add_argument(
        "--probe",
        action="append",
        help="Kali probe CSV; pass once per file to merge RTT and packet-loss samples.",
    )
    parser.add_argument(
        "--existing",
        help="Existing normalized CSV to retain when adding new captures.",
    )
    args = parser.parse_args()
    print(
        json.dumps(
            prepare_telemetry(
                args.input,
                args.output,
                separate_captures=args.separate_captures,
                probe_paths=args.probe,
                existing_path=args.existing,
            ),
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
