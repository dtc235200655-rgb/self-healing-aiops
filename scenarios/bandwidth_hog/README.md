# Bandwidth_Hog có giới hạn

Kịch bản tải TCP 5 Mbit/s trong 120 giây giữa Kali VM3 và Windows Server VM2. Đây là tải có kiểm soát để quan sát counter, chưa chắc gây nghẽn. Không chạy trên Windows Host hay mạng ngoài. Không sửa schema huấn luyện.

## Chuẩn bị

Giả định VMnet3 là host-only 192.168.10.0/24, VM2 là 192.168.10.10 và VM3 là 192.168.10.20. Xác minh IP và card VMnet3 trong VMware trước khi chạy. Nếu khác, dừng và cập nhật kế hoạch cùng nhóm. Không dùng card NAT/bridged cho thử nghiệm. Không chạy nếu route đi qua gateway hoặc card khác.

Trên Kali kiểm tra

```bash
ip -br addr
ip route get 192.168.10.10 from 192.168.10.20
```

Trên Windows Server kiểm tra

```powershell
Get-NetIPAddress -AddressFamily IPv4
Find-NetRoute -RemoteIPAddress 192.168.10.20
```

Route phải trực tiếp qua card VMnet3. Xác minh cả hai VM thuộc VMnet3. Cài iperf3 từ nguồn tin cậy trước khi thử nghiệm và kiểm tra iperf3 --version. Firewall nếu cần phải được quản trị viên cho phép TCP 5201 từ 192.168.10.20 tới 192.168.10.10 trên card lab. Không tắt firewall.

Sao chép thư mục scenarios/bandwidth_hog sang mỗi VM. Các lệnh dưới đây chạy trong thư mục đó. Cài Python, psutil trước khi thử nghiệm. Trên mỗi VM có thể tạo venv rồi cài requirements.txt.

## Bắt đầu

1. VM2 mở cửa sổ PowerShell chạy server một phiên, chỉ bind IP lab

```powershell
iperf3.exe -s -1 -B 192.168.10.10 -p 5201
```

2. VM2 mở cửa sổ PowerShell thứ hai thu counter trong 150 giây

```powershell
python counter_csv.py --ip 192.168.10.10 --session BW_001 --output bw_vm2.csv --duration 150
```

3. VM3 mở terminal thu counter

```bash
python3 counter_csv.py --ip 192.168.10.20 --session BW_001 --output bw_vm3.csv --duration 150
```

4. Sau khoảng 5 giây, VM3 mở terminal khác và bắt đầu tải

```bash
iperf3 -c 192.168.10.10 -B 192.168.10.20 -p 5201 -t 120 -b 5M --connect-timeout 3000
```

Không tăng số luồng hoặc bỏ giới hạn. iperf3 TCP điều tiết theo tốc độ mục tiêu, tốc độ thực có thể dao động. Collector thu đồng thời, có vài giây nền trước và sau tải nếu thao tác kịp.

## Dừng

Nhấn Ctrl+C ở client để dừng tải ngay. Nhấn Ctrl+C ở server nếu còn chạy. Collector tự dừng sau 150 giây hoặc nhấn Ctrl+C để dừng sớm. Xác nhận không còn tiến trình iperf3 của phiên thử nghiệm.

## Kiểm tra

CSV chứa bộ đếm tích lũy, chênh lệch và tốc độ bit/giây trên card lab. VM3 thường có tx_bps tăng, VM2 có rx_bps tăng trong lúc tải. So sánh với khoảng nền theo timestamp UTC. Nếu không thấy tăng, kiểm tra kết quả iperf3, IP/card và thời điểm thu. Không coi nhãn Bandwidth_Hog là bằng chứng nghẽn thực tế. Dùng session ID và tên file mới cho mỗi lần chạy vì script không ghi đè. Chỉ bàn giao CSV đã rà soát cho nhóm, schema này độc lập với dữ liệu huấn luyện của Linh.

Kiểm thử logic counter không cần mạng

```bash
python -m unittest discover -s . -p "test_counter_csv.py" -v
```
