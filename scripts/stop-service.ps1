# 千川盯盘后台 · 停止服务
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\stop-service.ps1                 # 只停进程
#   powershell -ExecutionPolicy Bypass -File scripts\stop-service.ps1 -StopTasks       # 先停任务再停进程（推荐）
# 说明：-StopTasks 会同时停掉任务计划里的 QianchuanOps-Web，避免「失败自动重启」把进程又拉起来。
#      不会取消开机自启；要彻底取消自启请运行 scripts\install-autostart.ps1 -Remove

param(
    [switch]$StopTasks,
    [int[]]$Ports = @(5173, 8000)
)

$ErrorActionPreference = 'Continue'

function Write-Ok([string]$t) { Write-Host "  [OK] $t" -ForegroundColor Green }
function Write-Warn([string]$t) { Write-Host "  [!] $t" -ForegroundColor Yellow }
function Write-Note([string]$t) { Write-Host "  $t" -ForegroundColor DarkGray }

Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' 千川盯盘后台 · 停止服务' -ForegroundColor Cyan
Write-Host '==========================================================' -ForegroundColor Cyan

if ($StopTasks) {
    $taskName = 'QianchuanOps-Web'
    $null = schtasks /query /tn "$taskName" 2>&1
    if ($LASTEXITCODE -eq 0) {
        try {
            Stop-ScheduledTask -TaskName $taskName -ErrorAction Stop
            Write-Ok "已停止任务：$taskName"
        } catch {
            $null = schtasks /end /tn "$taskName" 2>&1
            if ($LASTEXITCODE -eq 0) { Write-Ok "已停止任务：$taskName" } else { Write-Warn "停止任务失败：$taskName（可能已是停止状态）" }
        }
    } else {
        Write-Note "任务不存在：$taskName"
    }
}

foreach ($port in $Ports) {
    $connections = @()
    try { $connections = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop) } catch { }
    if ($connections.Count -eq 0) {
        Write-Note "端口 $port 没有进程在监听"
        continue
    }
    $ownerIds = @($connections | Select-Object -ExpandProperty OwningProcess -Unique)
    foreach ($procId in $ownerIds) {
        $procName = ''
        try { $procName = (Get-Process -Id $procId -ErrorAction Stop).ProcessName } catch { }
        try {
            Stop-Process -Id $procId -Force -ErrorAction Stop
            Write-Ok "已停止端口 $port 的进程：$procName（PID $procId）"
        } catch {
            Write-Warn "结束进程失败：$procName（PID $procId），可能需要管理员权限"
        }
    }
}

Start-Sleep -Seconds 1
$still = @()
foreach ($port in $Ports) {
    try {
        $c = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop
        if ($c) { $still += $port }
    } catch { }
}
if ($still.Count -gt 0) {
    Write-Warn ("端口仍在监听：{0}，请稍后重试或检查是否有其它程序占用" -f ($still -join ', '))
    exit 1
}
Write-Ok '服务已停止'
exit 0
