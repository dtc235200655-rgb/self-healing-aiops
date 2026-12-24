# Schema dữ liệu chung v3 — bổ sung Kali probe

Tên cột và đơn vị dưới đây phản ánh các xác nhận của Linh: memory VM2 là MiB, các capture `normal_01`/`normal_02` là các lần thu riêng, counter mạng Linux/Windows cùng ngữ nghĩa nên được chuyển thành tốc độ theo thời gian, và RTT/packet loss được đo từ Kali trên interface lab. Dữ liệu gốc không bị ghi đè.

## Cột chung

| Cột | Kiểu/đơn vị | Bắt buộc | Ý nghĩa |
|---|---|---:|---|
| `timestamp_utc` | ISO 8601, UTC | Có | Thời điểm lấy mẫu |
| `session_id` | Chuỗi | Có | ID duy nhất cho một lần chạy kịch bản |
| `vm_id` | Chuỗi: `VM1`, `VM2`, `VM3` | Có | Máy ghi mẫu, không phải nhãn |
| `label` | Enum chuỗi | Có | `Normal`, `ISP_Degradation`, `Bandwidth_Hog`, `BruteForce_Scan` |
| `cpu_pct` | Số, % | Feature | CPU utilization |
| `load_1m` | Số, load average | Feature | Load trung bình 1 phút; không thay thế `cpu_pct` |
| `memory_available_mib` | Số, MiB | Feature | Bộ nhớ khả dụng |
| `rtt_ms` | Số, ms | Feature | RTT trung bình của các ping nhận được trong cửa sổ một giây; không có phản hồi thì để trống |
| `packet_loss_pct` | Số, % | Feature | Tỷ lệ ping mất trong cửa sổ một giây, từ 0 đến 100 |
| `rx_bytes_per_second`, `tx_bytes_per_second` | Số, byte/s | Feature | Tốc độ nhận/gửi từ delta counter và elapsed seconds |
| `rx_packets_per_second`, `tx_packets_per_second` | Số, packet/s | Feature | Tốc độ packet; VM2 không có counter nguồn |

Feature máy không thu thập được để trống (`null`/NaN), **không điền 0**. Mẫu đầu tiên trong mỗi session và interval có counter reset không có rate; summary chuẩn hóa báo số lần reset theo file/counter.

## Mapping hiện tại

- **VM1 và VM3:** `load1` → `load_1m`; `mem_available_kb / 1024` → `memory_available_mib`; counter `/proc/net/dev` → delta/thời gian thành byte/s và packet/s; không có `cpu_pct`.
- **VM2:** `cpu_pct` giữ nguyên; `available_memory_mb` → `memory_available_mib` (đơn vị MiB đã xác nhận); counter tổng Windows → delta/thời gian thành byte/s; không có `load_1m` và packet counter.
- **Kali lab probe:** `tools/collect_kali_probe.py` gửi 5 ping/giây qua interface chỉ định; mỗi cửa sổ một giây ghi RTT trung bình các phản hồi và phần trăm probe mất. CSV probe dùng `ts`, `session_id`, `label`, `probe_rtt_ms`, `probe_packet_loss_pct` và được ghép vào telemetry cùng `session_id` theo timestamp gần nhất, với giới hạn sai lệch tối thiểu một giây hoặc nửa tổng chu kỳ lấy mẫu.
- Rate được tính riêng theo thời gian trong từng session, không lấy delta qua ranh giới session. Counter giảm là reset: interval đó để trống và được đếm trong summary, không tạo rate âm.

## Session và nhãn

`session_id` xác định một lần chạy kịch bản chung cho các VM; cùng lần chạy dùng chung ID, lần lặp lại dùng ID mới. Linh xác nhận mỗi file trong các capture `normal_01` và `normal_02` là một lần thu riêng, nên mỗi capture cần ID riêng (ví dụ `normal_02_VM1`, `normal_02_VM2`, `normal_02_VM3`), không gộp theo tên scenario. `vm_id` là metadata, không phải feature. Mỗi session chỉ có một label trong bốn giá trị enum trên.

Các capture riêng không tạo session đủ ba VM nên không đạt collection gate. Dữ liệu gốc không bị sửa đổi.

Ngưỡng thu thập/evaluation gate: **7 session độc lập cho mỗi nhãn**, **ít nhất 120 mẫu cho mỗi VM trong mỗi session**, đủ cả ba VM trong mỗi session, và timestamp của các VM có khoảng giao nhau. Tổng mục tiêu là 28 session. Với split thời gian hiện tại, 28 session tạo 19 train / 4 validation / 5 test; mỗi nhãn phải xuất hiện trong cả ba split. Đây là ngưỡng vận hành để có độ phủ lớp trong từng split, không phải bảo đảm chất lượng thống kê.

## Kiểm tra sau khi chuẩn hóa

Chuẩn hóa thành một CSV chung (với `--separate-captures` cho các capture riêng ở trên):

```powershell
.\.venv\Scripts\python.exe -m self_healing_aiops.cli validate-data --csv data\labeled.csv --time-column timestamp_utc
```

Validator collection gate (các capture riêng hiện tại dự kiến chưa đạt vì thiếu VM ở mỗi session, thiếu session/nhãn):

```powershell
.\.venv\Scripts\python.exe tools\validate_collection.py --csv data\labeled.csv
```

Gate đạt khi mỗi nhãn có ít nhất 7 session, mỗi session có ít nhất 120 mẫu từ từng VM, session chỉ có một nhãn, timestamp các VM giao nhau, mọi hàng có packet loss và mỗi VM/session có ít nhất một RTT hợp lệ, đồng thời mọi nhãn có mặt trong train/validation/test. Lệnh trả mã `0` khi đạt, mã `2` khi chưa đạt. `validate-data` vẫn dùng để kiểm tra điều kiện huấn luyện cơ bản.

## Tình trạng dữ liệu hiện có

Sáu capture hiện có (`normal_01` và `normal_02`, một capture cho mỗi VM mỗi lần thu) đều có 120 mẫu và nhãn `Normal`; chúng được gán sáu session riêng, chưa có RTT/packet loss. Không capture nào có đủ ba VM, và các timestamp không tạo khoảng giao nhau của cả ba máy trong mỗi lần thu. Collection gate vẫn chưa đạt: `Normal` có 6 session thay vì 7, các session thiếu hai VM và probe features, và ba nhãn còn lại chưa có dữ liệu. Không huấn luyện.
