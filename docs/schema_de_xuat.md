# Schema dữ liệu chung v2 — đã xác nhận

Tên cột và đơn vị dưới đây phản ánh các xác nhận của Linh: memory VM2 là MiB, ba file `normal_01` là ba lần thu riêng, và counter mạng Linux/Windows cùng ngữ nghĩa nên được chuyển thành tốc độ theo thời gian. Dữ liệu gốc không bị ghi đè.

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
| `rx_bytes_per_second`, `tx_bytes_per_second` | Số, byte/s | Feature | Tốc độ nhận/gửi từ delta counter và elapsed seconds |
| `rx_packets_per_second`, `tx_packets_per_second` | Số, packet/s | Feature | Tốc độ packet; VM2 không có counter nguồn |

Feature máy không thu thập được để trống (`null`/NaN), **không điền 0**. Mẫu đầu tiên trong mỗi session và interval có counter reset không có rate; summary chuẩn hóa báo số lần reset theo file/counter.

## Mapping hiện tại

- **VM1 và VM3:** `load1` → `load_1m`; `mem_available_kb / 1024` → `memory_available_mib`; counter `/proc/net/dev` → delta/thời gian thành byte/s và packet/s; không có `cpu_pct`.
- **VM2:** `cpu_pct` giữ nguyên; `available_memory_mb` → `memory_available_mib` (đơn vị MiB đã xác nhận); counter tổng Windows → delta/thời gian thành byte/s; không có `load_1m` và packet counter.
- Rate được tính riêng theo thời gian trong từng session, không lấy delta qua ranh giới session. Counter giảm là reset: interval đó để trống và được đếm trong summary, không tạo rate âm.

## Session và nhãn

`session_id` xác định một lần chạy kịch bản chung cho các VM; cùng lần chạy dùng chung ID, lần lặp lại dùng ID mới. Linh xác nhận ba file `normal_01` hiện tại là ba lần thu riêng, nên mỗi capture cần ID riêng (ví dụ `normal_01_vm1`, `normal_01_vm2`, `normal_01_vm3`), không dùng chung `normal_01`. `vm_id` là metadata, không phải feature. Mỗi session chỉ có một label trong bốn giá trị enum trên.

Ba file `normal_01` được xác nhận là ba lần thu riêng; mỗi capture cần ID riêng, chẳng hạn `normal_01_VM1`, `normal_01_VM2`, `normal_01_VM3`. Chúng không tạo session đủ ba VM nên không đạt collection gate. Dữ liệu gốc không bị sửa đổi.

Ngưỡng thu thập/evaluation gate: **7 session độc lập cho mỗi nhãn**, **ít nhất 120 mẫu cho mỗi VM trong mỗi session**, đủ cả ba VM trong mỗi session, và timestamp của các VM có khoảng giao nhau. Tổng mục tiêu là 28 session. Với split thời gian hiện tại, 28 session tạo 19 train / 4 validation / 5 test; mỗi nhãn phải xuất hiện trong cả ba split. Đây là ngưỡng vận hành để có độ phủ lớp trong từng split, không phải bảo đảm chất lượng thống kê.

## Kiểm tra sau khi chuẩn hóa

Chuẩn hóa thành một CSV chung (với `--separate-captures` cho ba file riêng ở trên):

```powershell
.\.venv\Scripts\python.exe -m self_healing_aiops.cli validate-data --csv data\labeled.csv --time-column timestamp_utc
```

Validator collection gate (các capture riêng hiện tại dự kiến chưa đạt vì thiếu VM ở mỗi session, thiếu session/nhãn):

```powershell
.\.venv\Scripts\python.exe tools\validate_collection.py --csv data\labeled.csv
```

Gate đạt khi mỗi nhãn có ít nhất 7 session, mỗi session có ít nhất 120 mẫu từ từng VM, session chỉ có một nhãn, timestamp các VM giao nhau và mọi nhãn có mặt trong train/validation/test. Lệnh trả mã `0` khi đạt, mã `2` khi chưa đạt. `validate-data` vẫn dùng để kiểm tra điều kiện huấn luyện cơ bản.

## Tình trạng dữ liệu hiện có

Ba file hiện tại đều chỉ có nhãn `Normal` và cùng giá trị tên `normal_01`, nhưng Linh xác nhận đây là ba lần thu riêng. Mỗi capture cần session ID riêng; với cách chia đó, không capture nào có đủ ba VM theo gate. VM1 không giao thời gian với VM2/VM3; VM2 và VM3 có khoảng giao nhau. Dữ liệu hiện tại không đủ lớp/phiên để huấn luyện.
