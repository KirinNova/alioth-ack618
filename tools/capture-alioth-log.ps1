# Redmi K40 (alioth) ACK 6.18 Windows 日志抓取脚本（支持 COM 虚拟串口与 ADB 兜底）
param(
    [string]$ComPort = "",
    [int]$BaudRate = 115200
)

$ErrorActionPreference = "Continue"
$ts = [DateTime]::UtcNow.AddHours(8).ToString("yyyyMMdd-HHmmss")
$outDir = Join-Path ([Environment]::GetFolderPath("Desktop")) "alioth-ack618-logs-$ts"
New-Item -ItemType Directory -Force -Path $outDir | Out-Null

Write-Host "=== Redmi K40 (alioth) ACK 6.18 日志采集 ===" -ForegroundColor Cyan
Write-Host "输出目录: $outDir"

# 1. 若指定了 COM 口（或自动发现），尝试读取串口日志
if ($ComPort -ne "") {
    Write-Host "[1] 尝试从 $ComPort ($BaudRate) 抓取串口日志..."
    try {
        $p = New-Object System.IO.Ports.SerialPort
        $p.PortName = $ComPort
        $p.BaudRate = $BaudRate
        $p.ReadBufferSize = 262144
        $p.DtrEnable = $true
        $p.RtsEnable = $true
        $p.ReadTimeout = 8000
        $p.Open()
        Start-Sleep -Milliseconds 300
        $p.WriteLine("")
        $p.WriteLine("LOG")
        $buf = New-Object byte[] 4194304
        $total = 0
        while ($total -lt $buf.Length) {
            try { $n = $p.Read($buf, $total, [Math]::Min(65536, $buf.Length - $total)) }
            catch [TimeoutException] { break }
            if ($n -le 0) { break }
            $total += $n
            $p.ReadTimeout = 2500
        }
        $p.Close()
        if ($total -gt 0) {
            $rawPath = Join-Path $outDir "uart_$ComPort.log"
            [IO.File]::WriteAllBytes($rawPath, $buf[0..($total-1)])
            Write-Host "  已保存 $total 字节 -> $rawPath" -ForegroundColor Green
        } else {
            Write-Host "  $ComPort 无数据返回" -ForegroundColor Yellow
        }
    } catch {
        Write-Host "  打开 $ComPort 失败: $_" -ForegroundColor Yellow
    }
}

# 2. 若 ADB 可连接，抓取 /proc/alioth_boot_kmsg、dmesg、logcat 与 pstore
$adb = Get-Command adb -ErrorAction SilentlyContinue
if ($adb) {
    Write-Host "[2] 检测 ADB 设备并抓取诊断日志..."
    & adb devices | Out-File (Join-Path $outDir "adb_devices.txt") -Encoding utf8
    & adb shell "cat /proc/alioth_boot_kmsg 2>/dev/null || dmesg 2>/dev/null" | Out-File (Join-Path $outDir "kernel_kmsg.txt") -Encoding utf8
    & adb shell "cat /proc/cmdline 2>/dev/null" | Out-File (Join-Path $outDir "cmdline.txt") -Encoding utf8
    & adb shell "getenforce 2>/dev/null" | Out-File (Join-Path $outDir "selinux.txt") -Encoding utf8
    & adb shell "ls -la /sys/fs/pstore/ 2>/dev/null" | Out-File (Join-Path $outDir "pstore_ls.txt") -Encoding utf8
    & adb logcat -d -b crash -b main -b system | Out-File (Join-Path $outDir "logcat.txt") -Encoding utf8
    Write-Host "  ADB 日志已保存到 $outDir" -ForegroundColor Green
} else {
    Write-Host "[2] 未在 PATH 中检测到 adb，跳过 ADB 抓取。" -ForegroundColor Yellow
}
