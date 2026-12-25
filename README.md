# Self-Healing AIOps MVP

MVP theo báo cáo: LightGBM đa lớp, `predict_proba`, giải thích SHAP top 3, RCA cục bộ qua Ollama, Guardian có tối đa một lần phản hồi, và YAML allowlist ở chế độ dry-run. Mọi lệnh SSH/WinRM và tự động thực thi đều không được triển khai.

## Môi trường

Yêu cầu Python 3.15 (máy phát triển hiện đã cài Python 3.15.3). Tạo môi trường ảo và cài thư viện:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e .
```

Chạy kiểm thử:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Huấn luyện và đánh giá

CSV cần có `timestamp`, `session_id`, `label` và ít nhất một cột telemetry dạng số. Mỗi phiên được giữ trọn trong một tập; các phiên được sắp theo thời gian bắt đầu rồi chia xấp xỉ 70/15/15. Mô hình chỉ fit trên tập train; tập validation được giữ riêng; macro-F1, precision/recall, confusion matrix và số mẫu test được in ra. Giá trị thiếu ở feature được LightGBM xử lý như missing; hàng thiếu nhãn, phiên hoặc timestamp bị loại.

Kiểm tra mức sẵn sàng của tập dữ liệu trước khi huấn luyện. Báo cáo cho biết số mẫu từng lớp, nhãn thiếu/ngoài phạm vi, feature không phải số, giá trị thiếu và độ phủ từng split. Lệnh trả mã thoát khác 0 nếu dữ liệu chưa đủ phiên hoặc nhãn để huấn luyện.

```powershell
self-healing-aiops validate-data --csv data\labeled.csv
```

```powershell
self-healing-aiops train --csv data\labeled.csv --artifact models\anomaly_model.joblib
```

Chỉ các lớp có trong dữ liệu huấn luyện mới được học. Project hiện có dữ liệu pilot bốn lớp và script `train.py`; artifact tương thích với workflow live được lưu riêng tại `models\anomaly_model_live.joblib`. Pipeline CLI `train` ở trên vẫn dùng split tổng quát, còn `train.py` dùng các session cố định trong `data\raw\normal_01\data sa bàn`.

## Chạy workflow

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

- Dữ liệu huấn luyện và kiểm thử được tách theo phiên (session_id) và sắp xếp theo thời gian để tránh rò rỉ dữ liệu giữa các cửa sổ cùng một lần chạy.
- Các phép biến đổi và chuẩn hóa chỉ fit trên tập train; tập validation giữ riêng cho điều chỉnh, tập test giữ riêng cho đánh giá cuối.
- Chỉ số báo cáo bắt buộc: macro-F1, precision/recall từng lớp, confusion matrix và số mẫu thực tế của từng nhãn.
- Con số benchmark (nếu có trên CIC-IDS2017 hoặc UNSW-NB15) chỉ dùng làm tham chiếu riêng, không gộp trực tiếp với dữ liệu sa bàn.

## Giới hạn phạm vi MVP

- Chế độ mặc định là dry-run và YAML allowlist; không bật tự động thực thi lệnh SSH/WinRM trên VM1/VM2 nếu chưa kiểm thử rollback an toàn trong môi trường cô lập.
- Guardian / Guardrails Critic giới hạn tối đa một vòng phản hồi mỗi lượt suy luận để tránh lặp vô hạn và giữ độ trễ trong tầm kiểm soát.
- Các số liệu stub hoặc giả lập không được dùng làm kết quả thực nghiệm chính thức.

## Cấu trúc thư mục tham chiếu

- configs/: chứa policy.yaml và cấu hình ngưỡng/cảnh báo.
- agents/: điều phối luồng 5 tác tử (telemetry/ML, RCA, remediation, guardian, policy).
- tools/: bộ thu thập metric/log và giao tiếp hạ tầng.
- src/: mã xử lý dữ liệu, huấn luyện LightGBM, tính SHAP và schema.
- tests/: bộ kiểm thử đơn vị và kiểm tra hợp đồng JSON.
- models/: lưu trọng số mô hình và bộ chuẩn hóa đã khớp trên tập train.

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
