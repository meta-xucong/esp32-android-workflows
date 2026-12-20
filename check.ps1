# Run in Windows PowerShell or PowerShell 7. No serial writes or phone input.
$ErrorActionPreference = 'Stop'

$boards = @(Get-PnpDevice -Class Ports -PresentOnly -ErrorAction SilentlyContinue |
    Where-Object { $_.InstanceId -like 'USB\VID_303A&PID_4001&MI_00\*' })
if ($boards.Count -ne 1) {
    Write-Output ("USB   Found {0} matching ESP CDC ports (303A:4001). Skipping serial check." -f $boards.Count)
} elseif ($boards[0].Status -ne 'OK') {
    Write-Output ("USB   PnP status: " + $boards[0].Status)
} else {
    $regPath = 'HKLM:\SYSTEM\CurrentControlSet\Enum\{0}\Device Parameters' -f $boards[0].InstanceId
    $portName = Get-ItemPropertyValue -LiteralPath $regPath -Name PortName
    $port = [System.IO.Ports.SerialPort]::new($portName, 115200)
    try {
        $port.DtrEnable = $false
        $port.RtsEnable = $false
        $port.Open()
        Start-Sleep -Milliseconds 1500
        Write-Output ("USB   {0} open, 303A:4001, received {1} bytes in 1.5 s (silence is inconclusive)." -f $portName, $port.BytesToRead)
    } catch {
        Write-Output ("USB   {0} detected, serial check failed: {1}" -f $portName, $_.Exception.Message)
    } finally {
        $port.Dispose()
    }
}

$adb = (Get-Command adb.exe -ErrorAction SilentlyContinue).Source
if (-not $adb) { $adb = Join-Path $env:LOCALAPPDATA 'Android\platform-tools\adb.exe' }
if (Test-Path -LiteralPath $adb) {
    $devices = @(& $adb devices)
    $online = @($devices | Where-Object { $_ -match '^\S+\s+device\s*$' })
    if ($LASTEXITCODE -ne 0) {
        Write-Output 'ADB   Cannot query the ADB server.'
    } elseif ($online.Count -eq 1) {
        $target = ($online[0] -split '\s+')[0]
        $size = & $adb -s $target shell wm size
        if ($LASTEXITCODE -eq 0) {
            Write-Output ("ADB   One device responded. " + ($size -join ' / '))
        } else {
            Write-Output 'ADB   Online, but the screen size query failed.'
        }
    } else {
        $pending = @($devices | Where-Object { $_ -match '^\S+\s+(offline|unauthorized)\b' })
        Write-Output ("ADB   {0} online, {1} offline or unauthorized. No phone queried." -f $online.Count, $pending.Count)
    }
} else {
    Write-Output 'ADB   adb.exe not found.'
}

# The original plan used TCP 8080. A listener alone cannot identify the service.
$listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
$found = @($listeners | Where-Object Port -eq 8080).Count -gt 0
Write-Output ("PC    TCP 8080 listening: {0} (planned trigger service, identity unverified)." -f $found)
