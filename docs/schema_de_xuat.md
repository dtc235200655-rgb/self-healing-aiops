# Schema dữ liệu chung — trạng thái chốt một phần

**Đã chốt:** danh sách cột chung bên dưới.
**Đang chờ Linh xác nhận:** mapping/đơn vị nguồn từng VM, quy tắc session dùng chung giữa các VM, và số session/mẫu tối thiểu theo từng nhãn. Chưa chuẩn hóa, gộp hoặc huấn luyện dữ liệu cho đến khi các mục này được xác nhận.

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
| `rx_bytes_counter`, `tx_bytes_counter` | Số, byte | Feature | Bộ đếm byte nhận/gửi |
| `rx_packets_counter`, `tx_packets_counter` | Số, packet | Feature | Bộ đếm packet nhận/gửi |

Feature máy không thu thập được để trống (`null`/NaN), **không điền 0**.

## Mapping hiện tại

- **VM1 và VM3:** `load1` → `load_1m`; `mem_available_kb / 1024` → `memory_available_mib`; `rx_bytes`, `tx_bytes`, `rx_packets`, `tx_packets` → các cột counter chung; không có `cpu_pct`.
- **VM2:** `cpu_pct` giữ nguyên; `rx_bytes_total`, `tx_bytes_total` → byte counter chung; không có `load_1m` và packet counter. Cần xác nhận `available_memory_mb` đang tính theo MiB trước khi map sang `memory_available_mib`.
- Các cột mạng VM1/VM3 hiện không có hậu tố `_total`; nhờ Linh xác nhận chúng là counter tích lũy để dùng chung với VM2.

## Session và nhãn

`session_id` là một lần chạy kịch bản; các VM tham gia cùng lần chạy dùng chung ID, lần chạy lặp lại dùng ID mới. Nhãn chỉ dùng bốn giá trị enum trên.

Validator hiện yêu cầu tối thiểu **4 session tổng cộng** để chia train/validation/test và ít nhất **2 nhãn trong train**. Code chưa quy định số session/mẫu tối thiểu riêng cho từng nhãn; nhờ Linh chốt mức đó trước khi thu tiếp. Để đo metric theo lớp, mỗi nhãn cần có mẫu trong train và test.

## Kiểm tra sau khi chuẩn hóa

Sau khi chuẩn hóa thành một CSV chung:

```powershell
.\.venv\Scripts\python.exe -m self_healing_aiops.cli validate-data --csv data\labeled.csv --time-column timestamp_utc
```

Điều kiện tối thiểu để validator báo `trainable: true`: timestamp/session/label hợp lệ, có feature số, ít nhất 4 session và ít nhất 2 nhãn trong train. Lệnh trả mã `0` khi đạt điều kiện này, mã `2` khi chưa đạt; vẫn cần xem cảnh báo độ phủ từng nhãn ở các split.

## Tình trạng dữ liệu hiện có

Ba file hiện tại đều chỉ có nhãn `Normal`. Chúng còn có cùng `session_id=normal_01` nhưng khoảng thời gian ghi khác nhau, nên cần xác nhận ID đó là cùng một lần chạy hay ba lần capture riêng. Chưa gộp hoặc huấn luyện cho đến khi thống nhất các điểm trên.
