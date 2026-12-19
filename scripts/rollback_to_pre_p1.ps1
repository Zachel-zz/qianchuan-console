# 千川盯盘后台 · 一键回滚到 P1 前（tag: pre-p1）
# 用法：双击根目录 回滚到P1前.bat；也可在 PowerShell 中执行：
#   powershell -ExecutionPolicy Bypass -File scripts\rollback_to_pre_p1.ps1
#
# 做的事：
#   1) 先把本脚本复制到 %TEMP% 再执行（切到 pre-p1 后仓库里的本脚本会消失）；
#   2) 校验 git 仓库、工作区干净（有未提交/未跟踪文件即中止，不 stash、不 reset）；
#   3) 调用 scripts\backup_db.ps1 在线备份数据库（存在才调，失败即中止）；
#   4) git fetch --tags → 确认 pre-p1 → git checkout --detach pre-p1；
#   5) 有 frontend\dist 时先备份再 npm run build，失败恢复旧 dist 并中止；
#   6) 调用 scripts\stop-service.ps1 停服务，等 8000 释放（最多 30 秒）；
#   7) 计划任务模式走 restart-hidden.ps1，否则走 启动.bat，并校验健康接口 200；
#   8) 提示当前处于 pre-p1（detached），回最新版双击 更新到最新.bat。
#
# 边界：不 force、不删分支、不修改数据库内容；所有失败都会暂停等回车。
# 退出码：0 成功；1 环境/仓库校验失败；2 有未提交改动；3 备份失败；4 tag/切换失败；5 前端构建失败；6 停止/启动/健康检查失败。

param(
    [string]$RepoRoot,
    [switch]$NoPause
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
$env:GIT_PAGER = 'cat'
$env:GIT_TERMINAL_PROMPT = '0'

$RollbackTag = 'pre-p1'
$BackendPort = 8000
$TaskName = 'QianchuanOps-Web'

$scriptDir = $PSScriptRoot
if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = $RepoRoot
if (-not $root) { $root = Split-Path -Parent $scriptDir }
try { $root = [IO.Path]::GetFullPath($root) } catch { }
$root = $root.TrimEnd('\', '/')

function Write-Step([string]$Text) {
    Write-Host ''
    Write-Host " $Text" -ForegroundColor Cyan
}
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

function Stop-WithError {
    param(
        [string]$Reason,
        [string[]]$Hints = @(),
        [int]$Code = 1
    )
    Write-Host ''
    Write-Host '==========================================================' -ForegroundColor Red
    Write-Host ' 回滚中止' -ForegroundColor Red
    Write-Host ''
    Write-Host " 原因：$Reason" -ForegroundColor Yellow
    foreach ($hint in $Hints) {
        if ($hint) { Write-Host " 处理：$hint" -ForegroundColor Gray }
    }
    Write-Host '==========================================================' -ForegroundColor Red
    Exit-AfterPause $Code
}

function Get-TempRoot {
    if ($env:TEMP) {
        return ([IO.Path]::GetFullPath($env:TEMP)).TrimEnd('\', '/')
    }
    return ([IO.Path]::GetTempPath()).TrimEnd('\', '/')
}

function Test-InTemp {
    param([string]$Path)
    if (-not $Path) { return $false }
    try {
        $tempRoot = Get-TempRoot
        $full = [IO.Path]::GetFullPath($Path)
        return $full.StartsWith($tempRoot + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)
    } catch {
        return $false
    }
}

function Resolve-PowerShellHost {
    if ($PSHOME) {
        foreach ($name in @('powershell.exe', 'pwsh.exe', 'pwsh')) {
            $candidate = Join-Path $PSHOME $name
            if (Test-Path $candidate) { return $candidate }
        }
    }
    foreach ($name in @('powershell.exe', 'pwsh')) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd -and $cmd.Source) { return $cmd.Source }
    }
    return ''
}

function Test-GitExe {
    param([string]$Path)
    if (-not $Path -or -not (Test-Path $Path)) { return $false }
    try {
        $out = @(& $Path --version 2>&1 | ForEach-Object { [string]$_ })
        if ($LASTEXITCODE -ne 0) { return $false }
        return (($out -join ' ') -match 'git version')
    } catch {
        return $false
    }
}

function Resolve-GitExe {
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -and (Test-GitExe $cmd.Source)) { return $cmd.Source }

    $localAppData = $env:LOCALAPPDATA
    if ($localAppData) {
        $desktopRoot = Join-Path $localAppData 'GitHubDesktop'
        if (Test-Path $desktopRoot) {
            $bundled = @()
            foreach ($dir in @(Get-ChildItem -Path $desktopRoot -Directory -Filter 'app-*' -ErrorAction SilentlyContinue)) {
                $candidate = Join-Path $dir.FullName 'resources\app\git\cmd\git.exe'
                if (-not (Test-Path $candidate)) { continue }
                $ver = [version]'0.0'
                if ($dir.Name -match '^app-(\d+(?:\.\d+)*)') {
                    try { $ver = [version]$Matches[1] } catch { }
                }
                $bundled += [pscustomobject]@{ Version = $ver; Path = $candidate }
            }
            foreach ($item in @($bundled | Sort-Object Version -Descending)) {
                if (Test-GitExe $item.Path) { return $item.Path }
            }
        }
    }

    $candidates = @()
    if ($env:ProgramFiles) { $candidates += (Join-Path $env:ProgramFiles 'Git\cmd\git.exe') }
    if (${env:ProgramFiles(x86)}) { $candidates += (Join-Path ${env:ProgramFiles(x86)} 'Git\cmd\git.exe') }
    if ($localAppData) { $candidates += (Join-Path $localAppData 'Programs\Git\cmd\git.exe') }
    foreach ($candidate in $candidates) {
        if (Test-GitExe $candidate) { return $candidate }
    }
    return ''
}

function Invoke-Git {
    param([string[]]$Arguments)
    $lines = @(& $script:GitExe --no-pager -c core.quotepath=false -C $root @Arguments 2>&1 | ForEach-Object { [string]$_ })
    return [pscustomobject]@{ Code = $LASTEXITCODE; Lines = $lines }
}

function Test-IsAdmin {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

function Test-TaskExists {
    param([string]$Name)
    $schtasks = Get-Command schtasks -ErrorAction SilentlyContinue
    if (-not $schtasks) { return $false }
    $null = & $schtasks.Source /query /tn "$Name" 2>&1
    return ($LASTEXITCODE -eq 0)
}

function Test-PortListening {
    param([int]$Port)
    try {
        $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
        foreach ($endpoint in $listeners) {
            if ($endpoint.Port -eq $Port) { return $true }
        }
        return $false
    } catch { }
    foreach ($address in @('127.0.0.1', '::1')) {
        try {
            $client = New-Object Net.Sockets.TcpClient
            $iar = $client.BeginConnect($address, $Port, $null, $null)
            $connected = $iar.AsyncWaitHandle.WaitOne(400)
            if ($connected) { $client.EndConnect($iar) }
            $client.Close()
            if ($connected) { return $true }
        } catch { }
    }
    return $false
}

function Wait-PortReleased {
    param([int]$Port, [int]$TimeoutSeconds = 30)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if (-not (Test-PortListening $Port)) { return $true }
        Start-Sleep -Milliseconds 500
    }
    return (-not (Test-PortListening $Port))
}

function Wait-BackendHealth {
    param([int]$TimeoutSeconds = 120)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri "http://127.0.0.1:$BackendPort/api/v1/health" -UseBasicParsing -TimeoutSec 5 -ErrorAction Stop
            if ($resp.StatusCode -eq 200) { return $true }
        } catch { }
        Start-Sleep -Seconds 3
    }
    return $false
}

function Resolve-Npm {
    $npm = ''
    $info = Get-Command npm -ErrorAction SilentlyContinue
    if ($info) { $npm = $info.Source }
    if ($npm -and $npm -match '\.ps1$') {
        $sibling = Join-Path (Split-Path $npm) 'npm.cmd'
        if (Test-Path $sibling) { $npm = $sibling }
    }
    if (-not $npm) {
        foreach ($candidate in @('C:\Program Files\nodejs\npm.cmd', 'C:\Program Files (x86)\nodejs\npm.cmd')) {
            if (Test-Path $candidate) { $npm = $candidate; break }
        }
    }
    return $npm
}

function Start-Launcher {
    $batPath = Join-Path $root '启动.bat'
    if (-not (Test-Path $batPath)) {
        Write-Warn "找不到启动脚本：$batPath"
        return $false
    }
    try {
        Start-Process -FilePath $batPath -WorkingDirectory $root | Out-Null
        return $true
    } catch {
        Write-Warn "拉起 启动.bat 失败：$($_.Exception.Message)"
        return $false
    }
}

function Restore-DistBackup {
    param([string]$DistDir, [string]$BackupDir)
    try {
        if (Test-Path $DistDir) { Remove-Item -LiteralPath $DistDir -Recurse -Force -ErrorAction Stop }
        Copy-Item -LiteralPath $BackupDir -Destination $DistDir -Recurse -Force -ErrorAction Stop
        return $true
    } catch {
        return $false
    }
}

$script:PowerShellHost = Resolve-PowerShellHost

# ---------------- 自我保护：复制到 %TEMP% 再执行 ----------------
$currentScript = $PSCommandPath
if (-not $currentScript) { $currentScript = $MyInvocation.MyCommand.Path }
if ($currentScript -and -not (Test-InTemp $currentScript)) {
    if (-not $script:PowerShellHost) {
        Stop-WithError '找不到可用的 PowerShell，无法把自己复制到临时目录。' @(
            '请从开始菜单重新打开 PowerShell 后再运行，或联系运维。'
        ) 1
    }
    $tempRoot = Get-TempRoot
    if (-not (Test-Path $tempRoot)) {
        Stop-WithError "临时目录不存在：$tempRoot" @(
            '请检查系统 TEMP 环境变量，或联系运维。'
        ) 1
    }
    $tempScript = Join-Path $tempRoot ("qianchuan-rollback-pre-p1-{0}.ps1" -f ([guid]::NewGuid().ToString('N')))
    try {
        Copy-Item -LiteralPath $currentScript -Destination $tempScript -Force -ErrorAction Stop
    } catch {
        Stop-WithError '无法把回滚脚本复制到临时目录，已中止。' @(
            "临时目录：$tempRoot",
            "错误：$($_.Exception.Message)",
            '请检查磁盘空间和临时目录权限，或联系运维。'
        ) 1
    }
    $relaunchArgs = @('-NoProfile')
    if ($env:OS -eq 'Windows_NT') { $relaunchArgs += @('-ExecutionPolicy', 'Bypass') }
    $relaunchArgs += @('-File', $tempScript, '-RepoRoot', $root)
    if ($NoPause) { $relaunchArgs += '-NoPause' }
    & $script:PowerShellHost @relaunchArgs
    exit $LASTEXITCODE
}

Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' 千川盯盘后台 · 回滚到 P1 前（pre-p1）' -ForegroundColor Cyan
Write-Host '==========================================================' -ForegroundColor Cyan

# ---------------- 1/8 环境与仓库 ----------------
Write-Step '[1/8] 检查 git 与仓库'

$script:GitExe = Resolve-GitExe
if (-not $script:GitExe) {
    Stop-WithError '本机没有找到可用的 git。' @(
        '请安装 Git for Windows（https://git-scm.com/download/win），装好后重新双击 回滚到P1前.bat。',
        '如果平时只用 GitHub Desktop，请先启动它一次，让自带 git 落地后再试。'
    ) 1
}
Write-Ok "git：$script:GitExe"

$topRes = Invoke-Git -Arguments @('rev-parse', '--show-toplevel')
if ($topRes.Code -ne 0) {
    Stop-WithError "当前目录不是 git 仓库：$root" @(
        '请确认 回滚到P1前.bat 放在 qianchuan-console 仓库根目录。'
    ) 1
}
$topPath = (($topRes.Lines | Where-Object { $_ -and $_.Trim() } | Select-Object -First 1) -as [string]).Trim()
try { $topPath = ([IO.Path]::GetFullPath($topPath)).TrimEnd('\', '/') } catch { }
if ($topPath -ne $root) {
    Stop-WithError '脚本所在目录与 git 仓库根目录不一致。' @(
        "脚本认为的仓库根目录：$root",
        "git 实际返回的根目录：$topPath",
        '请把 回滚到P1前.bat 放回仓库根目录后再运行。'
    ) 1
}
Write-Ok "仓库根目录：$root"

# ---------------- 2/8 工作区检查 ----------------
Write-Step '[2/8] 检查未提交改动'

$statusRes = Invoke-Git -Arguments @('status', '--porcelain=v1')
if ($statusRes.Code -ne 0) {
    Stop-WithError '读取 git 状态失败。' @(
        '请关掉可能占用仓库的编辑器/同步工具后重试。'
    ) 1
}
$dirty = @($statusRes.Lines | Where-Object { $_ -and $_.Trim() })
if ($dirty.Count -gt 0) {
    Write-Err "检测到 $($dirty.Count) 项未提交改动，不能回滚。"
    foreach ($line in ($dirty | Select-Object -First 10)) { Write-Note $line }
    if ($dirty.Count -gt 10) { Write-Note "……其余 $($dirty.Count - 10) 项已省略" }
    Stop-WithError '本地有未提交的改动。' @(
        '本脚本不会 stash、reset 或覆盖任何改动，请先提交或备份后再回滚。',
        '未跟踪文件也会被视为改动，请先移出仓库目录。'
    ) 2
}
Write-Ok '工作区干净'

# ---------------- 3/8 备份数据库 ----------------
Write-Step '[3/8] 备份数据库'

$backupScript = Join-Path $root 'scripts\backup_db.ps1'
if (Test-Path $backupScript) {
    Write-Note '调用 scripts\backup_db.ps1 在线备份（不需要停后端）...'
    $backupArgs = @('-NoProfile')
    if ($env:OS -eq 'Windows_NT') { $backupArgs += @('-ExecutionPolicy', 'Bypass') }
    $backupArgs += @('-File', $backupScript, '-NoPause')
    $backupExit = 1
    try {
        & $script:PowerShellHost @backupArgs
        $backupExit = $LASTEXITCODE
    } catch {
        Write-Warn "调用备份脚本失败：$($_.Exception.Message)"
    }
    if ($backupExit -ne 0) {
        Stop-WithError '数据库备份失败，已中止回滚（未切换版本）。' @(
            '请检查磁盘空间和数据库文件权限，或先双击 备份数据库.bat 查看详细原因。',
            '修复后重新双击 回滚到P1前.bat。'
        ) 3
    }
    Write-Ok '数据库备份完成'
} else {
    Write-Warn '未找到 scripts\backup_db.ps1，跳过数据库备份。'
}

# ---------------- 4/8 获取标签并切换 ----------------
Write-Step '[4/8] 获取 pre-p1 标签并切换'

$fetchRes = Invoke-Git -Arguments @('fetch', '--tags', 'origin')
if ($fetchRes.Code -ne 0) {
    foreach ($line in $fetchRes.Lines) { if ($line.Trim()) { Write-Note $line } }
    Stop-WithError 'git fetch --tags 失败（网络或 GitHub 凭据问题）。' @(
        '确认本机能上网，并能打开 https://github.com。',
        '本地代码没有被修改，可修好网络后重新双击 回滚到P1前.bat。'
    ) 4
}
Write-Ok '已获取远端标签'

$tagRes = Invoke-Git -Arguments @('rev-parse', '--verify', "refs/tags/$RollbackTag^{commit}")
$tagHash = ''
if ($tagRes.Code -eq 0) {
    $tagHash = (($tagRes.Lines | Where-Object { $_ -and $_.Trim() } | Select-Object -First 1) -as [string]).Trim()
}
if (-not $tagHash) {
    Stop-WithError "找不到标签 $RollbackTag。" @(
        '请确认运维已经把 pre-p1 标签推送到 origin。',
        '也可以请运维确认标签名；本脚本不会自行猜测版本或使用其它提交。'
    ) 4
}
$tagShort = $tagHash
if ($tagHash.Length -gt 7) { $tagShort = $tagHash.Substring(0, 7) }
Write-Ok "$RollbackTag → $tagShort"

$checkoutRes = Invoke-Git -Arguments @('checkout', '--detach', $RollbackTag)
if ($checkoutRes.Code -ne 0) {
    foreach ($line in $checkoutRes.Lines) { if ($line.Trim()) { Write-Note $line } }
    Stop-WithError "切换到 $RollbackTag 失败。" @(
        '请把上面 git 的提示发给开发/运维处理；本脚本不会强制覆盖。',
        '工作区已确认干净，理论上不应冲突。'
    ) 4
}
Write-Ok "已切换到 $RollbackTag（detached HEAD）"

# ---------------- 5/8 前端构建 ----------------
Write-Step '[5/8] 前端构建'

$frontendDir = Join-Path $root 'frontend'
$distDir = Join-Path $frontendDir 'dist'
$distBackup = ''

if (Test-Path $distDir) {
    $distBackup = Join-Path (Get-TempRoot) ("qianchuan-dist-backup-{0}" -f ([guid]::NewGuid().ToString('N')))
    try {
        Copy-Item -LiteralPath $distDir -Destination $distBackup -Recurse -Force -ErrorAction Stop
    } catch {
        Stop-WithError '备份 frontend\dist 失败，已中止（未停止服务）。' @(
            "错误：$($_.Exception.Message)",
            '代码已切到 pre-p1，但服务仍运行旧版本；可双击 更新到最新.bat 回到最新版。'
        ) 5
    }
    Write-Note "已备份旧 dist：$distBackup"

    if (-not (Test-Path (Join-Path $frontendDir 'node_modules'))) {
        Remove-Item -LiteralPath $distBackup -Recurse -Force -ErrorAction SilentlyContinue
        Stop-WithError 'frontend\node_modules 不存在，无法构建 pre-p1 前端。' @(
            '请先双击 更新到最新.bat 回到最新版，运行 启动.bat 安装依赖后再回滚。',
            '本次没有停止/重启服务，旧版本仍在运行。'
        ) 5
    }
    $npmCmd = Resolve-Npm
    if (-not $npmCmd) {
        Remove-Item -LiteralPath $distBackup -Recurse -Force -ErrorAction SilentlyContinue
        Stop-WithError '没有找到 Node.js / npm，无法构建 pre-p1 前端。' @(
            '请安装 Node.js 18 LTS 后重试。',
            '本次没有停止/重启服务，旧版本仍在运行。'
        ) 5
    }

    Write-Note "使用 npm：$npmCmd"
    Write-Note '正在构建 pre-p1 前端，请勿关闭窗口...'
    $buildExit = 1
    Push-Location $frontendDir
    try {
        & $npmCmd run build
        $buildExit = $LASTEXITCODE
    } catch {
        Write-Warn "执行 npm run build 失败：$($_.Exception.Message)"
    } finally {
        Pop-Location
    }

    if ($buildExit -ne 0) {
        $restoreHint = ''
        if (Restore-DistBackup -DistDir $distDir -BackupDir $distBackup) {
            Remove-Item -LiteralPath $distBackup -Recurse -Force -ErrorAction SilentlyContinue
            $restoreHint = '旧 dist 已恢复。'
        } else {
            $restoreHint = "恢复旧 dist 失败，备份保留在：$distBackup"
        }
        Stop-WithError "pre-p1 前端构建失败（退出码 $buildExit）。" @(
            $restoreHint,
            '本次没有停止/重启服务，旧版本仍在运行。',
            '要回到最新版：双击 更新到最新.bat。'
        ) 5
    }

    Remove-Item -LiteralPath $distBackup -Recurse -Force -ErrorAction SilentlyContinue
    Write-Ok '前端构建完成，dist 已对应 pre-p1'
} else {
    Write-Note '未检测到 frontend\dist：按 5173 开发模式处理，跳过构建；刷新浏览器即可。'
}

# ---------------- 6/8 停止旧服务 ----------------
Write-Step '[6/8] 停止旧服务'

$isAdmin = Test-IsAdmin
$taskExists = Test-TaskExists $TaskName
$useTaskRestart = ($taskExists -and $isAdmin)

if ($taskExists -and -not $isAdmin) {
    Stop-WithError "检测到计划任务 $TaskName，但当前窗口不是管理员，无法安全重启。" @(
        '请关闭本窗口，右键 回滚到P1前.bat →「以管理员身份运行」。',
        '本次没有停止服务，旧版本仍在运行；代码已切到 pre-p1，可双击 更新到最新.bat 回最新版。'
    ) 6
}

$stopScript = Join-Path $root 'scripts\stop-service.ps1'
if (-not (Test-Path $stopScript)) {
    Stop-WithError "找不到停止脚本：$stopScript" @(
        '无法确认旧后端已退出；为避免复用旧进程，本次不会启动新服务。',
        '请手动关闭 8000/5173 的后端/前端窗口，然后双击 启动.bat。'
    ) 6
}

$stopArgs = @('-NoProfile')
if ($env:OS -eq 'Windows_NT') { $stopArgs += @('-ExecutionPolicy', 'Bypass') }
$stopArgs += @('-File', $stopScript)
if ($useTaskRestart) { $stopArgs += '-StopTasks' }
Write-Note '正在停止旧服务（8000/5173）...'
$stopExit = 1
try {
    & $script:PowerShellHost @stopArgs
    $stopExit = $LASTEXITCODE
} catch {
    Write-Warn "调用停止脚本失败：$($_.Exception.Message)"
}
if ($stopExit -ne 0) {
    Stop-WithError '停止旧服务失败。' @(
        '为避免复用旧进程，本次不会启动新服务。',
        '请手动关闭后端/前端窗口后双击 启动.bat，或联系运维。'
    ) 6
}

Write-Note "等待端口 $BackendPort 释放（最多 30 秒）..."
if (-not (Wait-PortReleased -Port $BackendPort -TimeoutSeconds 30)) {
    Stop-WithError "停止后 30 秒内端口 $BackendPort 仍被占用。" @(
        '为避免复用旧进程，本次不会启动新服务。',
        '请手动关闭占用 8000 的进程后双击 启动.bat。'
    ) 6
}
Write-Ok "端口 $BackendPort 已释放"

# ---------------- 7/8 启动并检查健康 ----------------
Write-Step '[7/8] 启动并检查健康接口'

if ($useTaskRestart) {
    $restartScript = Join-Path $root 'scripts\restart-hidden.ps1'
    if (-not (Test-Path $restartScript)) {
        Stop-WithError "找不到重启脚本：$restartScript" @(
            '代码已切换到 pre-p1，但服务尚未启动；请联系运维。'
        ) 6
    }
    Write-Note "调用 restart-hidden.ps1（计划任务 $TaskName）..."
    $restartArgs = @('-NoProfile')
    if ($env:OS -eq 'Windows_NT') { $restartArgs += @('-ExecutionPolicy', 'Bypass') }
    $restartArgs += @('-File', $restartScript)
    $restartExit = 1
    try {
        & $script:PowerShellHost @restartArgs
        $restartExit = $LASTEXITCODE
    } catch {
        Write-Warn "调用重启脚本失败：$($_.Exception.Message)"
    }
    if ($restartExit -ne 0) {
        Stop-WithError 'restart-hidden.ps1 返回失败，服务可能没有恢复。' @(
            '请查看 logs\后端.log、logs\前端.log、logs\守护.log。',
            '代码已经切到 pre-p1，修复后可再次运行本脚本或双击 启动.bat。'
        ) 6
    }
} else {
    Write-Note '没有使用计划任务，使用 启动.bat 启动...'
    if (-not (Start-Launcher)) {
        Stop-WithError '旧进程已停止，但拉起 启动.bat 失败。' @(
            '请手动双击仓库根目录的 启动.bat。',
            '然后用 scripts\status.ps1 检查服务状态。'
        ) 6
    }
}

Write-Note "等待后端健康检查：http://127.0.0.1:$BackendPort/api/v1/health（最多 120 秒）..."
if (-not (Wait-BackendHealth 120)) {
    Stop-WithError '服务已启动，但 120 秒内健康检查未返回 200。' @(
        '请查看新打开的启动窗口、logs\后端.log、logs\前端.log。',
        '代码已经切到 pre-p1；修复后可再次运行本脚本，或双击 启动.bat。'
    ) 6
}
Write-Ok "后端健康检查通过：http://127.0.0.1:$BackendPort/api/v1/health"

# ---------------- 8/8 结果 ----------------
Write-Step '[8/8] 回滚完成'

Write-Host ''
Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' 已回滚到 P1 前的版本' -ForegroundColor Cyan
Write-Host "  标签：$RollbackTag"
Write-Host "  提交：$tagShort"
Write-Host '  状态：detached HEAD（不在任何分支上）'
Write-Host '  服务：已停止旧进程并重新启动，健康检查通过'
Write-Host '  数据库：只做了更新前备份，未修改内容'
Write-Host ''
Write-Host ' 要回到最新版：双击根目录 更新到最新.bat' -ForegroundColor Yellow
Write-Host ' 它会自动切回 master、重新构建并重启服务。' -ForegroundColor Yellow
Write-Host '==========================================================' -ForegroundColor Cyan

Exit-AfterPause 0
