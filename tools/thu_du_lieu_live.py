#!/usr/bin/env python3
"""Thu dữ liệu đồng bộ từ VM1/VM2/VM3 qua SSH, tự bật/tắt tải và gắn nhãn.
Chạy:  python thu_du_lieu.py BW_013 bw --rate 20M
Kịch bản: normal | bw | isp | brute
"""
import argparse, base64, csv, json, os, re, subprocess, threading, time, sys
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))
from self_healing_aiops.ml import load_model, predict_context
from self_healing_aiops.notifier import (
    format_ssh_disconnect_alert,
    format_telegram_alert,
    send_telegram_message,
)
from self_healing_aiops.workflow import build_workflow

# ====== CẤU HÌNH LAB ======
VM1 = "son002@192.168.226.133"  # Ubuntu router (ens33)
VM2 = "Administrator@192.168.10.10"  # Windows Server
VM3 = "nhom01@192.168.226.20"  # Kali (tạo tải, định tuyến qua VM1)
VM2_IP = "192.168.10.10"  # IP của VM2 mà VM3 gửi tải tới
# VM2 cần chạy sẵn:  iperf3 -s
# ======================================

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
       "-o", "UpdateHostKeys=no"]
latest = {}   # nguồn -> (thời điểm nhận, dict giá trị)


def paint(text, code):
    if sys.stdout.isatty() and "NO_COLOR" not in os.environ:
        return f"\033[{code}m{text}\033[0m"
    return text


def render_dashboard(session, scenario, elapsed, total, context, row, history, agent_status):
    """Render a compact live terminal dashboard without adding UI dependencies."""
    if not sys.stdout.isatty():
        top = context["top_features"][0]
        status = "ALERT " + context["label"] if context["label"] != "Normal" else "NORMAL"
        ood_str = (
            f" | iso_score={context['anomaly_score']:.3f}(OOD={context.get('is_ood')})"
            if context.get("anomaly_score") is not None
            else ""
        )
        print(f"[{datetime.now():%H:%M:%S}] {status} | conf={context['confidence']:.3f}{ood_str} | "
              f"SHAP {top['feature']}={top['shap_impact']:.3f} | "
              f"failed_login_10s={row.get('failed_login_10s', 'N/A')} | "
              f"RTT={row.get('probe_rtt_ms', 'N/A')} ms | loss={row.get('probe_lost', 'N/A')}%",
              flush=True)
        return

    width = 76
    label = context["label"]
    alert = label != "Normal"
    color = "1;91" if alert else "1;92"
    top_features = context["top_features"][:3]
    lines = [
        "╔" + "═" * (width - 2) + "╗",
        "║" + " AIOPS  /  LIVE TELEMETRY MONITOR".ljust(width - 2) + "║",
        "╠" + "═" * (width - 2) + "╣",
        "║" + f" SESSION  {session}   |   SCENARIO  {scenario}".ljust(width - 2)[:width - 2] + "║",
        "║" + (f" RUN      {elapsed}s   |   MODE  24/7   |   SOURCE  SSH: VM1 + VM2 + VM3 + probe"
              if total is None else
              f" CAPTURE  {elapsed:>3}/{total}s   |   SOURCE  SSH: VM1 + VM2 + VM3 + probe").ljust(width - 2)[:width - 2] + "║",
        "╠" + "═" * (width - 2) + "╣",
        "║" + f" STATUS   {'⚠  ANOMALY' if alert else '●  NORMAL'}   {label}".ljust(width - 2)[:width - 2] + "║",
        "║" + (
            f" CONFIDENCE  {context['confidence'] * 100:6.2f}%  |  ISO_SCORE {context['anomaly_score']:+.3f} (OOD={context.get('is_ood')})"
            if context.get("anomaly_score") is not None
            else f" CONFIDENCE  {context['confidence'] * 100:6.2f}%"
        ).ljust(width - 2)[:width - 2] + "║",
        "║" + f" TELEMETRY  failed logins/10s={row.get('failed_login_10s', 'N/A')}  |  "
             f"RTT={row.get('probe_rtt_ms', 'N/A')} ms  |  loss={row.get('probe_lost', 'N/A')}%".ljust(width - 2)[:width - 2] + "║",
        "╠" + "═" * (width - 2) + "╣",
        "║" + " TOP MODEL EVIDENCE (SHAP)".ljust(width - 2) + "║",
    ]
    for i in range(3):
        if i < len(top_features):
            item = top_features[i]
            detail = f" {i + 1}. {item['feature']}  impact={item['shap_impact']:+.3f}  value={item['value']}"
        else:
            detail = ""
        lines.append("║" + detail.ljust(width - 2)[:width - 2] + "║")
    lines.extend([
        "╠" + "═" * (width - 2) + "╣",
        "║" + f" AGENT  {agent_status}".ljust(width - 2)[:width - 2] + "║",
        "╠" + "═" * (width - 2) + "╣",
        "║" + " RECENT LIVE PREDICTIONS".ljust(width - 2) + "║",
    ])
    lines.extend("║" + entry.ljust(width - 2)[:width - 2] + "║" for entry in history)
    lines.extend(["╚" + "═" * (width - 2) + "╝", "Ctrl+C để dừng thu; CSV và kết quả agent được lưu trong thư mục project."])
    sys.stdout.write("\033[2J\033[H")
    sys.stdout.write(paint("\n".join(lines), color))
    sys.stdout.flush()


class LivePredictor:
    """Classify each aligned collector sample and optionally launch one agent workflow."""

    def __init__(self, model_path, session, anomaly_streak, minimum_confidence,
                 live_agent, policy_path, audit_path, ollama_model,
                 telegram_token="", telegram_chat_id=""):
        self.artifact = load_model(model_path)
        self.session = session
        self.anomaly_streak_required = anomaly_streak
        self.minimum_confidence = minimum_confidence
        self.history = deque(maxlen=10)
        self.anomaly_streak = 0
        self.streak_label = None
        self.high_conf_anomalies = deque(maxlen=max(3, anomaly_streak))
        self.last_incident_label = None
        self.last_incident_time = 0.0
        self.cooldown_seconds = 60.0
        self.agent_started = False
        self.agent_thread = None
        self.incident_no = 0
        self.live_agent = live_agent
        self.telegram_token = telegram_token
        self.telegram_chat_id = telegram_chat_id
        self.agent_status = ("Đang chờ 3 mẫu bất thường liên tiếp" if live_agent else
                             "Chưa bật (dùng --live-agent để gọi Qwen/Guardian)")
        self.agent_output = Path(f"{session}_agent_result.json")
        self.workflow = (build_workflow(model_path, policy_path, self.agent_output.with_suffix('.jsonl'), ollama_model)
                         if live_agent else None)

    def classify(self, row):
        telemetry = {}
        for feature in self.artifact["feature_columns"]:
            value = row.get(feature)
            if value in (None, "") and feature == "probe_rtt_ms":
                prior = [item["telemetry"][feature] for item in self.history
                         if item["telemetry"].get(feature) is not None]
                value = prior[-1] if prior else 0.0
            if value in (None, ""):
                raise ValueError(f"Missing live model feature: {feature}")
            telemetry[feature] = float(value)

        timestamp = str(row["ts"])
        history = list(self.history)
        context = predict_context(self.artifact, telemetry, timestamp, history)
        history_item = {"timestamp": timestamp, "telemetry": telemetry}
        self.history.append(history_item)

        label = context["label"]
        if label == "Normal":
            self.anomaly_streak = 0
            self.streak_label = None
            self.high_conf_anomalies.clear()
        elif context["confidence"] >= self.minimum_confidence:
            self.high_conf_anomalies.append(label)
            self.streak_label = label
            self.anomaly_streak = sum(1 for item in self.high_conf_anomalies if item == label)
        else:
            # Uncertain (< minimum_confidence) 1s flicker during an active attack: keep prior streak.
            self.anomaly_streak = (
                sum(1 for item in self.high_conf_anomalies if item == self.streak_label)
                if self.streak_label
                else 0
            )

        thread_done = (self.agent_thread is None) or (not self.agent_thread.is_alive())
        if self.agent_started and thread_done:
            if label == "Normal":
                self.agent_started = False
                self.last_incident_label = None
                self.agent_status = "Đã hồi phục; đang chờ sự cố tiếp theo"
            elif (
                self.anomaly_streak >= self.anomaly_streak_required
                and (
                    label != self.last_incident_label
                    or (time.monotonic() - self.last_incident_time) >= self.cooldown_seconds
                )
            ):
                # Allow a new alert immediately when a different anomaly overlaps, or after cooldown.
                self.agent_started = False

        if (self.workflow and not self.agent_started and
                self.anomaly_streak >= self.anomaly_streak_required):
            self.agent_started = True
            self.last_incident_label = label
            self.last_incident_time = time.monotonic()
            self.incident_no += 1
            if self.incident_no > 1:
                self.agent_output = Path(f"{self.session}_agent_result_{self.incident_no:03d}.json")
            self.agent_status = "Đang chạy Qwen RCA → Guardian → policy dry-run"
            if not sys.stdout.isatty():
                print(
                    f"[{datetime.now():%H:%M:%S}] [AGENT 2-5] Triggered incident #{self.incident_no} "
                    f"(streak={self.anomaly_streak}) -> running Qwen RCA -> Remediation -> Guardian -> Policy...",
                    flush=True,
                )
            request = {
                "timestamp": timestamp,
                "telemetry": telemetry,
                "history": history,
                "evidence": [{
                    "id": f"{self.session}-live-telemetry",
                    "source": "Live VM telemetry",
                    "text": (
                        f"Mẫu giám sát trực tiếp từ sa bàn (thiết bị: VM1, VM2, VM3): "
                        f"failed_login_10s={telemetry.get('failed_login_10s')}, "
                        f"vm2_rx_bytes_rate={telemetry.get('vm2_rx_bytes_rate')}, "
                        f"vm2_tx_bytes_rate={telemetry.get('vm2_tx_bytes_rate')}, "
                        f"vm3_tx_bytes_rate={telemetry.get('vm3_tx_bytes_rate')}, "
                        f"probe_rtt_ms={telemetry.get('probe_rtt_ms')}, "
                        f"probe_lost={telemetry.get('probe_lost')}."
                    ),
                }],
            }
            self.agent_thread = threading.Thread(
                target=self._run_agent, args=(request,), daemon=True
            )
            self.agent_thread.start()
        return context

    def _run_agent(self, request):
        try:
            result = self.workflow.invoke({"request": request, "retry_count": 0})
            self.agent_output.write_text(
                json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False),
                encoding="utf-8",
            )
            decision = result.get("decision", {})
            summary = {
                "label": result.get("context", {}).get("label"),
                "diagnosis": result.get("diagnosis", {}).get("summary"),
                "guardian_passed": result.get("guardian", {}).get("passed"),
                "action": decision.get("action_id"),
                "execution": decision.get("execution"),
                "executed": decision.get("executed"),
            }
            self.agent_summary = summary
            self.agent_status = (f"Xong: {summary.get('label')} | Guardian="
                                 f"{summary.get('guardian_passed')} | action="
                                 f"{summary.get('action')} | execution={summary.get('execution')}")
            if not sys.stdout.isatty():
                retry_count = result.get("retry_count", 0)
                feedback = result.get("feedback", "")
                print(
                    f"[{datetime.now():%H:%M:%S}] [AGENT 2 RCA] label={summary.get('label')} | "
                    f"summary={summary.get('diagnosis')}",
                    flush=True,
                )
                print(
                    f"[{datetime.now():%H:%M:%S}] [AGENT 3 ACTION] action={summary.get('action')}",
                    flush=True,
                )
                print(
                    f"[{datetime.now():%H:%M:%S}] [AGENT 4 GUARDIAN] passed={summary.get('guardian_passed')} | "
                    f"retry_count={retry_count}" + (f" | feedback={feedback}" if feedback else ""),
                    flush=True,
                )
                print(
                    f"[{datetime.now():%H:%M:%S}] [AGENT 5 POLICY] approved={decision.get('approved')} | "
                    f"execution={decision.get('execution')} | executed={decision.get('executed')}",
                    flush=True,
                )
            if self.telegram_token and self.telegram_chat_id:
                tg_text = format_telegram_alert(result, session=self.session, incident_no=self.incident_no)
                tg_res = send_telegram_message(tg_text, self.telegram_token, self.telegram_chat_id)
                tg_tag = "TG=OK" if tg_res.get("sent") else f"TG=LỖI({tg_res.get('reason', '')})"
                self.agent_status = f"{self.agent_status} | {tg_tag}"
                if not sys.stdout.isatty():
                    print(f"[{datetime.now():%H:%M:%S}] [TELEGRAM] sent={tg_res.get('sent')} "
                          f"{tg_res.get('reason', '')}", flush=True)
            else:
                self.agent_status = f"{self.agent_status} | TG=Chưa cấu hình token/chat_id"
        except Exception as error:
            self.agent_output.write_text(
                json.dumps({"error": str(error)}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            self.agent_status = f"Lỗi: {error}"


def linux_cmd(ip):
    # Card mạng được chọn là card đi tới VM2
    return (f"IF=$(ip -o route get {ip} | sed -n 's/.* dev \\([^ ]*\\).*/\\1/p'); "
            "echo \"#card $IF\" >&2; S=/sys/class/net/$IF/statistics; "
            "while true; do read U _ </proc/uptime; read L _ </proc/loadavg; "
            "M=$(awk '/MemAvailable/{print $2}' /proc/meminfo); "
            "echo \"$U,$(cat $S/rx_bytes),$(cat $S/tx_bytes),$L,$M\"; sleep 1; done")


def windows_cmd(ip):
    ps = f"""$ProgressPreference='SilentlyContinue'
$if=(Get-NetIPAddress -IPAddress '{ip}').InterfaceAlias
$sw=[Diagnostics.Stopwatch]::StartNew()
while($true){{
 $n=Get-NetAdapterStatistics -Name $if
 $t=$sw.Elapsed.TotalSeconds
 $c=(Get-CimInstance Win32_PerfFormattedData_PerfOS_Processor -Filter "Name='_Total'").PercentProcessorTime
 $m=(Get-CimInstance Win32_PerfFormattedData_PerfOS_Memory).AvailableMBytes
 $x=@(Get-WinEvent -FilterHashtable @{{LogName='OpenSSH/Operational';StartTime=(Get-Date).AddSeconds(-10)}} -MaxEvents 500 -ErrorAction SilentlyContinue | Where-Object {{$_.Message -match 'Invalid user|Failed '}}).Count
 [Console]::Out.WriteLine("$($t.ToString([cultureinfo]::InvariantCulture)),$($n.ReceivedBytes),$($n.SentBytes),$c,$m,$x")
 [Console]::Out.Flush()
 Start-Sleep -Milliseconds 700
}}"""
    enc = base64.b64encode(ps.encode("utf-16-le")).decode()
    return f"powershell -NoProfile -EncodedCommand {enc}"


def read_counters(name, proc, load_name, mem_name):
    prev = None
    for line in proc.stdout:
        try:
            t, rx, tx, load, mem, *extra = map(float, line.strip().split(","))
        except ValueError:
            continue
        if prev and t > prev[0]:
            dt = t - prev[0]
            latest[name] = (time.monotonic(), {
                f"{name}_rx_bytes_rate": round((rx - prev[1]) / dt, 1),
                f"{name}_tx_bytes_rate": round((tx - prev[2]) / dt, 1),
                f"{name}_{load_name}": load,
                f"{name}_{mem_name}": mem,
                **({"failed_login_10s": int(extra[0])} if extra else {})})
        prev = (t, rx, tx)


def read_ping(proc):
    for line in proc.stdout:
        m = re.search(r"time=([\d.]+)", line)
        if m:
            latest["probe"] = (time.monotonic(), {"probe_rtt_ms": float(m[1]), "probe_lost": 0})
        elif "no answer" in line or "Unreachable" in line:
            latest["probe"] = (time.monotonic(), {"probe_rtt_ms": "", "probe_lost": 1})


def start(host, cmd):
    return subprocess.Popen(SSH + [host, cmd], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, text=True, errors="replace")


LABELS = {"normal": "Normal", "bw": "Bandwidth_Hog", "isp": "ISP_Degradation",
          "brute": "BruteForce_Scan", "watch": ""}


def run_vm3(cmd):
    return subprocess.run(SSH + [VM3, cmd], stdin=subprocess.DEVNULL, capture_output=True,
                          text=True, timeout=30)


def load_command(a):
    if a.scenario == "isp":  # làm chậm và mất gói trên card của VM3, tự gỡ khi hết giờ
        return (f"sudo -n tc qdisc replace dev eth0 root netem delay {a.delay}ms loss {a.loss}%; "
                f"sleep {a.load}; sudo -n tc qdisc del dev eth0 root")
    if a.scenario == "brute":  # đăng nhập thất bại bằng tài khoản không tồn tại, chỉ vào VM2 của lab
        return (f"end=$(($(date +%s)+{a.load})); while [ $(date +%s) -lt $end ]; do "
                "ssh -o BatchMode=yes -o ConnectTimeout=3 -o StrictHostKeyChecking=no "
                f"-o UserKnownHostsFile=/dev/null aiops_test@{VM2_IP} exit >/dev/null 2>&1; "
                f"sleep {a.brute_sleep}; done")
    return f"iperf3 -c {VM2_IP} -b {a.rate} -t {a.load}"



def _notify_ssh_disconnect(predictor, reason: str, session: str) -> None:
    if predictor and predictor.telegram_token and predictor.telegram_chat_id:
        msg = format_ssh_disconnect_alert(reason, session=session)
        send_telegram_message(msg, predictor.telegram_token, predictor.telegram_chat_id)


def run_watch(a, predictor):
    """Continuously classify live telemetry; persist only non-Normal predictions."""
    check = run_vm3("command -v ssh")
    if check.returncode != 0:
        msg = f"VM3 chưa sẵn sàng hoặc mất SSH: {check.stderr.strip() or check.stdout.strip()}"
        _notify_ssh_disconnect(predictor, msg, a.session)
        raise SystemExit(msg)
    procs = [start(VM1, linux_cmd(VM2_IP)), start(VM2, windows_cmd(VM2_IP)),
             start(VM3, linux_cmd(VM2_IP)), start(VM3, f"ping -O -i 1 {VM2_IP}")]
    workers = [
        (read_counters, ("vm1", procs[0], "load1", "mem_available_kb")),
        (read_counters, ("vm2", procs[1], "cpu_pct", "mem_available_mb")),
        (read_counters, ("vm3", procs[2], "load1", "mem_available_kb")),
        (read_ping, (procs[3],)),
    ]
    for target, args in workers:
        threading.Thread(target=target, args=args, daemon=True).start()

    deadline = time.monotonic() + 30
    while len(latest) < 4:
        if time.monotonic() > deadline:
            for proc in procs:
                proc.terminate()
            missing_src = ", ".join(sorted(set(["vm1", "vm2", "vm3", "probe"]) - set(latest)))
            msg = f"Thiếu nguồn telemetry khi khởi động ({missing_src})."
            _notify_ssh_disconnect(predictor, msg, a.session)
            raise SystemExit(msg)
        time.sleep(0.5)

    dashboard_history = deque(maxlen=6)
    previous_prediction = None
    output_file = None
    f = None
    writer = None
    saved = 0
    started = time.monotonic()
    i = 0
    try:
        while True:
            time.sleep(max(0, started + i + 1 - time.monotonic()))
            now = time.monotonic()
            stale = [name for name, (ts, _) in latest.items() if now - ts > 10]
            if stale:
                msg = f"Mất kết nối SSH / telemetry quá 10 giây ở nguồn: {', '.join(stale)}."
                _notify_ssh_disconnect(predictor, msg, a.session)
                raise SystemExit(f"{msg} Runner có thể khởi động lại collector.")
            if any(now - ts > 3 for ts, _ in latest.values()):
                i += 1
                continue

            row = {"ts": datetime.now(timezone.utc).isoformat(), "session_id": a.session,
                   "label": "Unlabeled", "scenario": "watch"}
            for name in ("probe", "vm1", "vm2", "vm3"):
                row.update(latest[name][1])
            prediction = predictor.classify(row)
            row["predicted_label"] = prediction["label"]
            row["predicted_confidence"] = round(prediction["confidence"], 6)
            row["predicted_top_features"] = json.dumps(prediction["top_features"], ensure_ascii=False)

            # Keep every sample in the rolling model history, but write only anomaly rows.
            if prediction["label"] != "Normal":
                day = datetime.now(timezone.utc).strftime("%Y%m%d")
                next_output = f"{a.session}_{day}.csv"
                if next_output != output_file:
                    if f is not None:
                        f.close()
                    output_file = next_output
                    exists = Path(output_file).exists()
                    f = open(output_file, "a", newline="", encoding="utf-8")
                    writer = csv.DictWriter(f, fieldnames=list(row))
                    if not exists or Path(output_file).stat().st_size == 0:
                        writer.writeheader()
                writer.writerow(row)
                f.flush()
                saved += 1

            top = prediction["top_features"][0]
            timestamp = datetime.now().strftime("%H:%M:%S")
            marker = "ALERT" if prediction["label"] != "Normal" else "OK"
            dashboard_history.append(
                f"{timestamp}  {marker:<5}  {prediction['label']:<20}  "
                f"conf={prediction['confidence'] * 100:5.1f}%  SHAP={top['feature']}"
            )
            render_dashboard(a.session, "watch", i + 1, None, prediction, row,
                             dashboard_history, predictor.agent_status)
            if previous_prediction not in (None, prediction["label"]):
                if prediction["label"] != "Normal":
                    print("\a", end="", flush=True)
                elif sys.stdout.isatty():
                    print(paint("\nĐã hồi phục: model trở lại Normal.", "1;96"), flush=True)
            previous_prediction = prediction["label"]
            i += 1
    except KeyboardInterrupt:
        print(f"\nĐã dừng monitor. Tổng dòng bất thường đã lưu: {saved}.", flush=True)
    finally:
        if f is not None and not f.closed:
            f.close()
        for proc in procs:
            proc.terminate()


def main():
    global VM1, VM2, VM3, VM2_IP
    ap = argparse.ArgumentParser()
    ap.add_argument("session")
    ap.add_argument("scenario", choices=list(LABELS),
                    help="watch: chỉ giám sát liên tục, không tự tạo tải")
    ap.add_argument("--rate", help="tốc độ iperf3 cho normal/bw")
    ap.add_argument("--delay", type=int, default=80, help="độ trễ thêm (ms) cho isp")
    ap.add_argument("--loss", type=float, default=3, help="tỉ lệ mất gói (%%) cho isp")
    ap.add_argument("--brute-sleep", type=float, default=0.3, help="khoảng nghỉ giữa các lần thử SSH (giây) cho brute")
    ap.add_argument("--before", type=int, default=30)
    ap.add_argument("--load", type=int, default=150)
    ap.add_argument("--after", type=int, default=30)
    ap.add_argument("--save-all", action="store_true",
                    help="Lưu toàn bộ mẫu (cả Normal lẫn nhãn sự cố) để dùng huấn luyện mô hình.")
    ap.add_argument("--live-model", help="Joblib artifact tạo bởi train.py để phân loại từng mẫu đang thu.")
    ap.add_argument("--live-agent", action="store_true", help="Gọi RCA/Qwen/Guardian một lần sau chuỗi cảnh báo.")
    ap.add_argument("--anomaly-streak", type=int, default=3)
    ap.add_argument("--minimum-confidence", type=float, default=0.55)
    ap.add_argument("--policy", default="configs/policy.yaml")
    ap.add_argument("--audit", default="data/live_audit.jsonl")
    ap.add_argument("--ollama-model", default="qwen2.5:3b-instruct")
    ap.add_argument("--telegram-token", default=os.environ.get("TELEGRAM_BOT_TOKEN", ""),
                    help="Telegram Bot Token (hoặc đặt biến môi trường TELEGRAM_BOT_TOKEN).")
    ap.add_argument("--telegram-chat-id", default=os.environ.get("TELEGRAM_CHAT_ID", ""),
                    help="Telegram Chat ID (hoặc đặt biến môi trường TELEGRAM_CHAT_ID).")
    ap.add_argument("--vm1-host", default=VM1, help="SSH host cho VM1 router.")
    ap.add_argument("--vm2-host", default=VM2, help="SSH host cho VM2 server.")
    ap.add_argument("--vm3-host", default=VM3, help="SSH host cho VM3 attacker/load generator.")
    a = ap.parse_args()
    VM1 = a.vm1_host
    VM2 = a.vm2_host
    VM3 = a.vm3_host
    if "@" in VM2:
        VM2_IP = VM2.split("@", 1)[1]
    if a.live_agent and not a.live_model:
        ap.error("--live-agent requires --live-model")
    if a.scenario == "watch" and not a.live_model:
        ap.error("watch mode requires --live-model")
    if a.anomaly_streak < 1 or not 0 <= a.minimum_confidence <= 1:
        ap.error("anomaly streak must be positive and confidence must be between 0 and 1")
    a.rate = a.rate or ("20M" if a.scenario == "bw" else "3M")

    predictor = None
    if a.live_model:
        model_path = Path(a.live_model)
        if not model_path.is_absolute():
            model_path = PROJECT_ROOT / model_path
        if not model_path.is_file():
            raise SystemExit(f"Không tìm thấy model artifact: {model_path}; chạy train.py trước.")
        predictor = LivePredictor(
            model_path, a.session, a.anomaly_streak, a.minimum_confidence,
            a.live_agent, PROJECT_ROOT / a.policy, PROJECT_ROOT / a.audit,
            a.ollama_model,
            telegram_token=a.telegram_token,
            telegram_chat_id=a.telegram_chat_id,
        )
        print(paint("╔══════════════════════════════════════════════════════════════╗", "1;96"))
        print(paint("║          AIOPS LIVE MONITOR — SSH / 3 VM / 1 Hz             ║", "1;96"))
        print(paint(f"║  Session: {a.session:<52}║", "1;96"))
        print(paint("║  Normal: xanh  |  bất thường: đỏ  |  Ctrl+C để dừng         ║", "1;96"))
        print(paint("╚══════════════════════════════════════════════════════════════╝", "1;96"), flush=True)

    if a.scenario in ("normal", "bw"):
        check = run_vm3(f"iperf3 -c {VM2_IP} -t 1 --connect-timeout 5000")
    elif a.scenario == "isp":
        check = run_vm3("sudo -n tc qdisc show dev eth0")
    else:
        check = run_vm3("command -v ssh")
    if check.returncode != 0:
        raise SystemExit(f"VM3 chưa sẵn sàng:\n{check.stdout}{check.stderr}")
    if a.scenario == "watch":
        run_watch(a, predictor)
        return

    procs = [start(VM1, linux_cmd(VM2_IP)), start(VM2, windows_cmd(VM2_IP)),
             start(VM3, linux_cmd(VM2_IP)), start(VM3, f"ping -O -i 1 {VM2_IP}")]
    for target, args in [(read_counters, ("vm1", procs[0], "load1", "mem_available_kb")),
                         (read_counters, ("vm2", procs[1], "cpu_pct", "mem_available_mb")),
                         (read_counters, ("vm3", procs[2], "load1", "mem_available_kb")),
                         (read_ping, (procs[3],))]:
        threading.Thread(target=target, args=args, daemon=True).start()

    load = None
    previous_prediction = None
    try:
        deadline = time.monotonic() + 30
        while len(latest) < 4:
            if time.monotonic() > deadline:
                raise SystemExit(f"Thiếu nguồn: {set(['vm1','vm2','vm3','probe']) - set(latest)}")
            time.sleep(0.5)

        total = a.before + a.load + a.after
        rows = skipped = boundary_skipped = 0
        dashboard_history = deque(maxlen=6)
        writer = None
        with open(f"{a.session}.csv", "x", newline="", encoding="utf-8") as f:
            t0 = time.monotonic()
            for i in range(total):
                time.sleep(max(0, t0 + i + 1 - time.monotonic()))
                in_load = a.before <= i < a.before + a.load
                if in_load and load is None:
                    load = subprocess.Popen(SSH + [VM3, load_command(a)],
                                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
                if in_load and load.poll() is not None and i < a.before + a.load - 5:
                    raise SystemExit("Kịch bản dừng sớm, hãy bỏ phiên này và kiểm tra lại.")
                if i == a.before + 15 and all(k in latest for k in ("vm2", "vm3", "probe")):
                    rtt = latest["probe"][1]["probe_rtt_ms"]
                    ok = {"isp": rtt == "" or rtt > a.delay / 2,
                          "brute": latest["vm2"][1]["failed_login_10s"] > 0}.get(
                              a.scenario, latest["vm3"][1]["vm3_tx_bytes_rate"] > 50000)
                    if not ok:
                        raise SystemExit("Không thấy tác động của kịch bản, hãy bỏ phiên này.")
                # Vẫn suy luận live ở mẫu chuyển trạng thái; chỉ loại khỏi CSV để tránh nhãn mơ hồ.
                boundary_sample = any(
                    abs(i - edge) < 5 for edge in (a.before, a.before + a.load)
                )
                now = time.monotonic()
                if any(now - ts > 3 for ts, _ in latest.values()):
                    skipped += 1
                    continue
                row = {"ts": datetime.now(timezone.utc).isoformat(), "session_id": a.session,
                       "label": LABELS[a.scenario] if in_load else "Normal", "scenario": a.scenario}
                for name in ("probe", "vm1", "vm2", "vm3"):
                    row.update(latest[name][1])
                if predictor:
                    prediction = predictor.classify(row)
                    row["predicted_label"] = prediction["label"]
                    row["predicted_confidence"] = round(prediction["confidence"], 6)
                    row["predicted_top_features"] = json.dumps(
                        prediction["top_features"], ensure_ascii=False
                    )
                # Chế độ --save-all lưu toàn bộ mẫu hợp lệ (cả Normal lẫn sự cố) để thu dữ liệu train.
                should_write = a.save_all or (predictor is not None and prediction["label"] != "Normal")
                if boundary_sample:
                    boundary_skipped += 1
                elif should_write:
                    if writer is None:
                        writer = csv.DictWriter(f, fieldnames=list(row))
                        writer.writeheader()
                    writer.writerow(row)
                    f.flush()
                    rows += 1
                if predictor:
                    top = prediction["top_features"][0]
                    timestamp = datetime.now().strftime("%H:%M:%S")
                    marker = "ALERT" if prediction["label"] != "Normal" else "OK"
                    dashboard_history.append(
                        f"{timestamp}  {marker:<5}  {prediction['label']:<20}  "
                        f"conf={prediction['confidence'] * 100:5.1f}%  SHAP={top['feature']}"
                    )
                    render_dashboard(a.session, a.scenario, i + 1, total, prediction, row,
                                     dashboard_history, predictor.agent_status)
                    if previous_prediction not in (None, prediction["label"]):
                        if prediction["label"] != "Normal":
                            print("\a", end="", flush=True)
                        elif sys.stdout.isatty():
                            print(paint("\nĐã hồi phục: model trở lại Normal.", "1;96"), flush=True)
                    previous_prediction = prediction["label"]
                elif i % 10 == 0:
                    print(f"{i:4}s {row['label']:14} vm1_tx={row['vm1_tx_bytes_rate']:>10} "
                          f"vm2_rx={row['vm2_rx_bytes_rate']:>10} rtt={row['probe_rtt_ms']}")
        print(f"Xong: {rows} dòng lưu CSV, {boundary_skipped} mẫu chuyển trạng thái không lưu, "
              f"{skipped} mẫu bỏ do nguồn cũ/thiếu -> {a.session}.csv")
        if predictor and predictor.agent_thread:
            predictor.agent_thread.join(timeout=1)
            if predictor.agent_thread.is_alive():
                print(f"Qwen/Guardian vẫn đang chạy nền; kết quả sẽ được ghi vào {predictor.agent_output}")
            else:
                print(f"Kết quả agent: {predictor.agent_output}")
    finally:
        if a.scenario == "isp":
            run_vm3("sudo -n tc qdisc del dev eth0 root")
        for p in procs + ([load] if load else []):
            p.terminate()


if __name__ == "__main__":
    main()
