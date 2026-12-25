import tempfile
import unittest
from pathlib import Path

import yaml

from self_healing_aiops.agents import diagnose_with_ollama
from self_healing_aiops.guardian import verify
from self_healing_aiops.policy import (
    PolicyError,
    check_action,
    dry_run,
    dry_run_alert,
    load_policy,
)


POLICY = {
    "version": 1,
    "execution_enabled": False,
    "allowed_actions": [
        {"id": "collect_diagnostics", "labels": ["BruteForce_Scan"]}
    ],
    "recommendations": {"BruteForce_Scan": "collect_diagnostics"},
}


class PolicyAndGuardianTests(unittest.TestCase):
    def test_policy_rejects_enabled_execution(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "policy.yaml"
            path.write_text(
                yaml.safe_dump({**POLICY, "execution_enabled": True}),
                encoding="utf-8",
            )
            with self.assertRaises(PolicyError):
                load_policy(path)

    def test_dry_run_never_executes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = dry_run(
                POLICY,
                "BruteForce_Scan",
                "collect_diagnostics",
                Path(directory) / "audit.jsonl",
            )
            self.assertTrue(result["approved"])
            self.assertFalse(result["executed"])
            self.assertEqual(result["execution"], "dry_run")

    def test_alert_dry_run_maps_labels_and_severity_without_execution(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        policy = load_policy(project_root / "configs" / "policy.yaml")
        alerts = [
            (
                "BruteForce_Scan",
                "High",
                "escalate_security_operator",
            ),
            (
                "Bandwidth_Hog",
                "Medium",
                "collect_network_diagnostics",
            ),
            (
                "ISP_Degradation",
                "Medium",
                "collect_uplink_diagnostics",
            ),
        ]
        with tempfile.TemporaryDirectory() as directory:
            audit_path = Path(directory) / "alert_audit.jsonl"
            for label, severity, expected_action in alerts:
                with self.subTest(label=label, severity=severity):
                    result = dry_run_alert(
                        {
                            "scenario_id": "test-01",
                            "timestamp": "2026-12-22T14:00:00Z",
                            "label": label,
                            "severity": severity,
                        },
                        policy,
                        audit_path,
                    )
                    self.assertEqual(
                        result["proposed_action"]["id"], expected_action
                    )
                    self.assertEqual(result["execution"], "dry_run")
                    self.assertFalse(result["executed"])

    def test_alert_dry_run_rejects_unknown_severity(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        policy = load_policy(project_root / "configs" / "policy.yaml")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(PolicyError, "Alert severity"):
                dry_run_alert(
                    {
                        "scenario_id": "test-02",
                        "timestamp": "2026-12-22T14:00:00Z",
                        "label": "BruteForce_Scan",
                        "severity": "SEV-9",
                    },
                    policy,
                    Path(directory) / "alert_audit.jsonl",
                )

    def test_alert_dry_run_rejects_invalid_timestamp(self) -> None:
        project_root = Path(__file__).resolve().parents[1]
        policy = load_policy(project_root / "configs" / "policy.yaml")
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(PolicyError, "ISO 8601"):
                dry_run_alert(
                    {
                        "scenario_id": "test-03",
                        "timestamp": "not-a-timestamp",
                        "label": "BruteForce_Scan",
                        "severity": "High",
                    },
                    policy,
                    Path(directory) / "alert_audit.jsonl",
                )

    def test_policy_rejects_unapproved_action(self) -> None:
        approved, _ = check_action(
            POLICY, "BruteForce_Scan", "arbitrary_command"
        )
        self.assertFalse(approved)

    def test_ollama_rejects_non_local_endpoint(self) -> None:
        with self.assertRaises(ValueError):
            diagnose_with_ollama({}, [], "model", "https://example.com")

    def test_guardian_rejects_device_not_in_cited_evidence(self) -> None:
        context = {"label": "BruteForce_Scan"}
        diagnosis = {
            "label": "BruteForce_Scan",
            "summary": "Repeated failed logins observed.",
            "device": "unmentioned-host",
            "ip": None,
            "evidence_ids": ["log-1"],
            "confidence": 0.8,
        }
        result = verify(
            context,
            diagnosis,
            {"id": "collect_diagnostics"},
            [{"id": "log-1", "source": "syslog", "text": "failed logins"}],
            POLICY,
        )
        self.assertFalse(result["passed"])
        self.assertTrue(
            any("device" in issue.lower() for issue in result["issues"])
        )

    def test_guardian_accepts_multiple_grounded_ips_and_rejects_ungrounded_one(self) -> None:
        context = {"label": "BruteForce_Scan"}
        evidence = [{"id": "log-1", "source": "syslog", "text": "Traffic between VM3 (192.168.10.20) and VM2 (192.168.10.10)."}]
        ok_diag = {
            "label": "BruteForce_Scan",
            "summary": "Brute force traffic observed.",
            "device": "VM3, VM2",
            "ip": "192.168.10.20, 192.168.10.10",
            "evidence_ids": ["log-1"],
            "confidence": 0.9,
        }
        self.assertTrue(verify(context, ok_diag, {"id": "collect_diagnostics"}, evidence, POLICY)["passed"])

        bad_diag = {**ok_diag, "ip": "192.168.10.20, 10.99.99.99"}
        bad_res = verify(context, bad_diag, {"id": "collect_diagnostics"}, evidence, POLICY)
        self.assertFalse(bad_res["passed"])
        self.assertTrue(any("ip" in issue.lower() for issue in bad_res["issues"]))


if __name__ == "__main__":
    unittest.main()
