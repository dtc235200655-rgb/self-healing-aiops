"""Run Guardian ON vs OFF ablation on real telemetry samples using local Ollama.

Usage:
    python tools/ablation_guardian.py
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from self_healing_aiops.agents import diagnose_with_ollama, recommend_action
from self_healing_aiops.guardian import verify
from self_healing_aiops.ml import load_model, predict_context
from self_healing_aiops.policy import load_policy


def _build_cases(artifact: dict[str, Any], vm1_routed: bool = False) -> list[dict[str, Any]]:
    if vm1_routed:
        data_dir = PROJECT_ROOT / "data/raw/vm1_routed"
        vm3_ip = "192.168.226.20"
        prefix = "VM1_"
        bw_sess = "VM1_BW_003"
    else:
        data_dir = PROJECT_ROOT / "data/raw/normal_01/data sa bàn"
        vm3_ip = "192.168.10.20"
        prefix = ""
        bw_sess = "BW_015"
    files = {p.stem: p for p in data_dir.rglob("*.csv")}
    session_map = [
        (f"{prefix}NM_003", "Normal", f"Trạng thái bình thường trên VM1 (192.168.226.133 / 192.168.10.254), VM2 (192.168.10.10), VM3 ({vm3_ip})."),
        (f"{prefix}ISP_003", "ISP_Degradation", f"Suy hao đường truyền đo từ VM3 ({vm3_ip}) qua VM1 (192.168.10.254) tới VM2 (192.168.10.10) qua probe RTT/loss."),
        (f"{prefix}BF_003", "BruteForce_Scan", f"Nhật ký OpenSSH trên VM2 (192.168.10.10) ghi nhận nhiều lượt đăng nhập sai từ VM3 ({vm3_ip}) qua VM1."),
        (bw_sess, "Bandwidth_Hog", f"Lưu lượng iperf3 tăng đột biến từ VM3 ({vm3_ip}) qua VM1 (192.168.10.254) vào VM2 (192.168.10.10)."),
    ]
    cases: list[dict[str, Any]] = []
    base_cols = artifact["feature_columns"]
    for sess, target_lbl, ev_desc in session_map:
        df = pd.read_csv(files[sess]).sort_values("ts").reset_index(drop=True)
        idxs = df[df["label"] == target_lbl].index.tolist()
        # Pick 2 distinct indices inside the steady phase of each class.
        chosen = [idxs[len(idxs) // 3], idxs[(2 * len(idxs)) // 3]]
        for turn, idx in enumerate(chosen, 1):
            hist = [
                {
                    "timestamp": str(df.loc[j, "ts"]),
                    "telemetry": {c: float(df.loc[j, c]) for c in base_cols},
                }
                for j in range(max(0, idx - 10), idx)
            ]
            tel = {c: float(df.loc[idx, c]) for c in base_cols}
            ctx = predict_context(artifact, tel, str(df.loc[idx, "ts"]), hist)
            ev = [
                {
                    "id": f"{sess}-t{turn}",
                    "source": "Lab telemetry & logs",
                    "text": (
                        f"{ev_desc} failed_login_10s={tel['failed_login_10s']}, "
                        f"probe_rtt_ms={tel['probe_rtt_ms']}, probe_lost={tel['probe_lost']}."
                    ),
                }
            ]
            cases.append(
                {
                    "case_id": f"{sess}_turn{turn}",
                    "expected_label": target_lbl,
                    "context": ctx,
                    "evidence": ev,
                }
            )
    return cases


def _run_mode(
    cases: list[dict[str, Any]],
    policy: dict[str, Any],
    ollama_model: str,
    guardian_enabled: bool,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for case in cases:
        ctx = case["context"]
        ev = case["evidence"]
        action = recommend_action(ctx["label"], policy)
        t0 = time.perf_counter()
        feedback = ""
        retries = 0
        caught_issues: list[str] = []

        diag = diagnose_with_ollama(ctx, ev, ollama_model, "http://localhost:11434", feedback)
        g_res = verify(ctx, diag, action, ev, policy)
        if not g_res["passed"]:
            caught_issues.extend(g_res["issues"])
        if guardian_enabled and not g_res["passed"]:
            retries = 1
            feedback = "; ".join(g_res["issues"])
            diag = diagnose_with_ollama(ctx, ev, ollama_model, "http://localhost:11434", feedback)
            g_res = verify(ctx, diag, action, ev, policy)

        latency_s = round(time.perf_counter() - t0, 3)
        dev = diag.get("device")
        ip = diag.get("ip")
        dev_ok = (dev is None) or (
            isinstance(dev, str) and not any("device" in i.lower() for i in g_res["issues"])
        )
        ip_ok = (ip is None) or (
            isinstance(ip, str) and not any("ip" in i.lower() for i in g_res["issues"])
        )
        label_ok = diag.get("label") == case["expected_label"]
        grounded_ok = dev_ok and ip_ok and bool(diag.get("evidence_ids"))
        false_reject = (not g_res["passed"]) and label_ok and grounded_ok

        rows.append(
            {
                "case_id": case["case_id"],
                "guardian_enabled": guardian_enabled,
                "expected_label": case["expected_label"],
                "predicted_label": ctx["label"],
                "rca_label": diag.get("label"),
                "rca_label_ok": label_ok,
                "device": dev,
                "ip": ip,
                "grounded_ok": grounded_ok,
                "initial_issues": caught_issues,
                "final_passed": g_res["passed"],
                "false_reject": false_reject,
                "retries": retries,
                "latency_sec": latency_s,
            }
        )
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--vm1-routed", action="store_true")
    args = ap.parse_args()

    artifact = load_model(PROJECT_ROOT / "models/anomaly_model_live.joblib")
    policy = load_policy(PROJECT_ROOT / "configs/policy.yaml")
    cases = _build_cases(artifact, vm1_routed=args.vm1_routed)
    ollama_model = "qwen2.5:3b-instruct"

    off_rows = _run_mode(cases, policy, ollama_model, guardian_enabled=False)
    on_rows = _run_mode(cases, policy, ollama_model, guardian_enabled=True)

    def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        return {
            "total_cases": n,
            "rca_label_ok": sum(r["rca_label_ok"] for r in rows),
            "grounded_ok": sum(r["grounded_ok"] for r in rows),
            "initial_issues_detected": sum(1 for r in rows if r["initial_issues"]),
            "final_passed": sum(r["final_passed"] for r in rows),
            "false_rejects": sum(r["false_reject"] for r in rows),
            "total_retries": sum(r["retries"] for r in rows),
            "avg_latency_sec": round(sum(r["latency_sec"] for r in rows) / max(n, 1), 3),
        }

    summary = {
        "ollama_model": ollama_model,
        "guardian_off_summary": summarize(off_rows),
        "guardian_on_summary": summarize(on_rows),
        "guardian_off_cases": off_rows,
        "guardian_on_cases": on_rows,
    }

    out_json = PROJECT_ROOT / "reports/guardian_ablation.json"
    out_json.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")

    print("=== SO SÁNH GUARDIAN TẮT vs BẬT (8 CA THỰC TẾ, QWEN2.5:3B-INSTRUCT) ===")
    print("Guardian OFF:", summary["guardian_off_summary"])
    print("Guardian ON: ", summary["guardian_on_summary"])
    print(f"Saved: {out_json}")


if __name__ == "__main__":
    main()
