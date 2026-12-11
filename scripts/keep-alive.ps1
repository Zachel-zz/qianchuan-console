# 千川盯盘后台 · 守护脚本（保活）
# 由计划任务 QianchuanOps-KeepAlive 每分钟调用一次。
# 作用：检查 8000 / 5173 是否在监听、健康接口是否可用；发现不在就调用 start.ps1 重新拉起。
# 这样即使 node / python 中途崩溃、被误关、或注销后重登，服务都会在 1 分钟内自动恢复，不依赖任何终端窗口。
# 手动执行：powershell -NoProfile -ExecutionPolicy Bypass -File scripts\keep-alive.ps1

param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173
)

$ErrorActionPreference = 'Continue'
$root = $PSScriptRoot
if (-not $root) { $root = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $root
$startScript = Join-Path $root 'start.ps1'
$logsDir = Join-Path $root 'logs'
$logPath = Join-Path $logsDir '守护.log'
$startLog = Join-Path $root '启动日志.txt'

if (-not (Test-Path $logsDir)) { New-Item -ItemType Directory -Path $logsDir -Force | Out-Null }

function Write-DaemonLog([string]$text) {
    $line = '[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $text
    try { Add-Content -Path $logPath -Value $line -Encoding UTF8 } catch { }
    # 只保留最近 500 行，避免日志膨胀
    try {
        $all = @(Get-Content -Path $logPath -ErrorAction SilentlyContinue)
        if ($all.Count -gt 500) { Set-Content -Path $logPath -Value ($all[-500..-1]) -Encoding UTF8 }
    } catch { }
}

function Test-Port([int]$Port) {
    foreach ($addr in @('127.0.0.1', '::1')) {
        try {
            $client = New-Object Net.Sockets.TcpClient
            $iar = $client.BeginConnect($addr, $Port, $null, $null)
            if ($iar.AsyncWaitHandle.WaitOne(400)) {
                $client.EndConnect($iar)
                $client.Close()
                return $true
            }
            $client.Close()
        } catch { }
    }
    return $false
}

function Test-Http([string]$Url) {
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500)
    } catch { return $false }
}

$backendPortOk = Test-Port $BackendPort
$frontendPortOk = Test-Port $FrontendPort
$backendHttpOk = $false
if ($backendPortOk) { $backendHttpOk = Test-Http "http://127.0.0.1:$BackendPort/api/v1/health" }

if ($backendPortOk -and $frontendPortOk -and $backendHttpOk) { exit 0 }

# 有异常：记录现场（只在异常时写日志，避免每分钟刷屏）
$reason = @()
if (-not $backendPortOk) { $reason += "后端端口 $BackendPort 未监听" } elseif (-not $backendHttpOk) { $reason += "后端健康检查失败" }
if (-not $frontendPortOk) { $reason += "前端端口 $FrontendPort 未监听" }
Write-DaemonLog ("检测到异常：" + ($reason -join '；') + ' → 尝试拉起服务')

if (-not (Test-Path $startScript)) {
    Write-DaemonLog "找不到启动脚本：$startScript"
    exit 1
}

# 用独立子进程拉起，脱离本任务的进程树，任务结束后服务继续运行
$args = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Background -NoBrowser -NoWait -BackendPort {1} -FrontendPort {2}' -f $startScript, $BackendPort, $FrontendPort
Start-Process -FilePath 'powershell.exe' -ArgumentList $args -WindowStyle Hidden | Out-Null

# 等待最多 90 秒确认恢复
$deadline = (Get-Date).AddSeconds(90)
$ok = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 3
    if ((Test-Port $BackendPort) -and (Test-Port $FrontendPort) -and (Test-Http "http://127.0.0.1:$BackendPort/api/v1/health")) { $ok = $true; break }
}

if ($ok) {
    Write-DaemonLog '恢复成功：前后端均已就绪'
    if (Test-Path $startLog) {
        $tail = @(Get-Content -Path $startLog -Tail 5 -ErrorAction SilentlyContinue)
        foreach ($l in $tail) { Write-DaemonLog ("  启动日志 | " + $l) }
    }
    exit 0
} else {
    Write-DaemonLog '恢复失败：90 秒内仍未就绪，请查看 logs\后端.log 与 logs\前端.log'
    exit 1
}
