from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

VN_TZ = timezone(timedelta(hours=7))

LABEL_VI = {
    "BruteForce_Scan": "Dò mật khẩu / Quét cổng (BruteForce)",
    "Bandwidth_Hog": "Chiếm dụng băng thông (Bandwidth Hog)",
    "ISP_Degradation": "Suy hao đường truyền ISP (Lag / Mất gói)",
    "Normal": "Hệ thống bình thường",
}

CAUSE_VI = {
    "BruteForce_Scan": "Phát hiện nhiều lượt đăng nhập sai liên tiếp kèm lưu lượng bất thường hướng vào máy chủ VM2.",
    "Bandwidth_Hog": "Lưu lượng mạng tăng đột biến bất thường qua các máy ảo, gây nghẽn băng thông.",
    "ISP_Degradation": "Độ trễ mạng (RTT) tăng cao hoặc xuất hiện mất gói trên đường truyền kiểm tra.",
    "Normal": "Các chỉ số mạng và máy chủ đang ở mức ổn định.",
}

ACTION_DETAIL_VI = {
    "BruteForce_Scan": "Kiểm tra nhật ký đăng nhập trên VM2, xác minh IP nguồn từ VM3 và chặn nếu cần.",
    "Bandwidth_Hog": "Kiểm tra tiến trình/luồng chiếm băng thông (iperf3/tải lớn) và giới hạn lưu lượng.",
    "ISP_Degradation": "Kiểm tra kết nối đường truyền ISP/VMnet và chuyển hướng sang nhánh dự phòng nếu cần.",
    "Normal": "Không cần xử lý thêm.",
}

BASE_FEATURE_VI = {
    "failed_login_10s": ("Đăng nhập sai (10s)", "lần"),
    "vm1_rx_bytes_rate": ("Lưu lượng vào Router VM1", "rate"),
    "vm1_tx_bytes_rate": ("Lưu lượng ra Router VM1", "rate"),
    "vm1_load1": ("Tải CPU Router VM1", ""),
    "vm2_rx_bytes_rate": ("Lưu lượng vào VM2", "rate"),
    "vm2_tx_bytes_rate": ("Lưu lượng ra VM2", "rate"),
    "vm2_cpu_pct": ("CPU trên VM2", "%"),
    "vm3_rx_bytes_rate": ("Lưu lượng vào VM3", "rate"),
    "vm3_tx_bytes_rate": ("Lưu lượng ra VM3", "rate"),
    "vm3_load1": ("Tải CPU VM3", ""),
    "probe_rtt_ms": ("Độ trễ mạng (RTT)", "ms"),
    "probe_lost": ("Tỷ lệ mất gói", "%"),
}

SUFFIX_VI = {
    "roll10_mean": "TB 10s",
    "roll10_std": "Độ lệch 10s",
    "delta_10s": "Chênh lệch 10s",
    "zscore_10s": "Mức đột biến (Z)",
}

_VIETNAMESE_DIACRITIC_RE = re.compile(
    r"[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđ]",
    re.IGNORECASE,
)


def _format_number(val: Any, unit: str) -> str:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return str(val)
    if unit == "rate":
        abs_n = abs(num)
        if abs_n >= 1_000_000:
            return f"{num / 1_000_000:,.2f} MB/s"
        if abs_n >= 1_000:
            return f"{num / 1_000:,.1f} KB/s"
        return f"{num:,.0f} B/s"
    if abs(num - round(num)) < 1e-6:
        out = f"{int(round(num)):,}"
    else:
        out = f"{num:,.2f}"
    return f"{out} {unit}".strip()


def _human_feature_line(item: dict[str, Any]) -> str:
    raw_name = str(item.get("feature", ""))
    if "__" in raw_name:
        base_name, suffix = raw_name.split("__", 1)
    else:
        base_name, suffix = raw_name, ""

    label, unit = BASE_FEATURE_VI.get(base_name, (base_name, ""))
    if suffix == "zscore_10s":
        unit = ""
    suffix_label = SUFFIX_VI.get(suffix, "")
    display_name = f"{label} ({suffix_label})" if suffix_label else label
    val_str = _format_number(item.get("value"), unit)
    return f"  • {display_name}: {val_str}"


def _clean_summary(summary: str, label: str) -> str:
    text = (summary or "").strip()
    # Use deterministic Vietnamese cause if LLM returned English, empty, or noisy technical text.
    if (
        not text
        or not _VIETNAMESE_DIACRITIC_RE.search(text)
        or any(tok in text for tok in ("__roll", "__delta", "__zscore", "telemetry", "BruteForce_Scan"))
    ):
        return CAUSE_VI.get(label, "Phát hiện bất thường từ dữ liệu giám sát trực tiếp.")
    return text


def _format_vn_time(ts_raw: str | None) -> str:
    dt: datetime | None = None
    if ts_raw:
        try:
            dt = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
        except ValueError:
            dt = None
    if dt is None:
        dt = datetime.now(timezone.utc)
    elif dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone(VN_TZ)
    return local_dt.strftime("%d/%m/%Y %H:%M:%S (UTC+7)")


def format_telegram_alert(
    result: dict[str, Any],
    session: str = "",
    incident_no: int = 1,
) -> str:
    """Format 5-agent incident result into one consistent, clean Vietnamese layout."""
    context = result.get("context", {})
    diagnosis = result.get("diagnosis", {})
    action = result.get("action", {})
    guardian = result.get("guardian", {})
    decision = result.get("decision", {})

    label = str(context.get("label", "Unknown"))
    label_text = LABEL_VI.get(label, label)
    conf = float(context.get("confidence", 0.0)) * 100.0
    summary_vi = _clean_summary(str(diagnosis.get("summary", "")), label)
    time_text = _format_vn_time(context.get("timestamp") or decision.get("timestamp"))

    action_id = str(action.get("id", "collect_diagnostics"))
    if action_id == "no_action":
        action_text = ACTION_DETAIL_VI["Normal"]
    else:
        action_text = ACTION_DETAIL_VI.get(
            label,
            "Thu thập nhật ký kiểm tra và thông báo cho quản trị viên.",
        )

    guardian_ok = "Đạt kiểm chứng" if guardian.get("passed") else "Bị chặn"
    policy_ok = "Đúng chính sách (chỉ đề xuất, chưa tự sửa)" if decision.get("approved") else "Không được duyệt"
    header_meta = f"Độ tin cậy: {conf:.0f}%" + (f" | Phiên: {session}" if session else "")

    lines = [
        f"🚨 CẢNH BÁO #{incident_no}: {label_text}",
        f"🕒 Thời gian: {time_text}",
        header_meta,
        "",
        "1️⃣ Dấu hiệu chính (Agent 1):",
    ]

    top_features = context.get("top_features", [])[:3]
    if top_features:
        for item in top_features:
            lines.append(_human_feature_line(item))
    else:
        lines.append("  • Chưa có chi tiết chỉ số")

    lines.extend(
        [
            "",
            "2️⃣ Nguyên nhân (Agent 2):",
            f"  {summary_vi}",
            "",
            "3️⃣ Đề xuất xử lý (Agent 3):",
            f"  {action_text}",
            "",
            f"4️⃣ Kiểm định chống ảo giác (Agent 4): {guardian_ok}",
            f"5️⃣ Chính sách an toàn (Agent 5): {policy_ok}",
        ]
    )
    return "\n".join(lines)


def format_ssh_disconnect_alert(reason: str, session: str = "") -> str:
    """Format a Vietnamese Telegram alert when SSH or telemetry collection drops."""
    time_text = _format_vn_time(None)
    lines = [
        "🔴 CẢNH BÁO MẤT KẾT NỐI SSH / TELEMETRY",
        f"🕒 Thời gian: {time_text}",
    ]
    if session:
        lines.append(f"Phiên giám sát: {session}")
    lines.extend(
        [
            "",
            "Chi tiết sự cố:",
            f"  • {reason}",
            "",
            "🛠 Hệ thống đang tự thử kết nối lại sau 5 giây (kiểm tra các máy VM nếu lỗi lặp lại).",
        ]
    )
    return "\n".join(lines)


def send_telegram_message(
    text: str,
    bot_token: str | None = None,
    chat_id: str | None = None,
    timeout: int = 10,
) -> dict[str, Any]:
    """Send a Telegram message using Bot API without crashing the caller on failure."""
    token = (bot_token if bot_token is not None else os.environ.get("TELEGRAM_BOT_TOKEN", "")).strip()
    target_chat = (chat_id if chat_id is not None else os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
    if not token or not target_chat:
        return {"sent": False, "reason": "Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID."}

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": target_chat, "text": text}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        return {"sent": bool(body.get("ok", False)), "response": body}
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        return {"sent": False, "reason": str(error)}
