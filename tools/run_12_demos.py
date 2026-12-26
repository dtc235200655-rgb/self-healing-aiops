"""Automate the 6-case x 2-turn (12-run) end-to-end demo plan from the proposal.

Cases:
  - 2 Normal intensities (1M, 5M) x 2 turns = 4 runs
  - 2 ISP_Degradation levels (50ms/1%, 150ms/5%) x 2 turns = 4 runs
  - 2 BruteForce_Scan rates (brute-sleep 0.5, 0.2) x 2 turns = 4 runs

Usage:
    python tools/run_12_demos.py --prefix DEMO12
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]

CASES: list[tuple[str, str, str, list[str]]] = [
    ("NM_LOW", "normal", "Normal", ["--rate", "1M"]),
    ("NM_MED", "normal", "Normal", ["--rate", "5M"]),
    ("ISP_LOW", "isp", "ISP_Degradation", ["--delay", "50", "--loss", "1"]),
    ("ISP_HIGH", "isp", "ISP_Degradation", ["--delay", "150", "--loss", "5"]),
    ("BF_LOW", "brute", "BruteForce_Scan", ["--brute-sleep", "0.5"]),
    ("BF_HIGH", "brute", "BruteForce_Scan", ["--brute-sleep", "0.2"]),
]


def _agent_latency_sec(agent_data: dict[str, Any]) -> float | None:
    ctx_ts = agent_data.get("context", {}).get("timestamp")
    dec_ts = agent_data.get("decision", {}).get("timestamp")
    if not ctx_ts or not dec_ts:
        return None
    try:
        t1 = datetime.fromisoformat(str(ctx_ts).replace("Z", "+00:00"))
        t2 = datetime.fromisoformat(str(dec_ts).replace("Z", "+00:00"))
        return round((t2 - t1).total_seconds(), 2)
    except ValueError:
        return None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prefix", default="DEMO12")
    ap.add_argument("--model", default="models/anomaly_model_live.joblib")
    ap.add_argument("--before", type=int, default=10)
    ap.add_argument("--load", type=int, default=25)
    ap.add_argument("--after", type=int, default=8)
    ap.add_argument("--anomaly-streak", type=int, default=2)
    ap.add_argument("--vm3-host", default="nhom01@192.168.226.20")
    args = ap.parse_args()

    collector = PROJECT_ROOT / "tools/thu_du_lieu_live.py"
    artifact_dir = PROJECT_ROOT / "reports/demo12"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    summary_rows: list[dict[str, Any]] = []

    for case_name, scenario, expected_label, extra_args in CASES:
        for turn in (1, 2):
            session = f"{args.prefix}_{case_name}_T{turn}"
            cmd = [
                sys.executable,
                str(collector),
                session,
                scenario,
                "--before",
                str(args.before),
                "--load",
                str(args.load),
                "--after",
                str(args.after),
                "--live-model",
                args.model,
                "--vm3-host",
                args.vm3_host,
                "--save-all",
            ] + extra_args
            if scenario != "normal":
                cmd.extend(["--live-agent", "--anomaly-streak", str(args.anomaly_streak)])

            print(f"\n>>> Chạy lượt {session} ({scenario} {' '.join(extra_args)})...", flush=True)
            proc = subprocess.run(cmd, cwd=PROJECT_ROOT)

            csv_src = PROJECT_ROOT / f"{session}.csv"
            csv_rows = 0
            target_match_rate = None
            if csv_src.is_file():
                df = pd.read_csv(csv_src)
                csv_rows = int(len(df))
                phase_df = df[df["label"] == expected_label]
                if len(phase_df) > 0 and "predicted_label" in phase_df.columns:
                    target_match_rate = round(
                        float((phase_df["predicted_label"] == expected_label).mean()), 4
                    )

            agent_src = PROJECT_ROOT / f"{session}_agent_result.json"
            agent_data = json.loads(agent_src.read_text(encoding="utf-8")) if agent_src.is_file() else {}
            dec = agent_data.get("decision", {})
            guard = agent_data.get("guardian", {})
            ctx = agent_data.get("context", {})

            # Move generated session artifacts cleanly under reports/demo12/
            for p in PROJECT_ROOT.glob(f"{session}*"):
                dest = artifact_dir / p.name
                if dest.exists():
                    dest.unlink()
                shutil.move(str(p), str(dest))

            summary_rows.append(
                {
                    "session": session,
                    "scenario": scenario,
                    "expected_label": expected_label,
                    "returncode": proc.returncode,
                    "csv_rows": csv_rows,
                    "phase_match_rate": target_match_rate,
                    "agent_label": ctx.get("label"),
                    "confidence": round(float(ctx["confidence"]), 4) if "confidence" in ctx else None,
                    "guardian_passed": guard.get("passed"),
                    "action_id": dec.get("action_id"),
                    "execution": dec.get("execution"),
                    "agent_latency_sec": _agent_latency_sec(agent_data),
                }
            )

    out_json = PROJECT_ROOT / "reports/demo_12_runs.json"
    out_md = PROJECT_ROOT / "reports/demo_12_runs.md"
    out_json.write_text(json.dumps(summary_rows, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [
        "# Kết quả 12 lượt Demo đầu-cuối qua VM1 Router (6 trường hợp × 2 lượt)",
        "",
        "| Session | Kịch bản | Số mẫu CSV | Khớp nhãn pha (%) | Agent 1 | Tin cậy | Guardian | Action | Chế độ | Latency (s) |",
        "|---|---|---:|---:|---|---:|---|---|---|---|",
    ]
    for r in summary_rows:
        conf = f"{r['confidence']:.3f}" if isinstance(r["confidence"], (int, float)) else "-"
        match = f"{r['phase_match_rate'] * 100:.1f}%" if isinstance(r["phase_match_rate"], (int, float)) else "-"
        lat = f"{r['agent_latency_sec']:.2f}" if isinstance(r["agent_latency_sec"], (int, float)) else "-"
        lines.append(
            f"| {r['session']} | {r['scenario']} | {r['csv_rows']} | {match} | "
            f"{r['agent_label'] or '-'} | {conf} | {r['guardian_passed']} | "
            f"{r['action_id'] or '-'} | {r['execution'] or '-'} | {lat} |"
        )
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"\nHoàn tất 12 lượt. Đã lưu báo cáo: {out_json} và {out_md}")


if __name__ == "__main__":
    main()
