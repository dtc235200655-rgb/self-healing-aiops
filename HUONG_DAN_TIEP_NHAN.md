# Hướng Dẫn Tiếp Nhận Dự Án (Self-Healing AIOps)

Tài liệu này giúp người mới vào dự án nắm nhanh toàn bộ những gì đã làm, cách hệ thống chạy và cách tiếp tục phát triển.

---

## 1. Hệ thống làm gì? (Luồng 5 Tác tử)

1. **Tác tử 1 — Giám sát & Học máy (`src/self_healing_aiops/ml.py`):**
   - Nhận telemetry 1 giây/mẫu từ 3 máy ảo (`VM1` Ubuntu Router, `VM2` Windows Server, `VM3` Kali).
   - Tự tính thêm đặc trưng chuỗi thời gian 10 mẫu (`roll10_mean`, `roll10_std`, `delta_10s`, `zscore_10s`).
   - Dùng **LightGBM + Calibration** để phân loại 4 trạng thái (`Normal`, `BruteForce_Scan`, `Bandwidth_Hog`, `ISP_Degradation`), **SHAP** để giải thích top 3 dấu hiệu, và **Isolation Forest** để phát hiện bất thường mới (`is_ood`).
2. **Tác tử 2 — Chẩn đoán nguyên nhân (`src/self_healing_aiops/agents.py`):**
   - Gửi ngữ cảnh + bằng chứng cho LLM cục bộ **Ollama (`qwen2.5:3b-instruct`)** viết tóm tắt nguyên nhân bằng tiếng Việt.
3. **Tác tử 3 — Đề xuất phương án (`src/self_healing_aiops/agents.py`):**
   - Tra bảng `configs/policy.yaml` để chọn hành động được phép (ví dụ `collect_diagnostics`). Không cho LLM tự bịa lệnh.
4. **Tác tử 4 — Guardian chống ảo giác (`src/self_healing_aiops/guardian.py`):**
   - Đứng độc lập để kiểm soát chéo Tác tử 2 và Tác tử 3 (chống thông đồng/ảo giác): đối chiếu nhãn, bằng chứng trích dẫn, tên thiết bị/IP và tính hợp lệ của hành động. Nếu sai, Guardian bắt Tác tử 2 sửa lại tối đa 1 lần trước khi cho đi tiếp.
5. **Tác tử 5 — Kiểm tra chính sách & Thực thi (`src/self_healing_aiops/policy.py`):**
   - Đối chiếu hành động với `configs/policy.yaml` allowlist, ghi quyết định `dry-run` (chỉ đề xuất, chưa tự sửa mạng) vào file `.jsonl`. (Module `notifier.py` gửi cảnh báo tiếng Việt về **Telegram Bot**).

---

## 2. Bản đồ thư mục quan trọng (trong `code/`)

| Đường dẫn | Vai trò |
|---|---|
| `src/self_healing_aiops/ml.py` | Code Tác tử 1 (temporal features, LightGBM, Calibration, Isolation Forest, SHAP) |
| `src/self_healing_aiops/workflow.py` | Điều phối luồng LangGraph 5 tác tử |
| `src/self_healing_aiops/agents.py` | Tác tử 2 (Ollama) & Tác tử 3 (đề xuất theo policy) |
| `src/self_healing_aiops/guardian.py` | Tác tử 4 (kiểm tra logic & chống ảo giác) |
| `src/self_healing_aiops/policy.py` | Tác tử 5 (kiểm tra `policy.yaml` & ghi audit `dry-run`) |
| `src/self_healing_aiops/notifier.py` | Định dạng tin nhắn tiếng Việt & gửi Telegram Bot |
| `tools/thu_du_lieu_live.py` | Thu telemetry qua SSH từ 3 VM, chạy live 24/7 (`watch`) và kích hoạt 5 tác tử |
| `train.py` | Huấn luyện lại `models/anomaly_model_live.joblib` từ dữ liệu sa bàn |
| `configs/policy.yaml` | Danh sách hành động được phép (allowlist) |
| `tests/` | Bộ 15 unit test kiểm tra toàn bộ pipeline |

---

## 3. Các lệnh hay dùng nhất

Mở PowerShell tại `D:\Docxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\học máy\DỰ ÁN\code`:

### Kiểm tra hệ thống (Unit Tests)
```powershell
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

### Huấn luyện lại mô hình Agent 1
```powershell
..\.venv\Scripts\python.exe .\train.py --data "data\raw\normal_01\data sa bàn" --artifact models\anomaly_model_live.joblib --joblib-only
```

### Chạy giám sát 24/7 + Cảnh báo Telegram
*(Đảm bảo 3 VM đang bật, SSH không hỏi mật khẩu, và Ollama đang chạy trên máy Windows).*
```powershell
$env:TELEGRAM_BOT_TOKEN = "DAN_TOKEN_BOT"
$env:TELEGRAM_CHAT_ID   = "DAN_CHAT_ID"

while ($true) {
  ..\.venv\Scripts\python.exe .\tools\thu_du_lieu_live.py WATCH_24_7 watch --live-model models\anomaly_model_live.joblib --live-agent --anomaly-streak 3
  if ($LASTEXITCODE -eq 0) { break }
  Start-Sleep -Seconds 5
}
```

### Tạo sự cố thử nghiệm trên VM3 (Kali)
- **BruteForce SSH (30s):**
  ```bash
  end=$(($(date +%s)+30)); while [ $(date +%s) -lt $end ]; do ssh -o BatchMode=yes -o ConnectTimeout=3 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null aiops_test@192.168.10.10 exit >/dev/null 2>&1; sleep 0.3; done
  ```
- **Chiếm dụng băng thông (30s — VM2 cần chạy `iperf3 -s`):**
  ```bash
  iperf3 -c 192.168.10.10 -b 20M -t 30
  ```
- **Suy hao đường truyền (30s):**
  ```bash
  sudo tc qdisc replace dev eth0 root netem delay 80ms loss 3%; sleep 30; sudo tc qdisc del dev eth0 root
  ```

---

## 4. Kế hoạch chốt "Ít mà chất" (4 lớp chuẩn đề xuất)
1. **Long (Hạ tầng & Thu mẫu):** Nối `ens38` (`192.168.10.254/24`) + `ip_forward=1` trên VM1, chuyển VM3 sang subnet khác (`192.168.64.20` trên VMnet1) để traffic đi qua VM1 thật, rồi dùng `--save-all` thu đủ các mức cường độ (Normal `0.5M/2M/8M`, Bandwidth `10M/15M/40M`, ISP `30ms/100ms/200ms`, Brute `--brute-sleep 0.5` và `0.15`) và chạy đủ 12 lượt demo đầu-cuối.
2. **Linh (ML & Đối chứng):** Dùng các CSV mới chạy lại `train.py`, `tools/test_all.py` và `tools/benchmark_models.py` (giữ UNSW-NB15 làm nhánh benchmark song song).
3. **Sơn (5 Agent, Ollama & Demo):** Chạy `tools/ablation_guardian.py`, mở `tools/dashboard.py` + `WATCH_24_7 watch` báo Telegram tiếng Việt `UTC+7`.
