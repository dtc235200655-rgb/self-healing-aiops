# Self-Healing AIOps MVP

MVP theo báo cáo: LightGBM đa lớp (kèm đặc trưng thời gian 10 mẫu, Calibration & Isolation Forest), `predict_proba`, giải thích SHAP top 3, RCA cục bộ qua Ollama, Guardian có tối đa một lần phản hồi, YAML allowlist ở chế độ `dry-run`, cảnh báo Telegram tiếng Việt và Web Dashboard 5 tác tử. Collector `tools/thu_du_lieu_live.py` chỉ dùng SSH để đọc telemetry (read-only); mọi hành động tự động sửa mạng/thực thi lệnh lên VM đều chưa được bật.

## Môi trường

Khuyến nghị Python 3.14 stable. Python 3.15.0a5 hiện có trên máy là bản alpha; các wheel NumPy và Pydantic cài được nhưng không nạp được do không tương thích ABI. Tạo/cập nhật `.venv` bằng Python 3.14 và cài các phụ thuộc:

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e .
```

Chạy kiểm thử:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Huấn luyện và đánh giá

CSV cần có `timestamp`, `session_id`, `label` và ít nhất một cột telemetry dạng số. Session luôn được giữ trọn trong một split. Session chỉ có Normal được xếp vào nhóm Normal; session có Normal và một lớp tấn công được xếp theo lớp tấn công để chia nhóm. Session trộn nhiều lớp tấn công bị từ chối. Trong từng nhóm, session được sắp theo thời điểm bắt đầu; đây là holdout theo thời gian trong từng nhóm, không phải một mốc thời gian toàn cục. Mô hình chỉ fit trên train; macro-F1, precision/recall, confusion matrix và số mẫu test được in ra. Giá trị thiếu ở feature được LightGBM xử lý như missing; hàng thiếu nhãn, phiên hoặc timestamp bị loại.

Nếu tên cột thời gian trong CSV khác `timestamp` (ví dụ `timestamp_utc`), truyền tên cột qua `--time-column` cho cả `validate-data` và `train`.

### Schema telemetry chung v2 (đã xác nhận)

Schema là hợp đồng quy định tên trường, kiểu dữ liệu, đơn vị và ý nghĩa để các VM có thể ghi dữ liệu nhất quán. CSV đã chuẩn hóa dùng các cột:

| Cột | Kiểu / đơn vị | Ý nghĩa |
| --- | --- | --- |
| `timestamp_utc` | ISO 8601, UTC | Thời điểm lấy mẫu |
| `session_id` | chuỗi | Mã duy nhất của một lần chạy kịch bản; dùng để chia tập và giữ các mẫu cùng lần chạy trong một split |
| `vm_id` | chuỗi (`VM1`, `VM2`, `VM3`) | Máy phát sinh mẫu; metadata, không phải nhãn |
| `label` | chuỗi enum | `Normal`, `ISP_Degradation`, `Bandwidth_Hog` hoặc `BruteForce_Scan` |
| `cpu_pct` | số, % | Mức sử dụng CPU; không suy ra từ `load1` |
| `load_1m` | số, load average | Load trung bình 1 phút; không tương đương phần trăm CPU |
| `memory_available_mib` | số, MiB | Dung lượng bộ nhớ khả dụng |
| `rtt_ms` | số, ms | RTT trung bình các ping nhận được trong cửa sổ một giây; không có phản hồi thì để trống |
| `packet_loss_pct` | số, % | Tỷ lệ ping mất trong cửa sổ một giây, từ 0 đến 100 |
| `rx_bytes_per_second` / `tx_bytes_per_second` | số, byte/s | Tốc độ byte tính từ delta counter và thời gian thực |
| `rx_packets_per_second` / `tx_packets_per_second` | số, packet/s | Tốc độ packet; VM2 không thu packet counter nên để trống |

Metric VM không thu thập được phải để trống (`null`/NaN), không điền `0` và không tự tạo giá trị. `mem_available_kb` của VM1/VM3 chia `1024` để ra MiB; Linh xác nhận `available_memory_mb` của VM2 là MiB. Linh cũng xác nhận counter mạng Linux/Windows cùng ngữ nghĩa; normalizer chuyển delta counter chia cho elapsed seconds thành rate. Mẫu đầu tiên của mỗi session và khoảng có counter reset được để trống; reset được báo trong summary.

VM2 cũng chấp nhận export RX-only gồm `bytes_received_total`, `bytes_received_delta` và `rx_bps`. Normalizer tính `rx_bytes_per_second` từ counter tổng `bytes_received_total`; `bytes_received_delta` và `rx_bps` không được dùng làm feature. Các metric CPU, memory và TX không có trong export sẽ để trống, không suy diễn.

Linh xác nhận từng file `normal_01` và `normal_02` là capture riêng; mỗi capture cần một `session_id` riêng. Dùng `--separate-captures` để tạo ID riêng, không gộp các VM thành session phối hợp. `vm_id` là metadata, không phải feature. Gate MVP cần tối thiểu 4 session độc lập/nhãn và 120 mẫu/VM/session. Mỗi session cần đủ ba VM, cùng nhãn, timestamp giao nhau; ít nhất 80% mẫu của từng VM phải ghép được với probe có `packet_loss_pct`. Probe được ghép theo timestamp gần nhất, với tolerance tối thiểu 1 giây (ở nhịp 1 Hz là khoảng ±1 giây). Mọi nhãn mục tiêu phải xuất hiện trong cả train, validation và test.

Chuẩn hóa các CSV nguồn vào bản sao theo schema chung:

```powershell
.\.venv\Scripts\python.exe tools\prepare_telemetry.py `
  --input C:\Users\Linh\Downloads\normal_01_vm1.csv `
  --input C:\Users\Linh\Downloads\normal_01_vm2.csv `
  --input C:\Users\Linh\Downloads\normal_01_vm3.csv `
  --input C:\Users\Linh\Downloads\normal_02_vm1.csv `
  --input C:\Users\Linh\Downloads\normal_02_vm2.csv `
  --input C:\Users\Linh\Downloads\normal_02_vm3.csv `
  --separate-captures `
  --output data\labeled.csv
```

Thu RTT và packet loss từ Kali theo interface lab. Collector gửi 5 ping mỗi giây, tổng hợp RTT trung bình và loss theo cửa sổ một giây; `--interface` buộc ping đi qua NIC lab. Chạy collector đồng thời với các collector VM, cùng `session_id` và `label`:

```bash
python3 tools/collect_kali_probe.py \
  --interface eth0 \
  --target 192.168.10.10 \
  --session-id isp_degradation_01 \
  --label ISP_Degradation \
  --duration-seconds 120 \
  --output data/isp_degradation_01_probe.csv
```

Probe CSV đầu ra dùng các cột `ts`, `session_id`, `label`, `probe_rtt_ms`, `probe_packet_loss_pct` để khớp định dạng probe trong dữ liệu ghép.

Sau khi chép probe CSV và ba CSV telemetry VM vào workspace, ghép probe theo `session_id` và timestamp gần nhất. `--existing` giữ lại dữ liệu đã chuẩn hóa; xuất sang file mới để không ghi đè bản gốc. Ba CSV của một lần chạy phối hợp phải dùng chung session ID và không dùng `--separate-captures`:

```powershell
.\.venv\Scripts\python.exe tools\prepare_telemetry.py `
  --existing data\labeled.csv `
  --input C:\Users\Linh\Downloads\isp_degradation_01_vm1.csv `
  --input C:\Users\Linh\Downloads\isp_degradation_01_vm2.csv `
  --input C:\Users\Linh\Downloads\isp_degradation_01_vm3.csv `
  --probe data\isp_degradation_01_probe.csv `
  --output data\labeled_with_probe.csv
```

Kiểm tra collection gate trước khi train:

```powershell
.\.venv\Scripts\python.exe tools\validate_collection.py --csv data\labeled_with_probe.csv
```

Các capture Normal cũ chưa có RTT/packet loss nên gate sẽ báo thiếu feature ở các session đó; validator không xem giá trị thiếu như số 0. Chỉ dùng capture thiếu probe trong pilot minh họa có ghi rõ giới hạn; không dùng để nghiệm thu vì mô hình có thể học sự thiếu feature thay vì suy giảm mạng.

Kiểm tra mức sẵn sàng của tập dữ liệu trước khi huấn luyện. Báo cáo cho biết số mẫu từng lớp, nhãn thiếu/ngoài phạm vi, feature không phải số, giá trị thiếu và độ phủ từng split. Lệnh trả mã thoát khác 0 nếu dữ liệu chưa đủ phiên hoặc nhãn để huấn luyện.

```powershell
self-healing-aiops validate-data --csv data\labeled.csv
```

```powershell
self-healing-aiops train --csv data\labeled.csv --artifact models\anomaly_model.joblib
```

Chỉ các lớp có trong dữ liệu huấn luyện mới được học. Project hiện có dữ liệu pilot bốn lớp và script `train.py`; artifact tương thích với workflow live được lưu riêng tại `models\anomaly_model_live.joblib`. Pipeline CLI `train` ở trên vẫn dùng split tổng quát, còn `train.py` dùng các session cố định trong `data\raw\normal_01\data sa bàn`.

Với mô hình thử nghiệm khi bộ dữ liệu bốn nhãn chưa đầy đủ, cờ `--pilot` cho phép huấn luyện trên các nhãn quan sát được trong tập train. Nên lưu ra tên artifact riêng; báo cáo sẽ liệt kê các nhãn còn thiếu ở tập train/đánh giá. Artifact pilot không thay thế cho mô hình đủ bốn lớp.

### Pilot lab từ 12 session mới

12 file `ISP_001..003`, `NM_001..003`, `BW_013..015` và `BF_001..003` chứa mỗi file một session 192 mẫu, đã gộp metric VM1/VM2/VM3 cùng probe. Session ISP/BW/BF có 26 mẫu Normal đầu, 141 mẫu tấn công và 25 mẫu Normal cuối; ba session NM chỉ có Normal. `tools\prepare_lab_sessions.py` chuẩn hóa các file này thành một CSV theo thời gian/session, giữ metric của cả ba VM trên cùng hàng và giữ session nguyên vẹn. Bộ này độc lập schema với CSV canonical VM-row cũ; không trộn hai nguồn vào một lượt train.

```powershell
$files = @(
  "C:\Users\Linh\Downloads\ISP\ISP\ISP_001.csv",
  "C:\Users\Linh\Downloads\ISP\ISP\ISP_002.csv",
  "C:\Users\Linh\Downloads\ISP\ISP\ISP_003.csv",
  "C:\Users\Linh\Downloads\NM\NM\NM_001.csv",
  "C:\Users\Linh\Downloads\NM\NM\NM_002.csv",
  "C:\Users\Linh\Downloads\NM\NM\NM_003.csv",
  "C:\Users\Linh\Downloads\BW\BW\BW_013.csv",
  "C:\Users\Linh\Downloads\BW\BW\BW_014.csv",
  "C:\Users\Linh\Downloads\BW\BW\BW_015.csv",
  "C:\Users\Linh\Downloads\BF\BF\BF_001.csv",
  "C:\Users\Linh\Downloads\BF\BF\BF_002.csv",
  "C:\Users\Linh\Downloads\BF\BF\BF_003.csv"
)
$prepareArgs = @("tools\prepare_lab_sessions.py")
foreach ($file in $files) { $prepareArgs += @("--input", $file) }
$prepareArgs += @("--output", "data\lab_sessions_pilot.csv")
.\.venv\Scripts\python.exe @prepareArgs

.\.venv\Scripts\python.exe -m self_healing_aiops.cli validate-data `
  --csv data\lab_sessions_pilot.csv --time-column timestamp_utc
.\.venv\Scripts\python.exe -m self_healing_aiops.cli train `
  --csv data\lab_sessions_pilot.csv --time-column timestamp_utc `
  --pilot --artifact models\lab_sessions_pilot.joblib
```

CSV chuẩn hóa có 2.304 mẫu, 12 session (3 mỗi kịch bản), đủ bốn lớp: Normal 1.035; ISP_Degradation, Bandwidth_Hog và BruteForce_Scan mỗi lớp 423. Mỗi split có 4 session và 768 mẫu: 345 Normal, 141 cho từng lớp tấn công. Các feature gồm RTT, cờ `probe_lost` nguyên trạng (0/1, không diễn giải thành phần trăm), rate mạng, CPU/load, memory khả dụng và `failed_login_10s`; memory Linux đổi KB sang MiB. `scenario` không được dùng làm feature.

Đã huấn luyện artifact `models\lab_sessions_pilot.joblib`; trên test theo session (4 session, một session cho mỗi kịch bản), macro-F1 là 0,9975; BruteForce_Scan có 141 mẫu test, F1 0,9929. Đây là demo trên ba lần chạy/kịch bản cùng một lab, không phải bằng chứng tổng quát hóa: các cửa sổ trong cùng session có tương quan, và test mỗi kịch bản chỉ đại diện một lần chạy. Có thể nói model pilot đã học/phân loại được lớp BruteForce_Scan trong bộ lab này, nhưng không tuyên bố độ chính xác ngoài lab. CIC-IDS2017 tiếp tục là baseline riêng, không trộn cho tới khi schema/label chung được chuẩn hóa và kiểm chứng.

### Pilot lab BW_012 cũ (bộ ba lớp, không phải model hiện tại)

Bốn CSV của `BW_012` có cùng `session_id=BW_012` và chỉ có nhãn `Bandwidth_Hog`: probe 150 mẫu, VM1 150, VM2 168, VM3 150. Hãy chuẩn hóa/gộp ba VM với probe thành **một session**, không dùng `--separate-captures`. Thư mục `data/` bị Git ignore; ví dụ dưới đây nối phiên mới vào bộ lab hiện có `data\labeled_with_bw011.csv` (Normal: 6 session, ISP_Degradation: 1, Bandwidth_Hog: 3). Sau khi nối có 2.850 hàng: Normal 720, ISP_Degradation 360, Bandwidth_Hog 1.770; không có BruteForce_Scan.

```powershell
$lab = "C:\Users\Linh\Downloads\BW_012\BW_012"
.\.venv\Scripts\python.exe tools\prepare_telemetry.py `
  --existing data\labeled_with_bw011.csv `
  --input "$lab\BW_012_vm1.csv" `
  --input "$lab\BW_012_vm2.csv" `
  --input "$lab\BW_012_vm3.csv" `
  --probe "$lab\BW_012_probe.csv" `
  --output data\pilot_labeled_bw012.csv

.\.venv\Scripts\python.exe -m self_healing_aiops.cli validate-data `
  --csv data\pilot_labeled_bw012.csv --time-column timestamp_utc
.\.venv\Scripts\python.exe -m self_healing_aiops.cli train `
  --csv data\pilot_labeled_bw012.csv --time-column timestamp_utc `
  --pilot --artifact models\lab_pilot_bw012.joblib
```

`validate-data` trả mã 2 vì thiếu `BruteForce_Scan` và một số split thiếu lớp; đây là trạng thái dự kiến, không thay bằng nhãn giả. `train --pilot` vẫn huấn luyện ba lớp đã quan sát được. Với dữ liệu hiện tại, split theo `session_id`, sắp theo thời điểm bắt đầu trong từng lớp: train 7 session (`BW_007`, `BW_009`, `isp_degradation_01`, `normal_01_VM1/VM2/VM3`, `normal_02_VM1`), validation 2 (`BW_011`, `normal_02_VM2`), test 2 (`BW_012`, `normal_02_VM3`). Không chia ngẫu nhiên theo hàng. Lớp theo split: train có Normal 4 / ISP 1 / BW 2; validation có Normal 1 / BW 1; test có Normal 1 / BW 1.

Đánh giá này chỉ minh họa pipeline: ISP có đúng một session train nên không có mẫu validation/test; test có 468 mẫu `Bandwidth_Hog` nhưng chỉ từ một lần chạy mới và 120 mẫu `Normal`. Probe chỉ ghép được 47/150 mẫu VM1, 68/168 VM2 và 69/150 VM3 của `BW_012`; các capture Normal cũ không có RTT/loss. Tính năng bị thiếu không đồng đều theo nhãn/máy có thể làm mô hình học dấu vết thu thập thay vì hành vi; các cửa sổ một giây trong cùng session cũng không phải quan sát độc lập. Macro-F1 chỉ tính trên các lớp có support trong test; `ISP_Degradation` không có test mẫu và được báo riêng là lớp train không có mẫu test. Vì vậy không dùng điểm số pilot để khẳng định tổng quát hóa, không tuyên bố nhận diện `BruteForce_Scan`, và không gộp CIC-IDS2017 vào tập lab. CIC-IDS2017 là baseline riêng cho tới khi có mapping feature/label chung được kiểm chứng.

```powershell
self-healing-aiops validate-data --csv data\telemetry.csv --time-column timestamp_utc
```

Chỉ các lớp có trong dữ liệu huấn luyện mới được học. Bộ pilot 12 session mới có dữ liệu cho cả bốn lớp; các capture cũ BW_012 là bộ thử trước, không nằm trong artifact pilot hiện tại. CSV và model cục bộ bị `.gitignore` loại khỏi Git.

## Chạy workflow

### Policy agent: đề xuất dry-run từ alert JSON

Lệnh `dry-run-alert` đọc schema alert riêng, không thay đổi schema CSV huấn luyện. Alert cần có `scenario_id`, `timestamp` (ISO 8601), `label` và `severity` tường minh (`Critical`, `High`, `Medium`, `Low`); `probabilities`, `features` và `evidence` được giữ làm ngữ cảnh tham khảo. Policy chỉ chọn action ID đã allowlist, ghi audit và luôn trả `execution: dry_run`, `executed: false`. Không có lệnh hệ thống, SSH hay WinRM nào được gọi.

Mapping đề xuất mặc định trong `configs/policy.yaml`:

| Nhãn | Low | Medium | High / Critical |
| --- | --- | --- | --- |
| `BruteForce_Scan` | `review_auth_events` | `collect_auth_diagnostics` | `escalate_security_operator` |
| `Bandwidth_Hog` | `review_bandwidth_metrics` | `collect_network_diagnostics` | `escalate_network_operator` |
| `ISP_Degradation` | `review_uplink_metrics` | `collect_uplink_diagnostics` | `escalate_network_operator` |

Đây là đề xuất tĩnh để nhóm duyệt; các action chỉ mô tả việc xem xét/thu thập thông tin hoặc báo người vận hành, không tự chặn IP, đổi route hay giới hạn traffic.

Chạy từng alert mẫu:

```powershell
.\.venv\Scripts\python.exe -m self_healing_aiops.cli dry-run-alert --input samples\alerts\brute_force_high.json --audit data\alert_audit.jsonl
.\.venv\Scripts\python.exe -m self_healing_aiops.cli dry-run-alert --input samples\alerts\bandwidth_hog_medium.json --audit data\alert_audit.jsonl
.\.venv\Scripts\python.exe -m self_healing_aiops.cli dry-run-alert --input samples\alerts\isp_degradation_medium.json --audit data\alert_audit.jsonl
```

Output minh chứng đã chạy được lưu tại `samples\dry_run_outputs\`. Ví dụ:

```json
{
  "label": "BruteForce_Scan",
  "severity": "High",
  "proposed_action": {
    "id": "escalate_security_operator",
    "description": "Notify the security operator for manual assessment."
  },
  "approved": true,
  "execution": "dry_run",
  "executed": false
}
```

Input JSON có dạng:

```json
{
  "timestamp": "2026-01-01T10:00:00Z",
  "telemetry": {"feature_from_training_csv": 12.5},
  "history": [
    {
      "timestamp": "2026-01-01T09:59:55Z",
      "telemetry": {"feature_from_training_csv": 10.0}
    }
  ],
  "evidence": [
    {"id": "log-1", "source": "syslog", "text": "Evidence text supplied by the operator"}
  ]
}
```

```powershell
self-healing-aiops run --input data\request.json
```

Ollama phải chạy trên máy cục bộ và có model tương ứng, mặc định `qwen2.5:3b-instruct` (model đã có trên máy phát triển). Chỉ log/bằng chứng được cung cấp trong JSON được gửi cho Ollama; URL không phải localhost bị từ chối. Guardian kiểm tra nhãn, trích dẫn evidence, thiết bị/IP và action allowlist; nếu thất bại, workflow thử lại tối đa một lần rồi chặn. Policy ghi quyết định vào `data\audit.jsonl`; trạng thái luôn là dry-run.

SHAP là đóng góp vào dự đoán, không chứng minh quan hệ nhân quả. Baseline delta chỉ dùng các mẫu lịch sử trong 10 giây trước timestamp; nếu không có mẫu phù hợp, giá trị delta là `null`.
## Đánh giá mô hình và tiêu chí nghiệm thu

- Dữ liệu huấn luyện, validation và kiểm thử được tách theo session_id, phân tầng theo nhãn; session cùng một lần chạy không bị chia giữa các tập. Thứ tự thời gian được giữ trong từng nhãn.
- Với cấu hình MVP tối thiểu 4 session/nhãn, chỉ có 2 session train và 1 session cho mỗi validation/test của từng nhãn; phải ghi rõ metric còn ít mẫu và holdout không đại diện cho một giai đoạn tương lai toàn cục.
- Các phép biến đổi và chuẩn hóa chỉ fit trên tập train; tập validation giữ riêng cho điều chỉnh, tập test giữ riêng cho đánh giá cuối.
- Chỉ số báo cáo bắt buộc: macro-F1, precision/recall từng lớp, confusion matrix và số mẫu thực tế của từng nhãn.
- Con số benchmark (nếu có trên CIC-IDS2017 hoặc UNSW-NB15) chỉ dùng làm tham chiếu riêng, không gộp trực tiếp với dữ liệu sa bàn.

## Giới hạn phạm vi MVP

- Chế độ mặc định là dry-run và YAML allowlist; không bật tự động thực thi lệnh SSH/WinRM trên VM1/VM2 nếu chưa kiểm thử rollback an toàn trong môi trường cô lập.
- Guardian / Guardrails Critic giới hạn tối đa một vòng phản hồi mỗi lượt suy luận để tránh lặp vô hạn và giữ độ trễ trong tầm kiểm soát.
- Các số liệu stub hoặc giả lập không được dùng làm kết quả thực nghiệm chính thức.

## Cấu trúc thư mục tham chiếu

- `src/self_healing_aiops/`: mã nguồn chính của luồng 5 tác tử (`ml.py`, `agents.py`, `guardian.py`, `policy.py`, `workflow.py`, `notifier.py`, `dataset.py`, `cli.py`, `schemas.py`).
- `configs/`: chứa `policy.yaml` (allowlist hành động dry-run) và `devices.example.yaml`.
- `tools/`: script thu telemetry live qua SSH, chuẩn hóa dữ liệu, huấn luyện, đối chứng mô hình, ablation Guardian và Web Dashboard.
- `tests/`: bộ 40 unit test kiểm tra toàn bộ pipeline.
- `models/`: lưu artifact mô hình đã huấn luyện (bị `.gitignore` bỏ qua).
- `reports/`: báo cáo JSON/Markdown và log thực nghiệm (`benchmark_models`, `unsw_nb15_metrics`, `guardian_ablation`, `pilot_run`, `live_demo`).
- `samples/` & `docs/`: dữ liệu cảnh báo mẫu, output dry-run mẫu và tài liệu schema.

## Web Dashboard 5 tác tử & Cảnh báo Telegram

Mở giao diện trực quan hóa luồng 5 tác tử (không cần cài thêm web framework, chạy bằng dữ liệu `*_agent_result*.json` và CSV live có sẵn):

```powershell
.\.venv\Scripts\python.exe tools\dashboard.py --port 8501
```

Sau đó mở trình duyệt tại `http://127.0.0.1:8501` (dừng bằng `Ctrl+C`).

Để nhận cảnh báo tiếng Việt (`UTC+7`) qua Telegram Bot khi chạy chế độ live/watch (`src/self_healing_aiops/notifier.py`), thiết lập biến môi trường trước khi chạy `thu_du_lieu_live.py`:

```powershell
$env:TELEGRAM_BOT_TOKEN = "DAN_TOKEN_BOT"
$env:TELEGRAM_CHAT_ID   = "DAN_CHAT_ID"
```

Nếu không thiết lập 2 biến trên, bước gửi Telegram sẽ tự động bỏ qua và không làm gián đoạn pipeline.

## Đối chứng mô hình, UNSW-NB15 & Ablation Guardian

- **So sánh đa mô hình & Leave-One-Attack-Out (Isolation Forest):**
  ```powershell
  .\.venv\Scripts\python.exe tools\benchmark_models.py
  ```
  Kết quả lưu tại `reports/benchmark_models.json` và `reports/benchmark_models.md`.
- **Huấn luyện nhánh benchmark UNSW-NB15 (song song với dữ liệu sa bàn):**
  ```powershell
  .\.venv\Scripts\python.exe tools\train_unsw.py
  ```
  Kết quả lưu tại `reports/unsw_nb15_metrics.json`.
- **Đánh giá đối chứng Guardian (BẬT vs TẮT, yêu cầu Ollama cục bộ):**
  ```powershell
  .\.venv\Scripts\python.exe tools\ablation_guardian.py
  ```
  Kết quả lưu tại `reports/guardian_ablation.json`.

## Demo live trên sa bàn ba VM

`tools\thu_du_lieu_live.py` lấy counter trực tiếp qua SSH từ VM1/VM2/VM3 và probe, rồi phân loại từng giây bằng artifact joblib. Terminal cập nhật dashboard liên tục. Chế độ thu kịch bản vẫn lưu các mẫu bất thường để đối chiếu; chế độ `watch` chạy vô hạn, không tạo traffic và chỉ lưu các mẫu mà model dự đoán khác `Normal` vào file CSV theo ngày UTC. Các mẫu Normal vẫn được giữ trong history trong bộ nhớ để tính baseline/SHAP.

Tạo/cập nhật artifact workflow mà không ghi đè `model_lgbm.txt` hay `alerts_sample.json`:

```powershell
.\.venv\Scripts\python.exe .\train.py --data "data\raw\normal_01\data sa bàn" --artifact models\anomaly_model_live.joblib --joblib-only
```

Ví dụ demo brute-force trong mạng lab, có 45 giây baseline, 150 giây kịch bản và 45 giây sau kịch bản:

```powershell
.\.venv\Scripts\python.exe .\tools\thu_du_lieu_live.py LIVE_BF_002 brute --before 60 --load 180 --after 60 --live-model models\anomaly_model_live.joblib --live-agent --anomaly-streak 3
```

Lệnh cần chạy từ thư mục gốc project. SSH key phải được nạp sẵn để `BatchMode=yes` đăng nhập không hỏi mật khẩu; Ollama phải đang chạy trên máy host. Mỗi session ID chỉ dùng một lần vì file CSV được tạo theo chế độ không ghi đè. Kịch bản `brute` tạo các lần SSH đăng nhập thất bại từ VM3 tới VM2 của lab; chỉ chạy trong sa bàn được phép. Output gồm `<SESSION>.csv`, `<SESSION>_agent_result.json` và audit JSONL. Action hiện vẫn là dry-run, không tự thay đổi mạng.

## Giám sát liên tục 24/7


Chạy giám sát liên tục từ PowerShell (dùng session ID cố định; CSV chỉ xuất hiện khi có cảnh báo):

```powershell
while ($true) {
  .\.venv\Scripts\python.exe .\tools\thu_du_lieu_live.py WATCH_24_7 watch --live-model models\anomaly_model_live.joblib --live-agent --anomaly-streak 3
  if ($LASTEXITCODE -eq 0) { break }
  Write-Warning "Collector dừng hoặc mất SSH; thử kết nối lại sau 5 giây."
  Start-Sleep -Seconds 5
}
```

Dừng bằng `Ctrl+C`. Khi có bất thường, file được lưu dạng `WATCH_24_7_YYYYMMDD.csv`; kết quả Qwen/Guardian được lưu cạnh project. Máy Windows, mạng và các VM phải luôn bật, không sleep; để tự khởi chạy sau reboot cần cấu hình Windows Task Scheduler. `--live-agent` yêu cầu Ollama đang chạy. Hành động của Guardian vẫn là dry-run.
