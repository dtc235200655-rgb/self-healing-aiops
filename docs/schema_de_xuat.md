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

`session_id` xác định một lần chạy kịch bản chung cho các VM; cùng lần chạy dùng chung ID, lần lặp lại dùng ID mới. Linh xác nhận mỗi file trong các capture `normal_01` và `normal_02` là một lần thu riêng, nên mỗi capture cần ID riêng (ví dụ `normal_02_VM1`, `normal_02_VM2`, `normal_02_VM3`), không gộp theo tên scenario. `vm_id` là metadata, không phải feature. CSV canonical của collection gate yêu cầu mỗi session một label.

Các capture riêng không tạo session đủ ba VM nên không đạt collection gate. Dữ liệu gốc không bị sửa đổi.

Collection gate hiện được `tools/validate_collection.py` kiểm tra với **ít nhất 4 session cho mỗi nhãn**, **120 mẫu cho mỗi VM/session**, đủ cả ba VM trong mỗi session, timestamp giao nhau, probe phủ ít nhất 80% và mọi nhãn có trong cả ba split. Đây không phải điều kiện bắt buộc cho demo pilot. Để đánh giá nghiên cứu ổn định hơn, nên hướng tới ít nhất 7 session độc lập/nhãn; theo splitter hiện tại, 28 session (7/nhãn) tạo 16 train / 4 validation / 8 test. Các ngưỡng này không bảo đảm ý nghĩa thống kê.

## Kiểm tra sau khi chuẩn hóa

Chuẩn hóa thành một CSV chung (với `--separate-captures` cho các capture riêng ở trên):

```powershell
.\.venv\Scripts\python.exe -m self_healing_aiops.cli validate-data --csv data\labeled.csv --time-column timestamp_utc
```

Validator collection gate (các capture riêng hiện tại dự kiến chưa đạt vì thiếu VM ở mỗi session, thiếu session/nhãn):

```powershell
.\.venv\Scripts\python.exe tools\validate_collection.py --csv data\labeled.csv
```

Gate đạt khi mỗi nhãn có ít nhất 4 session, mỗi session có ít nhất 120 mẫu từ từng VM, session chỉ có một nhãn, timestamp các VM giao nhau, packet loss phủ ít nhất 80% mẫu và mỗi VM/session có ít nhất một RTT hợp lệ, đồng thời mọi nhãn có mặt trong train/validation/test. Lệnh trả mã `0` khi đạt, mã `2` khi chưa đạt. `validate-data` vẫn dùng để kiểm tra điều kiện huấn luyện cơ bản.

## Snapshot canonical cũ trước 12 session mới

`data/labeled.csv` vẫn là snapshot sáu capture Normal cũ (120 mẫu/capture, mỗi capture là một session một VM, chưa có RTT/packet loss). Bộ nối rộng hơn `data/labeled_with_bw011.csv` có 6 session Normal, 1 ISP_Degradation và 3 Bandwidth_Hog. Bốn file `BW_012` bổ sung một session Bandwidth_Hog phối hợp: 150 mẫu probe, 150 VM1, 168 VM2 và 150 VM3. Sau chuẩn hóa/gộp, tổng là 11 session: Normal 6, ISP_Degradation 1, Bandwidth_Hog 4; không có BruteForce_Scan.

Đây là snapshot thí nghiệm cũ, không phải nguồn/artifact pilot hiện tại. Ở snapshot này, ISP_Degradation chỉ có trong train; test không có session ISP hay BruteForce, và probe `BW_012` chỉ ghép 47/150 mẫu VM1, 68/168 VM2 và 69/150 VM3. Vì vậy kết quả của nó không phải đánh giá tổng quát hóa.

CIC-IDS2017 là baseline riêng. Chỉ gộp với lab sau khi xác định và kiểm thử mapping chung cho feature, đơn vị và label; không xem nhãn CIC tương tự tên là tương đương với kịch bản lab.

## Pilot từ session export gộp

Các file `ISP_001..003`, `NM_001..003`, `BW_013..015` và `BF_001..003` là schema nguồn riêng: một hàng mỗi thời điểm với metric của cả ba VM. Chúng được chuẩn hóa bằng `tools/prepare_lab_sessions.py` thành `data/lab_sessions_pilot.csv`, không trộn với CSV canonical nhiều hàng/VM.

| Feature pilot | Mapping/đơn vị |
|---|---|
| `probe_rtt_ms` | RTT probe, ms |
| `probe_lost` | Cờ mất probe 0/1; giữ nguyên, không coi là phần trăm |
| `vm1/2/3_rx_bytes_per_second`, `vm1/2/3_tx_bytes_per_second` | Rate nguồn đã tính sẵn, byte/s |
| `vm1/3_load_1m` | Load 1 phút |
| `vm1/3_memory_available_mib` | Nguồn KB chia 1024 |
| `vm2_cpu_pct`, `vm2_memory_available_mib` | CPU %, memory nguồn MB được giữ theo MiB |
| `failed_login_10s` | Giá trị đếm từ nguồn trong cửa sổ 10 giây |

Ba session ISP, BW và BF mỗi session có nhãn Normal ở hai đầu và nhãn tấn công tương ứng ở giữa; ba session NM chỉ có Normal. Splitter giữ toàn bộ session trong cùng một split, nhóm session mixed theo lớp tấn công duy nhất (hoặc Normal nếu chỉ có Normal), rồi sắp thời điểm bắt đầu trong nhóm. Session chứa nhiều lớp tấn công bị từ chối. Với 3 session/kịch bản, mỗi split có một session mỗi kịch bản; vì thế test chỉ có một lần chạy cho từng kịch bản, chưa đủ để suy luận tổng quát hóa.

Pilot chuẩn hóa có 2.304 mẫu, 12 session và đủ bốn lớp: Normal 1.035; mỗi lớp ISP_Degradation, Bandwidth_Hog, BruteForce_Scan có 423 mẫu. Mỗi split có 4 session/768 mẫu: 345 Normal và 141 cho mỗi lớp tấn công. Artifact `models/lab_sessions_pilot.joblib` đạt macro-F1 0,9975 trên test; BruteForce_Scan có 141 mẫu test, F1 0,9929. Đây chỉ là kết quả minh họa trên một session test cho mỗi kịch bản; các cửa sổ trong session có tương quan, nên không tuyên bố độ chính xác ngoài lab. CIC-IDS2017 vẫn là baseline riêng.
