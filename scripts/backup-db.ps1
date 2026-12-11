# 千川盯盘后台 · 数据库备份（手动运行 / 任务计划调用）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1 -Keep 14 -BackupDir D:\backup\qianchuan
#   powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1 -Quiet   # 任务计划用，不打印进度
# 退出码：0 成功；1 失败（同时会写 backups\备份失败.txt 并弹窗提示）

param(
    [string]$DbPath,
    [string]$BackupDir,
    [int]$Keep = 30,
    [switch]$Quiet
)

$ErrorActionPreference = 'Continue'

$root = $PSScriptRoot
if (-not $root) { $root = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $root

$logPath = Join-Path $root 'logs\备份.log'
$backupOut = $BackupDir
if (-not $backupOut) { $backupOut = Join-Path $root 'backups' }

$pythonExe = Join-Path $root 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $pythonExe)) {
    $pythonExe = 'python'
}

$scriptPath = Join-Path $root 'scripts\backup_db.py'
if (-not (Test-Path $scriptPath)) {
    Write-Host "  [X] 找不到备份脚本：$scriptPath" -ForegroundColor Red
    exit 1
}

$argsList = @($scriptPath, '--keep', "$Keep", '--out', $backupOut, '--log', $logPath)
if ($DbPath) { $argsList += @('--db', $DbPath) }

if (-not $Quiet) {
    Write-Host '==========================================================' -ForegroundColor Cyan
    Write-Host ' 千川盯盘后台 · 数据库备份' -ForegroundColor Cyan
    Write-Host '==========================================================' -ForegroundColor Cyan
}

$output = & $pythonExe @argsList 2>&1
$code = $LASTEXITCODE
if (-not $Quiet) {
    foreach ($line in $output) { Write-Host $line }
}

if ($code -ne 0) {
    # 失败提示：控制台 + 弹窗 + 文件标记；任务计划在后台运行时会留下明确痕迹
    Write-Host "  [X] 备份失败，详见 $logPath" -ForegroundColor Red
    try {
        $wsh = New-Object -ComObject WScript.Shell
        $msg = "数据库备份失败。`n`n详情：$logPath`n标记文件：$(Join-Path $backupOut '备份失败.txt')`n`n请检查数据库文件是否被占用、磁盘空间是否充足。"
        $null = $wsh.Popup($msg, 30, '千川盯盘后台 · 备份失败', 48)
    } catch { }
    exit 1
}

if (-not $Quiet) {
    Write-Host "  备份目录：$backupOut" -ForegroundColor Green
    Write-Host "  日志文件：$logPath" -ForegroundColor DarkGray
}
exit 0
