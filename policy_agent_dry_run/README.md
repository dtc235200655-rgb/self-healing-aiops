# Policy / Agent Dry-run

Chạy cục bộ với Python 3.9+, không cần thư viện ngoài. Chỉ đề xuất hành động, không gọi shell, SSH hay WinRM. Không sửa dữ liệu huấn luyện của Linh.

## PowerShell

Giải nén ZIP vào C:\AIOPS rồi chạy

```powershell
cd C:\AIOPS\policy_agent_dry_run
python --version
python agent.py --alert examples\bruteforce.json
python agent.py --alert examples\bandwidth.json
python agent.py --alert examples\isp.json
python -m unittest discover -s tests -v
```

Nếu dùng Python launcher, thay python bằng py -3. Lưu kết quả mới bằng

```powershell
python agent.py --alert examples\isp.json --output isp_result.json
```

Tệp đầu ra phải chưa tồn tại. Mã thoát 0 là mô phỏng thành công, 2 là từ chối hoặc lỗi đọc/ghi.

## Schema alert tạm

Chờ Linh và nhóm chốt schema alert trước khi tích hợp. Ví dụ

```json
{"alert_id":"DEMO_001","label":"BruteForce_Scan","severity":"high","target":"VM2"}
```

Bốn trường bắt buộc là chuỗi không rỗng. Nhãn gồm BruteForce_Scan, Bandwidth_Hog, ISP_Degradation. Severity gồm low, medium, high, critical. Target gồm VM1, VM2, VM3. Trường lạ bị từ chối. Schema này độc lập với labeled.csv. Khi có schema chính thức, thêm adapter ở đầu vào và cập nhật kiểm thử.

## Policy

config/policy.yaml dùng cú pháp JSON tương thích YAML 1.2, được đọc bằng thư viện chuẩn Python. Low/medium đề xuất rà soát theo nhãn. High/critical chuyển cho người vận hành. Chỉ sửa policy từ nguồn tin cậy.

Mọi kết quả đều có executed=false. Đề xuất chứa mã hành động và mô tả, không chứa lệnh thực thi. Chưa có phê duyệt hay rollback thật.

## Minh chứng

examples chứa ba alert tổng hợp. evidence chứa kết quả chạy trên các alert mẫu và kết quả kiểm thử. Đây là minh chứng logic mô phỏng, không phải kết quả sự cố trên VM.
