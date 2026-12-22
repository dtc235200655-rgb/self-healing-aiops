# Schema dữ liệu chung — cần xác nhận ngữ nghĩa nguồn

Danh sách cột và ngưỡng thu thập đã được chốt. Linh đã xác nhận đơn vị memory VM2 và ý nghĩa session của ba file hiện tại; mapping counter mạng vẫn chờ xác nhận trước khi hoàn tất schema hoặc huấn luyện. Dữ liệu gốc không bị ghi đè.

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
| `rx_bytes_counter`, `tx_bytes_counter` | Số, byte | Counter thô; chưa chốt làm feature | Bộ đếm byte nhận/gửi |
| `rx_packets_counter`, `tx_packets_counter` | Số, packet | Counter thô; chưa chốt làm feature | Bộ đếm packet nhận/gửi |

Feature máy không thu thập được để trống (`null`/NaN), **không điền 0**.

## Mapping hiện tại

- **VM1 và VM3:** `load1` → `load_1m`; `mem_available_kb / 1024` → `memory_available_mib`; `rx_bytes`, `tx_bytes`, `rx_packets`, `tx_packets` → các cột counter chung; không có `cpu_pct`.
- **VM2:** `cpu_pct` giữ nguyên; Linh xác nhận `available_memory_mb` là MiB; `rx_bytes_total`, `tx_bytes_total` là counter Windows; không có `load_1m` và packet counter.
- **Counter mạng:** VM1/VM3 lấy từ `/proc/net/dev`; VM2 lấy counter tổng Windows. Không so sánh trực tiếp giá trị tích lũy giữa hệ điều hành. Sau khi xác nhận cùng nghĩa, tính delta theo thời gian thành byte/s và packet/s; phát hiện counter reset thay vì tạo delta âm.

## Session và nhãn

`session_id` xác định một lần chạy kịch bản chung cho các VM; cùng lần chạy dùng chung ID, lần lặp lại dùng ID mới. Linh xác nhận ba file `normal_01` hiện tại là ba lần thu riêng, nên mỗi capture cần ID riêng (ví dụ `normal_01_vm1`, `normal_01_vm2`, `normal_01_vm3`), không dùng chung `normal_01`. `vm_id` là metadata, không phải feature. Mỗi session chỉ có một label trong bốn giá trị enum trên.

### Cần Linh xác nhận trước khi gộp hoặc huấn luyện

1. VM1/VM3 lấy counter mạng từ `/proc/net/dev`, VM2 lấy counter tổng Windows. Xác nhận chúng cùng ngữ nghĩa và chọn biểu diễn feature so sánh được (khuyến nghị delta theo thời gian thành byte/s; packet/s chỉ khi có counter packet tương ứng). Counter reset phải được phát hiện, không chuyển thành delta âm.

Linh đã xác nhận `available_memory_mb` của VM2 là MiB và ba file `normal_01` là ba lần thu riêng. Ba capture không tạo session đủ ba VM; ngoài ra các khoảng timestamp không giao nhau giữa cả ba máy. Cho tới khi counter được chốt, `data\labeled.csv` hiện tại (đang gán chung `normal_01`) vẫn chỉ là bản tạm; không gộp lại hoặc huấn luyện.

Ngưỡng thu thập/evaluation gate: **7 session độc lập cho mỗi nhãn**, **ít nhất 120 mẫu cho mỗi VM trong mỗi session**, đủ cả ba VM trong mỗi session, và timestamp của các VM có khoảng giao nhau. Tổng mục tiêu là 28 session. Với split thời gian hiện tại, 28 session tạo 19 train / 4 validation / 5 test; mỗi nhãn phải xuất hiện trong cả ba split. Đây là ngưỡng vận hành để có độ phủ lớp trong từng split, không phải bảo đảm chất lượng thống kê.

## Kiểm tra sau khi chuẩn hóa

Sau khi chuẩn hóa thành một CSV chung:

```powershell
.\.venv\Scripts\python.exe -m self_healing_aiops.cli validate-data --csv data\labeled.csv --time-column timestamp_utc
```

Validator collection gate:

```powershell
.\.venv\Scripts\python.exe tools\validate_collection.py --csv data\labeled.csv
```

Gate đạt khi mỗi nhãn có ít nhất 7 session, mỗi session có ít nhất 120 mẫu từ từng VM, session chỉ có một nhãn, timestamp các VM giao nhau và mọi nhãn có mặt trong train/validation/test. Lệnh trả mã `0` khi đạt, mã `2` khi chưa đạt. `validate-data` vẫn dùng để kiểm tra điều kiện huấn luyện cơ bản.

## Tình trạng dữ liệu hiện có

Ba file hiện tại đều chỉ có nhãn `Normal` và cùng giá trị tên `normal_01`, nhưng Linh xác nhận đây là ba lần thu riêng. Mỗi capture cần session ID riêng; với cách chia đó, không capture nào có đủ ba VM theo gate. Thời gian VM1 cũng không giao với VM2/VM3. Dữ liệu hiện tại không đủ lớp/phiên để huấn luyện.
