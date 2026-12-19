# 千川盯盘台 · 全域历史冷备（P1-4）
# 冻结 -> 校验行数 -> 恢复读取演练；也可列目录、按保留份数清理、估算容量。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Verify
#   powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action RestoreRead
#   powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action List
#   powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Prune -Keep 8
#   powershell -ExecutionPolicy Bypass -File scripts\freeze-archive.ps1 -Action Estimate -Copies 8
#
# 边界：只读生产库（PRAGMA query_only），用 SQLite 在线备份 API 取一致副本；
#       恢复读取只写 <归档目录>\_restore 临时副本，不覆盖 backend\data\qianchuan_ops.db。

param(
    [ValidateSet('Freeze', 'Verify', 'RestoreRead', 'List', 'Prune', 'Estimate')]
    [string]$Action = 'Freeze',
    [string]$Db = '',
    [string]$ArchiveRoot = '',
    [string]$Archive = '',
    [string]$Cutover = '2026-08-01',
    [int]$Keep = 8,
    [int]$Copies = 8,
    [switch]$NoPause
)

$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }

$scriptDir = $PSScriptRoot
if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $scriptDir

if (-not $Db) { $Db = Join-Path $root 'backend\data\qianchuan_ops.db' }
if (-not $ArchiveRoot) { $ArchiveRoot = Join-Path $root 'backups\archive' }

function Resolve-Python {
    $venv = Join-Path $root 'backend\.venv\Scripts\python.exe'
    if (Test-Path $venv) { return $venv }
    foreach ($name in @('python', 'py')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) { return $cmd.Source }
    }
    return ''
}

$python = Resolve-Python
if (-not $python) {
    Write-Host '  [X] 没有找到 Python：请先执行 start.ps1 创建 backend\.venv，或把 python 加入 PATH' -ForegroundColor Red
    if (-not $NoPause) { try { [void](Read-Host '按回车键关闭窗口') } catch { } }
    exit 2
}

$script = Join-Path $scriptDir 'archive_db.py'
$argsList = @()

switch ($Action) {
    'Freeze' {
        $argsList = @($script, 'freeze', '--db', $Db, '--archive-root', $ArchiveRoot, '--cutover', $Cutover)
    }
    'Verify' {
        $target = if ($Archive) { $Archive } else { $ArchiveRoot }
        $argsList = @($script, 'verify', '--archive', $target)
    }
    'RestoreRead' {
        $target = if ($Archive) { $Archive } else { $ArchiveRoot }
        $argsList = @($script, 'restore-read', '--archive', $target)
    }
    'List' {
        $argsList = @($script, 'list', '--archive-root', $ArchiveRoot)
    }
    'Prune' {
        $argsList = @($script, 'prune', '--archive-root', $ArchiveRoot, '--keep', "$Keep")
    }
    'Estimate' {
        $target = if ($Archive) { $Archive } else { $ArchiveRoot }
        $argsList = @($script, 'estimate', '--archive', $target, '--copies', "$Copies")
    }
}

& $python @argsList
$code = $LASTEXITCODE
if ($null -eq $code) { $code = 0 }

if (-not $NoPause) {
    Write-Host ''
    try { [void](Read-Host '按回车键关闭窗口') } catch { }
}
exit $code
