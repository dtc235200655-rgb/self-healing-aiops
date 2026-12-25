$SessionId = "BW_003"
$Label = "Bandwidth_Hog"
$BindIp = "192.168.10.10"
$ExpectedClientIp = "192.168.10.20"
$Port = 5201
$MaxBytes = 75000000
$CsvPath = Join-Path $env:USERPROFILE "bw_${SessionId}_VM2.csv"

if (Test-Path $CsvPath) {
    throw "File đã tồn tại, hãy đổi SessionId hoặc tên CSV: $CsvPath"
}

$adapterName = (Get-NetIPAddress -IPAddress $BindIp -AddressFamily IPv4 -ErrorAction Stop).InterfaceAlias
$writer = [System.IO.StreamWriter]::new($CsvPath, $false, [System.Text.UTF8Encoding]::new($false))
$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($BindIp), $Port)
$state = @{ Previous = (Get-NetAdapterStatistics -Name $adapterName).ReceivedBytes; LastSample = 0.0 }
$clock = [Diagnostics.Stopwatch]::StartNew()

function Write-CounterSample($writer, $adapterName, $state, $clock, $SessionId, $Label) {
    $stats = Get-NetAdapterStatistics -Name $adapterName
    $now = $clock.Elapsed.TotalSeconds
    $delta = [math]::Max(0, $stats.ReceivedBytes - $state.Previous)
    $elapsed = $now - $state.LastSample
    $rate = if ($elapsed -gt 0) { [math]::Round($delta * 8 / $elapsed, 2) } else { 0 }
    $stamp = (Get-Date).ToUniversalTime().ToString("o")
    $writer.WriteLine("$stamp,$SessionId,$Label,$($stats.ReceivedBytes),$delta,$rate")
    $writer.Flush()
    $state.Previous = $stats.ReceivedBytes
    $state.LastSample = $now
}

$client = $null
try {
    $writer.WriteLine("timestamp_utc,session_id,label,bytes_received_total,bytes_received_delta,rx_bps")
    $writer.Flush()

    $listener.Start()
    Write-Host "Đang chờ VM3 tại ${BindIp}:$Port"
    Write-Host "CSV: $CsvPath"

    $waitUntil = $clock.Elapsed.TotalSeconds + 60
    while (-not $listener.Pending()) {
        if ($clock.Elapsed.TotalSeconds -ge $waitUntil) {
            throw "Hết 60 giây chờ VM3"
        }
        if (($clock.Elapsed.TotalSeconds - $state.LastSample) -ge 2) {
            Write-CounterSample $writer $adapterName $state $clock $SessionId $Label
        }
        Start-Sleep -Milliseconds 100
    }

    $client = $listener.AcceptTcpClient()
    if ($client.Client.RemoteEndPoint.Address.ToString() -ne $ExpectedClientIp) {
        throw "IP nguồn không đúng, đã từ chối kết nối"
    }

    Write-Host "Đã nhận kết nối từ VM3. Thu tối đa 120 giây."
    $stream = $client.GetStream()
    $stream.ReadTimeout = 250
    $buffer = New-Object byte[] 16384
    $received = 0
    $transferClock = [Diagnostics.Stopwatch]::StartNew()

    while ($transferClock.Elapsed.TotalSeconds -lt 120 -and $received -lt $MaxBytes) {
        try {
            $n = $stream.Read($buffer, 0, [math]::Min($buffer.Length, $MaxBytes - $received))
            if ($n -eq 0) {
                break
            }
            $received += $n
        } catch [System.IO.IOException] {
            # Timeout ngắn để vẫn ghi counter định kỳ khi mạng đang chờ dữ liệu.
        }

        if (($clock.Elapsed.TotalSeconds - $state.LastSample) -ge 2) {
            Write-CounterSample $writer $adapterName $state $clock $SessionId $Label
        }
    }

    Write-CounterSample $writer $adapterName $state $clock $SessionId $Label
    Write-Host "Bytes nhận từ VM3: $received"
    Write-Host "CSV đã lưu: $CsvPath"
} finally {
    if ($client) {
        $client.Close()
    }
    $listener.Stop()
    $writer.Dispose()
}