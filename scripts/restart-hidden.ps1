# 千川盯盘后台 · 隐藏重启（唯一推荐的重启方式）
# 用法：powershell -ExecutionPolicy Bypass -File scripts\restart-hidden.ps1
# 说明：先停掉 8000/5173 上的进程，再通过计划任务 QianchuanOps-Web 以隐藏方式拉起，
#      不会弹出任何命令行窗口。不要用 `python -m uvicorn ...` 直接前台启动，
#      那样会弹出一个可见的控制台窗口，并且绕过守护脚本。

param(
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$TaskName = 'QianchuanOps-Web',
    [int]$TimeoutSeconds = 90
)

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
$stopScript = Join-Path $root 'scripts\stop-service.ps1'

function Write-Ok([string]$t) { Write-Host "  [OK] $t" -ForegroundColor Green }
function Write-Warn([string]$t) { Write-Host "  [!] $t" -ForegroundColor Yellow }

if (-not (Test-Path $stopScript)) { Write-Warn "找不到停止脚本：$stopScript"; exit 1 }

& powershell.exe -NoProfile -ExecutionPolicy Bypass -File $stopScript -StopTasks -Ports $BackendPort, $FrontendPort
if ($LASTEXITCODE -ne 0) { Write-Warn '停止阶段有残留，继续尝试用计划任务拉起'; }

Start-ScheduledTask -TaskName $TaskName

$deadline = (Get-Date).AddSeconds($TimeoutSeconds)
$ok = $false
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 2
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/api/v1/health" -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
        if ($resp.StatusCode -eq 200) { $ok = $true; break }
    } catch { }
}

if ($ok) {
    Write-Ok "后端已恢复：http://127.0.0.1:$BackendPort/api/v1/health"
    Write-Ok '服务由计划任务 QianchuanOps-Web 隐藏托管，不产生可见窗口'
    exit 0
}
Write-Warn "90 秒内未就绪，请查看 logs\后端.log 与 logs\守护.log"
exit 1
