# Self-Healing AIOps MVP

MVP theo báo cáo: LightGBM đa lớp, `predict_proba`, giải thích SHAP top 3, RCA cục bộ qua Ollama, Guardian có tối đa một lần phản hồi, và YAML allowlist ở chế độ dry-run. Mọi lệnh SSH/WinRM và tự động thực thi đều không được triển khai.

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

CSV cần có `timestamp`, `session_id`, `label` và ít nhất một cột telemetry dạng số. Mỗi phiên được giữ trọn trong một tập; các phiên được sắp theo thời gian bắt đầu rồi chia xấp xỉ 70/15/15. Mô hình chỉ fit trên tập train; tập validation được giữ riêng; macro-F1, precision/recall, confusion matrix và số mẫu test được in ra. Giá trị thiếu ở feature được LightGBM xử lý như missing; hàng thiếu nhãn, phiên hoặc timestamp bị loại.

Nếu tên cột thời gian trong CSV khác `timestamp` (ví dụ `timestamp_utc`), truyền tên cột qua `--time-column` cho cả `validate-data` và `train`.

Kiểm tra mức sẵn sàng của tập dữ liệu trước khi huấn luyện. Báo cáo cho biết số mẫu từng lớp, nhãn thiếu/ngoài phạm vi, feature không phải số, giá trị thiếu và độ phủ từng split. Lệnh trả mã thoát khác 0 nếu dữ liệu chưa đủ phiên hoặc nhãn để huấn luyện.

```powershell
self-healing-aiops validate-data --csv data\labeled.csv
```

```powershell
self-healing-aiops train --csv data\labeled.csv --artifact models\anomaly_model.joblib
```

```powershell
self-healing-aiops validate-data --csv data\telemetry.csv --time-column timestamp_utc
```

Chỉ các lớp có trong dữ liệu huấn luyện mới được học. Không có CSV trong workspace hiện tại nên chưa có model hay kết quả thực nghiệm nào được tạo.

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

Ollama phải chạy trên máy cục bộ và có model tương ứng, mặc định `qwen2.5:7b`. Chỉ log/bằng chứng được cung cấp trong JSON được gửi cho Ollama; URL không phải localhost bị từ chối. Guardian kiểm tra nhãn, trích dẫn evidence, thiết bị/IP và action allowlist; nếu thất bại, workflow thử lại tối đa một lần rồi chặn. Policy ghi quyết định vào `data\audit.jsonl`; trạng thái luôn là dry-run.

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