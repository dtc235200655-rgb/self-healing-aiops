# Báo cáo kiểm chứng Hạ tầng VM1 Router & Thực nghiệm VM1-routed

Tài liệu tổng hợp thông số xác thực định tuyến xuyên qua **VM1 Router**, dữ liệu thu thập `VM1-routed`, kết quả huấn luyện/đánh giá và chuỗi `12` lượt demo đầu-cuối để ghép trực tiếp vào báo cáo dự án.

---

## 1. Kiểm chứng định tuyến qua VM1 Router
Nguồn kiểm chứng: `reports/logs/verify_vm1_router.log` và `data/raw/vm1_routed/VM1_BW_003.csv`.

- **Kết nối quản trị SSH:** Kiểm tra tới cả 3 máy ảo `VM1` (`son002@192.168.226.133`), `VM2` (`Administrator@192.168.10.10`) và `VM3` (`nhom01@192.168.226.20`) đều trả về `OK`.
- **Cấu hình Router trên VM1:** `net.ipv4.ip_forward = 1`; giao diện LAN `ens38` trạng thái `UP` với địa chỉ `192.168.10.254/24`.
- **Định tuyến `VM3 -> VM2`:** Lệnh `ip route get 192.168.10.10` trên VM3 xác nhận đường đi `192.168.10.10 via 192.168.226.133 dev eth0 src 192.168.226.20` (qua gateway VM1).
- **Lưu lượng thực tế xuyên qua VM1:** Trong phiên tải cao `VM1_BW_003` (`40M`, `data/raw/vm1_routed/VM1_BW_003.csv`), bộ đếm `vm1_tx_bytes_rate` trên VM1 tăng từ `97–98 B/s` (mức nền) lên tối đa **`7.814.350 B/s` (~`7,81 MB/s`)**, đồng bộ với lưu lượng nhận `vm2_rx_bytes_rate` (`~5,26 MB/s`) trên VM2.
- **Dịch vụ LLM cục bộ:** Ollama trả về HTTP `200 OK`. *(Ghi chú: giá trị `TTL = 127` được quan sát trực tiếp trên terminal khi kiểm tra ping từ VM3 sang VM2, không ghi vào log của `verify_vm1_router.py`).*

---

## 2. Bộ dữ liệu huấn luyện thu qua VM1 (`data/raw/vm1_routed/`)
Tổng cộng **12 phiên**, mỗi phiên **32 mẫu** (`1 Hz`), tổng **384 mẫu** (gồm `213` mẫu `Normal` và `57` mẫu cho mỗi nhãn sự cố `ISP_Degradation`, `BruteForce_Scan`, `Bandwidth_Hog`; mỗi phiên sự cố gồm `19` mẫu sự cố và `13` mẫu `Normal`):

| Tập dữ liệu | `Normal` (`NM`) | `ISP_Degradation` (`ISP`) | `BruteForce_Scan` (`BF`) | `Bandwidth_Hog` (`BW`) |
|---|---|---|---|---|
| **Train (`VM1_*_001`)** | `--rate 3M` | `delay 80 ms`, loss `3%` | `--brute-sleep 0.3` | `--rate 20M` |
| **Validation (`VM1_*_002`)** | `--rate 1M` | `delay 45 ms`, loss `1%` | `--brute-sleep 0.5` | `--rate 30M` |
| **Test (`VM1_*_003`)** | `--rate 5M` | `delay 150 ms`, loss `5%` | `--brute-sleep 0.2` | `--rate 40M` |

---

## 3. Tổng hợp đánh giá mô hình & 12 lượt Demo đầu-cuối
- **Theo log huấn luyện (`reports/logs/train_vm1_routed.log`):**
  - Validation (`123` mẫu): `Accuracy = 94,3%`, `Macro-F1 = 0,927`.
  - Test đã lọc biên (`123` mẫu): `Accuracy = 98,4%`, `Macro-F1 = 0,979`.
  - Test chưa lọc (`128` mẫu): `Accuracy = 98,4%`, `Macro-F1 = 0,979` (`Macro Recall = 0,983`).
- **Theo kiểm thử tổng hợp (`reports/logs/test_all.log`):** `123` mẫu test sa bàn đạt `Accuracy = 98,37%`, `Macro-F1 = 0,9785`.
- **Theo bảng đối chứng riêng (`reports/benchmark_models.md`):** Cấu hình `LightGBM (60 temporal + Calibration)` chạy không dùng callback early-stopping của `train.py` đạt `Accuracy = 97,56%`, `Macro-F1 = 0,9705` (đặt tách bảng với `train.py` vì khác thiết lập huấn luyện).
- **12 lượt demo đầu-cuối (`reports/demo_12_runs.md`, mỗi lượt `25` mẫu CSV):**
  - `Normal` (`4/4` lượt): khớp nhãn pha `100,0%`, không sinh cảnh báo giả (`no action`).
  - `ISP_Degradation` mức cao (`2/2` lượt): khớp pha `100,0%`, đề xuất `collect_diagnostics`, `Guardian = True`, `execution = dry_run` (`executed = false`).
  - `ISP_Degradation` mức thấp (`2` lượt): khớp pha `93,8%` và `100,0%`; `1` lượt đạt `dry_run`, `1` lượt bị **Guardian chặn hợp lệ** (`Guardian = False`) do phản hồi LLM trả chuỗi `"null"` thiếu bằng chứng thiết bị/IP.
  - `BruteForce_Scan` mức cao (`0.2s`, `2/2` lượt): khớp pha `100,0%`, đề xuất `collect_diagnostics` ở chế độ `dry_run` (`executed = false`).
  - `BruteForce_Scan` mức thấp (`0.5s`, `2/2` lượt): khớp pha `37,5%`, chưa vượt ngưỡng tin cậy `0,55` (không kích hoạt agent) — ghi nhận là giới hạn với tấn công nhịp chậm.
