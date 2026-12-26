# Kết quả đối chứng đa mô hình & Leave-One-Attack-Out

## 1. So sánh mô hình trên tập test sa bàn (123 mẫu, chia theo phiên)

| Mô hình | Số feature | Accuracy | Macro-F1 | Log-Loss | Brier Score | Độ trễ (ms/mẫu) |
|---|---:|---:|---:|---:|---:|---:|
| LogisticRegression (12 raw) | 12 | 1.0000 | 1.0000 | 0.0369 | 0.0049 | 0.0078 |
| LogisticRegression (60 temporal) | 60 | 1.0000 | 1.0000 | 0.0315 | 0.0116 | 0.0079 |
| RandomForest (12 raw) | 12 | 0.8455 | 0.6667 | 0.2391 | 0.1469 | 0.2242 |
| RandomForest (60 temporal) | 60 | 0.9837 | 0.9782 | 0.2752 | 0.1434 | 0.2221 |
| LightGBM (12 raw, uncalibrated) | 12 | 0.8374 | 0.6583 | 0.3687 | 0.2439 | 0.0127 |
| LightGBM (60 temporal, uncalibrated) | 60 | 0.8455 | 0.6667 | 0.1979 | 0.1506 | 0.0137 |
| LightGBM (60 temporal + Calibration) [Agent 1] | 60 | 0.9756 | 0.9705 | 0.1423 | 0.0774 | 0.0240 |

## 2. Kiểm tra Leave-One-Attack-Out (bắt tấn công chưa từng thấy)

| Lớp tấn công bị ẩn khi train | Số mẫu test | Tỷ lệ bị model có giám sát bỏ sót thành Normal | Tỷ lệ Isolation Forest bắt OOD |
|---|---:|---:|---:|
| BruteForce_Scan | 19 | 0.0000 | 0.0000 |
| Bandwidth_Hog | 19 | 0.1053 | 0.5263 |
| ISP_Degradation | 19 | 1.0000 | 0.0000 |
