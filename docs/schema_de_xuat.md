# Schema dữ liệu chung — cần xác nhận ngữ nghĩa nguồn

Danh sách cột và ngưỡng thu thập đã được chốt. Trước khi coi mapping là cuối cùng hoặc chuẩn hóa dữ liệu để huấn luyện, Linh cần xác nhận ba điểm về counter mạng, đơn vị memory VM2 và ý nghĩa session bên dưới. Dữ liệu gốc không bị ghi đè.

## Cột chung

| Cột | Kiểu/đơn vị | Bắt buộc | Ý nghĩa |
|---|---|---:|---|
| `timestamp_utc` | ISO 8601, UTC | Có | Thời điểm lấy mẫu |
| `session_id` | Chuỗi | Có | ID duy nhất cho một lần chạy kịch bản |
| `vm_id` | Chuỗi: `VM1`, `VM2`, `VM3` | Có | Máy ghi mẫu, không phải nhãn |
| `label` | Enum chuỗi | Có | `Normal`, `ISP_Degradation`, `Bandwidth_Hog`, `BruteForce_Scan` |
| `cpu_pct` | Số, % | Feature | CPU utilization |
| `load_1m` | Số, load average | Feature | Load trung bình 1 phút; không thay thế `cpu_pct` |
| `memory_available_mib` | Số, MiB | Feature, mapping VM2 chờ xác nhận | Bộ nhớ khả dụng |
| `rx_bytes_counter`, `tx_bytes_counter` | Số, byte | Counter thô; chưa chốt làm feature | Bộ đếm byte nhận/gửi |
| `rx_packets_counter`, `tx_packets_counter` | Số, packet | Counter thô; chưa chốt làm feature | Bộ đếm packet nhận/gửi |

Feature máy không thu thập được để trống (`null`/NaN), **không điền 0**.

## Mapping hiện tại

- **VM1 và VM3:** `load1` → `load_1m`; `mem_available_kb / 1024` → `memory_available_mib`; `rx_bytes`, `tx_bytes`, `rx_packets`, `tx_packets` → các cột counter chung; không có `cpu_pct`.
- **VM2:** `cpu_pct` giữ nguyên; `available_memory_mb` chỉ được map trực tiếp sang MiB nếu Linh xác nhận đơn vị; `rx_bytes_total`, `tx_bytes_total` là counter Windows; không có `load_1m` và packet counter.
- **Counter mạng:** VM1/VM3 lấy từ `/proc/net/dev`; VM2 lấy counter tổng Windows. Không so sánh trực tiếp giá trị tích lũy giữa hệ điều hành. Sau khi xác nhận cùng nghĩa, tính delta theo thời gian thành byte/s và packet/s; phát hiện counter reset thay vì tạo delta âm.

## Session và nhãn

`session_id` xác định một lần chạy kịch bản chung cho các VM; cùng lần chạy dùng chung ID, lần lặp lại dùng ID mới. `vm_id` là metadata, không phải feature. Mỗi session chỉ có một label trong bốn giá trị enum trên.

### Cần Linh xác nhận trước khi gộp hoặc huấn luyện

1. VM1/VM3 lấy counter mạng từ `/proc/net/dev`, VM2 lấy counter tổng Windows. Xác nhận chúng cùng ngữ nghĩa và chọn biểu diễn feature so sánh được (khuyến nghị delta theo thời gian thành byte/s; packet/s chỉ khi có counter packet tương ứng). Counter reset phải được phát hiện, không chuyển thành delta âm.
2. Xác nhận `available_memory_mb` của VM2 thực sự là MiB trước khi map sang `memory_available_mib`; nếu là MB thập phân cần đổi đơn vị.
3. Xác nhận ba file cùng ghi `normal_01` là một lần chạy phối hợp hay ba lần thu riêng. Chỉ gán chung `session_id` khi cùng một kịch bản phối hợp; nếu thu riêng, mỗi capture/run cần ID riêng. Ba file hiện không có khoảng timestamp giao nhau.

Cho tới khi có xác nhận, mapping/chuẩn hóa hiện tại chỉ là tạm; không coi `data\labeled.csv` hiện có là dữ liệu thực nghiệm chính thức, không gộp lại, huấn luyện hoặc thu thêm phiên theo các feature này.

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

Ba file hiện tại đều chỉ có nhãn `Normal` và cùng giá trị tên `normal_01`, nhưng chưa xác nhận đây là một lần chạy chung hay ba lần thu riêng. Các khoảng timestamp không giao nhau; dù cách gán session nào được xác nhận, collection gate hiện tại vẫn chưa đạt. Dữ liệu này không đủ lớp/phiên để huấn luyện.
