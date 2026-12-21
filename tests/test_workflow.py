import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from self_healing_aiops.workflow import build_workflow


CONTEXT = {
    "timestamp": "2026-01-01T10:00:00Z",
    "label": "BruteForce_Scan",
    "confidence": 0.9,
    "probabilities": {"BruteForce_Scan": 0.9},
    "top_features": [],
    "baseline_delta": {},
}
REQUEST = {
    "timestamp": CONTEXT["timestamp"],
    "telemetry": {},
    "evidence": [
        {"id": "log-1", "source": "syslog", "text": "router-1 has failed login events"}
    ],
}
DIAGNOSIS = {
    "label": "BruteForce_Scan",
    "summary": "Failed login events are present in the supplied evidence.",
    "device": "router-1",
    "ip": None,
    "evidence_ids": ["log-1"],
    "confidence": 0.8,
}


class WorkflowRetryTests(unittest.TestCase):
    def run_workflow(self, diagnosis_function, directory: str):
        project_root = Path(__file__).parent.parent
        with patch(
            "self_healing_aiops.workflow.load_model", return_value={}
        ), patch(
            "self_healing_aiops.workflow.predict_context", return_value=CONTEXT
        ):
            return build_workflow(
                project_root / "unused-model.joblib",
                project_root / "configs" / "policy.yaml",
                Path(directory) / "audit.jsonl",
                diagnosis_function=diagnosis_function,
            ).invoke({"request": REQUEST, "retry_count": 0})

    def test_retries_once_then_approves_dry_run(self) -> None:
        calls = []

        def diagnose(*arguments: Any):
            feedback = arguments[-1]
            calls.append(feedback)
            if len(calls) == 1:
                return {**DIAGNOSIS, "ip": "192.0.2.100"}
            return DIAGNOSIS

        with tempfile.TemporaryDirectory() as directory:
            result = self.run_workflow(diagnose, directory)
        self.assertEqual(len(calls), 2)
        self.assertTrue(calls[1])
        self.assertTrue(result["guardian"]["passed"])
        self.assertEqual(result["retry_count"], 1)
        self.assertFalse(result["decision"]["executed"])

    def test_blocks_after_one_failed_retry(self) -> None:
        calls = []

        def diagnose(*arguments: Any):
            feedback = arguments[-1]
            calls.append(feedback)
            return {**DIAGNOSIS, "evidence_ids": ["missing"]}

        with tempfile.TemporaryDirectory() as directory:
            result = self.run_workflow(diagnose, directory)
        self.assertEqual(len(calls), 2)
        self.assertFalse(result["decision"]["approved"])
        self.assertFalse(result["decision"]["executed"])


if __name__ == "__main__":
    unittest.main()
