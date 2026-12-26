# Chạy Bandwidth_Hog bằng Python

Cách này dùng thư viện chuẩn Python để tạo tải TCP có giới hạn. Không cần iperf3. Giới hạn cố định 5 Mbit/s, tối đa 120 giây và 75 MB dữ liệu. Đây là tải thử để quan sát counter, chưa chứng minh nghẽn.

## Trước khi chạy

Xác nhận VM2 có 192.168.10.10 và VM3 có 192.168.10.20 trên cùng VMnet3 host-only. Tắt kết nối NAT/bridged của các VM trong phiên thử. Kiểm tra route trực tiếp qua card lab.

VM2 PowerShell

```powershell
Get-NetIPAddress -AddressFamily IPv4
Find-NetRoute -RemoteIPAddress 192.168.10.20
```

VM3 Debian/Kali

```bash
ip -br addr
ip route get 192.168.10.10 from 192.168.10.20
```

Nếu IP hoặc route khác, dừng và xác minh cấu hình với nhóm. Nếu Windows Firewall chặn, nhờ quản trị viên cho phép TCP 5201 từ 192.168.10.20 tới 192.168.10.10 trên card lab. Giữ firewall bật.

Sao chép thư mục scenarios/bandwidth_hog sang cả hai VM. Chạy lệnh trong thư mục đó. Cài psutil trước phiên thử bằng python -m pip install -r requirements.txt (Linux dùng python3). Python phải có trên cả hai VM.

## Bắt đầu

VM2 PowerShell cửa sổ 1

```powershell
python tcp_load.py server
```

VM2 PowerShell cửa sổ 2

```powershell
python counter_csv.py --ip 192.168.10.10 --session BW_002 --output bw_vm2_002.csv --duration 150
```

VM3 terminal 1

```bash
python3 counter_csv.py --ip 192.168.10.20 --session BW_002 --output bw_vm3_002.csv --duration 150
```

Sau khoảng 5 giây, VM3 terminal 2

```bash
python3 tcp_load.py client
```

Ctrl+C ở client để dừng tải, ở server nếu cần. Collector tự dừng sau 150 giây. Mỗi phiên dùng tên CSV mới. Nếu server không nhận được kết nối, kiểm tra IP, route và firewall trên card lab.

## Kết quả

VM3 tx_bps và VM2 rx_bps trong CSV thường tăng khi tải chạy. Chỉ số gồm mọi lưu lượng trên card đã chọn. Lưu CSV của hai VM và thời điểm bắt đầu/kết thúc. Không tự sửa schema huấn luyện. Nhãn của phiên là nhãn dự kiến, cần xác nhận sau khi đối chiếu counter.
