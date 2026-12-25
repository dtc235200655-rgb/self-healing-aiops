# Kết quả đối chứng đa mô hình & Leave-One-Attack-Out

## 1. So sánh mô hình trên tập test sa bàn (762 mẫu, chia theo phiên)

| Mô hình | Số feature | Accuracy | Macro-F1 | Log-Loss | Brier Score | Độ trễ (ms/mẫu) |
|---|---:|---:|---:|---:|---:|---:|
| LogisticRegression (12 raw) | 12 | 1.0000 | 1.0000 | 0.0117 | 0.0007 | 0.0014 |
| LogisticRegression (60 temporal) | 60 | 1.0000 | 1.0000 | 0.0100 | 0.0006 | 0.0019 |
| RandomForest (12 raw) | 12 | 1.0000 | 1.0000 | 0.1559 | 0.0702 | 0.0367 |
| RandomForest (60 temporal) | 60 | 0.9987 | 0.9987 | 0.1903 | 0.0821 | 0.0361 |
| LightGBM (12 raw, uncalibrated) | 12 | 0.9974 | 0.9975 | 0.1308 | 0.0931 | 0.0040 |
| LightGBM (60 temporal, uncalibrated) | 60 | 1.0000 | 1.0000 | 0.0089 | 0.0007 | 0.0065 |
| LightGBM (60 temporal + Calibration) [Agent 1] | 60 | 0.9961 | 0.9952 | 0.0310 | 0.0098 | 0.0092 |

## 2. Kiểm tra Leave-One-Attack-Out (bắt tấn công chưa từng thấy)

| Lớp tấn công bị ẩn khi train | Số mẫu test | Tỷ lệ bị model có giám sát bỏ sót thành Normal | Tỷ lệ Isolation Forest bắt OOD |
|---|---:|---:|---:|
| BruteForce_Scan | 141 | 1.0000 | 0.0709 |
| Bandwidth_Hog | 141 | 1.0000 | 0.1489 |
| ISP_Degradation | 141 | 1.0000 | 0.0000 |
