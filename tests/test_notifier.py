import unittest
from unittest.mock import patch

from self_healing_aiops.notifier import (
    format_ssh_disconnect_alert,
    format_telegram_alert,
    send_telegram_message,
)


class NotifierTests(unittest.TestCase):
    def test_format_telegram_alert_is_consistent_across_labels(self) -> None:
        for label, expected_title in [
            ("BruteForce_Scan", "Dò mật khẩu / Quét cổng"),
            ("Bandwidth_Hog", "Chiếm dụng băng thông"),
            ("ISP_Degradation", "Suy hao đường truyền ISP"),
        ]:
            result = {
                "context": {
                    "timestamp": "2026-12-24T19:50:00+00:00",
                    "label": label,
                    "confidence": 0.96,
                    "top_features": [
                        {"feature": "vm2_tx_bytes_rate", "value": 4360.2, "shap_impact": 7.5},
                        {"feature": "failed_login_10s__roll10_mean", "value": 26.0, "shap_impact": 0.2},
                    ],
                },
                "diagnosis": {"summary": "English text should be replaced."},
                "action": {"id": "collect_diagnostics", "description": "Collect diagnostics."},
                "guardian": {"passed": True},
                "retry_count": 0,
                "decision": {"approved": True, "execution": "dry_run", "executed": False},
            }
            msg = format_telegram_alert(result, session="WATCH_24_7", incident_no=1)
            self.assertIn("25/12/2026 02:50:00 (UTC+7)", msg)
            self.assertIn(expected_title, msg)
            self.assertIn("4.4 KB/s", msg)
            self.assertIn("Đăng nhập sai (10s) (TB 10s): 26", msg)
            self.assertNotIn("English text should be replaced.", msg)
            self.assertIn("Agent 4", msg)
            self.assertIn("Agent 5", msg)

    def test_format_ssh_disconnect_alert(self) -> None:
        msg = format_ssh_disconnect_alert("Mất kết nối ở nguồn: vm2", session="WATCH_24_7")
        self.assertIn("MẤT KẾT NỐI SSH", msg)
        self.assertIn("UTC+7", msg)
        self.assertIn("vm2", msg)

    def test_send_telegram_skips_when_missing_credentials(self) -> None:
        with patch.dict("os.environ", {}, clear=True):
            res = send_telegram_message("hello", bot_token="", chat_id="")
            self.assertFalse(res["sent"])
            self.assertIn("Missing", res["reason"])


if __name__ == "__main__":
    unittest.main()
