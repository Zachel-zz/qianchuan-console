# 千川盯盘后台 · SQLite 在线备份
# 用法：双击根目录 备份数据库.bat；也可在 PowerShell 中执行：
#   powershell -ExecutionPolicy Bypass -File scripts\backup_db.ps1
# 参数：-DbPath / -BackupDir / -Keep 10 / -NoPause（更新脚本调用时不暂停）
#
# 说明：用 Python sqlite3 的 backup API 在线复制数据库，不需要停后端。
#       默认备份到 <仓库根目录>\..\qianchuan-console-backup\auto，
#       默认目录失败时回退到 backend\data\db_backups；只保留最近 Keep 份。
#       数据库文件不存在时视为新装环境，跳过备份并按成功返回。
# 退出码：0 成功或跳过；1 备份失败（找不到 Python、写文件失败等）。

param(
    [string]$DbPath,
    [string]$BackupDir,
    [int]$Keep = 10,
    [switch]$NoPause
)

$ErrorActionPreference = 'Continue'

$scriptDir = $PSScriptRoot
if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $scriptDir

if (-not $DbPath) { $DbPath = Join-Path $root 'backend\data\qianchuan_ops.db' }
$fallbackDir = Join-Path $root 'backend\data\db_backups'
if (-not $BackupDir) {
    $parent = Split-Path -Parent $root
    if (-not $parent) { $parent = $root }
    $BackupDir = Join-Path $parent 'qianchuan-console-backup\auto'
}
if ($Keep -lt 1) { $Keep = 1 }

function Write-Ok([string]$Text) { Write-Host "  [OK] $Text" -ForegroundColor Green }
function Write-Warn([string]$Text) { Write-Host "  [!] $Text" -ForegroundColor Yellow }
function Write-Err([string]$Text) { Write-Host "  [X] $Text" -ForegroundColor Red }
function Write-Note([string]$Text) { Write-Host "    $Text" -ForegroundColor DarkGray }

function Exit-AfterPause {
    param([int]$Code)
    if (-not $NoPause) {
        Write-Host ''
        try { [void](Read-Host '按回车键关闭窗口') } catch { }
    }
    exit $Code
}

function Format-Size {
    param([long]$Bytes)
    if ($Bytes -ge 1GB) { return ('{0:N2} GB' -f ($Bytes / 1GB)) }
    if ($Bytes -ge 1MB) { return ('{0:N2} MB' -f ($Bytes / 1MB)) }
    if ($Bytes -ge 1KB) { return ('{0:N1} KB' -f ($Bytes / 1KB)) }
    return "$Bytes 字节"
}

function Resolve-PythonExe {
    $venv = Join-Path $root 'backend\.venv\Scripts\python.exe'
    if (Test-Path $venv) { return $venv }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { return $cmd.Source }
    return ''
}

# 用 sqlite3 backup API 在线备份；返回备份文件路径和大小，失败抛异常
function Invoke-OnlineBackup {
    param(
        [string]$Directory,
        [string]$PythonExe,
        [string]$Stamp
    )
    if (-not (Test-Path $Directory)) {
        New-Item -ItemType Directory -Path $Directory -Force -ErrorAction Stop | Out-Null
    }
    if (-not (Test-Path -Path $Directory -PathType Container)) {
        throw "无法创建备份目录：$Directory"
    }

    $target = Join-Path $Directory ("qianchuan_ops_{0}.db" -f $Stamp)
    $suffix = 1
    while (Test-Path $target) {
        $target = Join-Path $Directory ("qianchuan_ops_{0}_{1}.db" -f $Stamp, $suffix)
        $suffix++
    }

    $pyCode = 'import sqlite3,sys; s=sqlite3.connect(sys.argv[1]); d=sqlite3.connect(sys.argv[2]); s.backup(d); d.close(); s.close()'
    try {
        & $PythonExe -c $pyCode $DbPath $target
        if ($LASTEXITCODE -ne 0) { throw "Python 退出码 $LASTEXITCODE" }
        if (-not (Test-Path $target)) { throw '没有生成备份文件' }
        $size = (Get-Item $target).Length
        if ($size -le 0) { throw '备份文件大小为 0' }
        return [pscustomobject]@{ Path = $target; Size = $size }
    } catch {
        # 不留下半成品
        if (Test-Path $target) { Remove-Item -Path $target -Force -ErrorAction SilentlyContinue }
        throw
    }
}

# 只保留最近 MaxKeep 份，返回成功删除的文件名
function Remove-OldBackups {
    param([string]$Directory, [int]$MaxKeep)
    $removed = @()
    $files = @(Get-ChildItem -Path $Directory -Filter 'qianchuan_ops_*.db' -File -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending)
    if ($files.Count -le $MaxKeep) { return $removed }
    foreach ($file in @($files | Select-Object -Skip $MaxKeep)) {
        try {
            Remove-Item -Path $file.FullName -Force -ErrorAction Stop
            $removed += $file.Name
        } catch {
            Write-Warn "清理旧备份失败：$($file.Name)（$($_.Exception.Message)）"
        }
    }
    return $removed
}

Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' 千川盯盘后台 · 数据库在线备份' -ForegroundColor Cyan
Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ''

if (-not (Test-Path $DbPath)) {
    Write-Warn "数据库不存在：$DbPath"
    Write-Note '新装环境还没有数据库，已跳过备份。'
    Exit-AfterPause 0
}
Write-Ok "数据库：$DbPath"

$pythonExe = Resolve-PythonExe
if (-not $pythonExe) {
    Write-Err '没有找到 Python，无法执行在线备份。'
    Write-Note '请安装 Python 3.11+，或先双击 启动.bat 让脚本创建 backend\.venv。'
    Write-Note '安装好后重新双击 备份数据库.bat。'
    Exit-AfterPause 1
}
Write-Note "Python：$pythonExe"
Write-Note "默认备份目录：$BackupDir"

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$result = $null
$usedDir = $BackupDir

try {
    $result = Invoke-OnlineBackup -Directory $BackupDir -PythonExe $pythonExe -Stamp $stamp
} catch {
    Write-Warn "默认目录备份失败：$($_.Exception.Message)"
    Write-Note "回退到：$fallbackDir"
    $usedDir = $fallbackDir
    try {
        $result = Invoke-OnlineBackup -Directory $fallbackDir -PythonExe $pythonExe -Stamp $stamp
    } catch {
        Write-Err "备份失败：$($_.Exception.Message)"
        Write-Note '请检查磁盘空间、目录权限，以及数据库文件是否可读。'
        Write-Note '数据库本身不会被修改；修好后重新双击 备份数据库.bat。'
        Exit-AfterPause 1
    }
}

Write-Ok "备份成功：$($result.Path)"
Write-Note ("文件大小：{0}（{1:N0} 字节）" -f (Format-Size $result.Size), $result.Size)

$removed = @(Remove-OldBackups -Directory $usedDir -MaxKeep $Keep)
if ($removed.Count -gt 0) {
    Write-Ok "已清理 $($removed.Count) 份旧备份，只保留最近 $Keep 份"
    foreach ($name in $removed) { Write-Note "已删除：$name" }
} else {
    Write-Note "保留策略：该目录最多保留最近 $Keep 份备份"
}

Exit-AfterPause 0
