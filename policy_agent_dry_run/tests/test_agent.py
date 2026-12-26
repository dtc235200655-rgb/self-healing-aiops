import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from agent import propose

POLICY = json.loads((ROOT / "config/policy.yaml").read_text(encoding="utf-8"))
BASE = {"alert_id":"TEST_001", "label":"BruteForce_Scan", "severity":"medium", "target":"VM2"}


class AgentTests(unittest.TestCase):
    def test_mapping(self):
        for label, action in (("BruteForce_Scan","review_authentication_events"),
                              ("Bandwidth_Hog","review_network_usage"),
                              ("ISP_Degradation","review_link_health")):
            for severity in ("low","medium","high","critical"):
                result = propose(dict(BASE, label=label, severity=severity), POLICY)
                self.assertEqual(result["status"], "DRY_RUN_SUCCESS")
                self.assertIs(result["executed"], False)
                expected = "escalate_to_operator" if severity in ("high","critical") else action
                self.assertEqual(result["proposed_action"], expected)

    def test_invalid(self):
        for alert in (None, {}, dict(BASE, label="unknown"), dict(BASE, severity="urgent"),
                      dict(BASE, target="outside"), dict(BASE, severity=42),
                      dict(BASE, command="arbitrary"), dict(BASE, alert_id="")):
            self.assertEqual(propose(alert, POLICY)["status"], "REJECTED")

    def test_mode(self):
        self.assertEqual(propose(BASE, dict(POLICY, execution_mode="live"))["status"], "REJECTED")

    def test_missing_mapping(self):
        self.assertEqual(propose(BASE, dict(POLICY, rules={}))["status"], "REJECTED")


if __name__ == "__main__":
    unittest.main()
