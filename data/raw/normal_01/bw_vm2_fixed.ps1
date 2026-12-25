$SessionId = "BW_011"
$Label = "Bandwidth_Hog"
$BindIp = "192.168.10.10"
$ExpectedClientIp = "192.168.10.20"
$Port = 5201
$MaxBytes = 75000000
$CsvPath = Join-Path $env:USERPROFILE "bw_${SessionId}_VM2.csv"

if (Test-Path $CsvPath) {
    throw "CSV already exists: $CsvPath"
}

$adapterName = (Get-NetIPAddress -IPAddress $BindIp -AddressFamily IPv4 -ErrorAction Stop).InterfaceAlias
$writer = [System.IO.StreamWriter]::new($CsvPath, $false, [System.Text.UTF8Encoding]::new($false))
$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Parse($BindIp), $Port)
$cpuCounter = [System.Diagnostics.PerformanceCounter]::new('Processor', '% Processor Time', '_Total')
$memoryCounter = [System.Diagnostics.PerformanceCounter]::new('Memory', 'Available MBytes')
$null = $cpuCounter.NextValue()
$state = @{ LastSample = 0.0 }
$clock = [Diagnostics.Stopwatch]::StartNew()

function Write-CounterSample($writer, $adapterName, $cpuCounter, $memoryCounter, $state, $clock, $SessionId, $Label) {
    $stats = Get-NetAdapterStatistics -Name $adapterName
    $cpuRaw = $cpuCounter.NextValue()
    $memoryRaw = $memoryCounter.NextValue()
    $cpuPct = [string]::Format([Globalization.CultureInfo]::InvariantCulture, '{0:F2}', $cpuRaw)
    $memoryMb = [string]::Format([Globalization.CultureInfo]::InvariantCulture, '{0:F2}', $memoryRaw)
    $now = $clock.Elapsed.TotalSeconds
    $stamp = [DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
    $writer.WriteLine("$stamp,$SessionId,$Label,$cpuPct,$memoryMb,$($stats.ReceivedBytes),$($stats.SentBytes)")
    $writer.Flush()
    $state.LastSample = $now
}

$client = $null
try {
    $writer.WriteLine("timestamp_utc,session_id,label,cpu_pct,available_memory_mb,rx_bytes_total,tx_bytes_total")
    $writer.Flush()
    $listener.Start()
    Write-Host "Waiting for VM3 at ${BindIp}:$Port"
    Write-Host "CSV path: $CsvPath"

    $waitUntil = $clock.Elapsed.TotalSeconds + 60
    while (-not $listener.Pending()) {
        if ($clock.Elapsed.TotalSeconds -ge $waitUntil) {
            throw "Timed out waiting for VM3"
        }
        if (($clock.Elapsed.TotalSeconds - $state.LastSample) -ge 1) {
            Write-CounterSample $writer $adapterName $cpuCounter $memoryCounter $state $clock $SessionId $Label
        }
        Start-Sleep -Milliseconds 100
    }

    $client = $listener.AcceptTcpClient()
    if ($client.Client.RemoteEndPoint.Address.ToString() -ne $ExpectedClientIp) {
        throw "Unexpected client IP; connection rejected"
    }

    Write-Host "VM3 connected. Collecting for up to 120 seconds."
    $stream = $client.GetStream()
    $stream.ReadTimeout = 250
    $buffer = New-Object byte[] 16384
    $received = 0
    $transferClock = [Diagnostics.Stopwatch]::StartNew()
    while ($transferClock.Elapsed.TotalSeconds -lt 120 -and $received -lt $MaxBytes) {
        try {
            $n = $stream.Read($buffer, 0, [math]::Min($buffer.Length, $MaxBytes - $received))
            if ($n -eq 0) { break }
            $received += $n
        } catch [System.IO.IOException] {
            # Continue sampling while waiting for more data.
        }
        if (($clock.Elapsed.TotalSeconds - $state.LastSample) -ge 1) {
            Write-CounterSample $writer $adapterName $cpuCounter $memoryCounter $state $clock $SessionId $Label
        }
    }
    Write-CounterSample $writer $adapterName $cpuCounter $memoryCounter $state $clock $SessionId $Label
    Write-Host "Bytes received from VM3: $received"
    Write-Host "CSV saved: $CsvPath"
} finally {
    if ($client) { $client.Close() }
    $listener.Stop()
    $writer.Dispose()
    $cpuCounter.Dispose()
    $memoryCounter.Dispose()
}


