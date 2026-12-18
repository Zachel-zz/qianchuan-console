# 千川盯盘后台 · 本机一键更新到 master 并重启服务
# 用法：双击根目录 更新到最新.bat；也可在 PowerShell 中执行：
#   powershell -ExecutionPolicy Bypass -File scripts\update_local.ps1
#
# 做的事：
#   1) 以本脚本所在目录的上一级作为仓库根目录，校验它确实是 git 仓库；
#   2) 有未提交改动立即中止（不 stash、不 reset、不覆盖任何本地改动）；
#   3) 更新前调用 scripts\backup_db.ps1 在线备份数据库；备份失败立即中止，不 fetch/pull；
#   4) git fetch origin → 切到 master → git pull --ff-only origin master；
#   5) 前端存在 frontend\dist（8000 同源模式）时自动 npm run build；5173 开发模式只提示刷新；
#   6) 安全重启：计划任务 QianchuanOps-Web + 管理员 → scripts\restart-hidden.ps1；
#      没有计划任务时，仅在确认端口上的进程属于本项目后，结束旧进程并用 启动.bat 拉起。
#
#   git 解析：优先 PATH；找不到时回退 GitHub Desktop 自带 git 与常见安装目录，找到后全部用绝对路径调用。
#
# 边界：不修改数据库内容（备份只读源库）、不 force push、不切换或删除其它分支、不动 backend\data 下的运行时数据。
# 退出码：0 成功；1 环境/仓库校验失败；2 有未提交改动；3 git 操作失败；4 前端构建失败；5 重启失败；6 需手动重启；7 备份失败。

param(
    [string]$Branch = 'master',
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173,
    [string]$TaskName = 'QianchuanOps-Web',
    [switch]$NoPause
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

# 统一 UTF-8 输出，避免中文提示和中文文件名乱码
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
$env:GIT_PAGER = 'cat'
# 没有凭据时直接失败，不要卡在用户名/密码输入上
$env:GIT_TERMINAL_PROMPT = '0'

$scriptDir = $PSScriptRoot
if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $scriptDir

$script:PortQueryFailed = $false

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
    Write-Host ' 更新中止' -ForegroundColor Red
    Write-Host ''
    Write-Host " 原因：$Reason" -ForegroundColor Yellow
    foreach ($hint in $Hints) {
        if ($hint) { Write-Host " 处理：$hint" -ForegroundColor Gray }
    }
    Write-Host '==========================================================' -ForegroundColor Red
    Exit-AfterPause $Code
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

# 按 PATH → GitHub Desktop 自带 git（取版本最高目录）→ 常见安装目录的顺序解析，返回绝对路径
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
    } catch { return $false }
}

function Test-TaskExists {
    param([string]$Name)
    $schtasks = Get-Command schtasks -ErrorAction SilentlyContinue
    if (-not $schtasks) { return $false }
    $null = & $schtasks.Source /query /tn "$Name" 2>&1
    return ($LASTEXITCODE -eq 0)
}

function Get-CleanPath {
    param([string]$Path)
    try { $p = [IO.Path]::GetFullPath($Path) } catch { $p = $Path }
    return $p.TrimEnd('\', '/')
}

function Test-UnderRoot {
    param([string]$Path)
    if (-not $Path) { return $false }
    try { $full = [IO.Path]::GetFullPath($Path) } catch { return $false }
    return $full.StartsWith($root + [IO.Path]::DirectorySeparatorChar, [StringComparison]::OrdinalIgnoreCase)
}

# 返回监听指定端口的进程；无法查询时把 $script:PortQueryFailed 置为 true（宁可不操作，也不误杀）
function Get-PortListeners {
    param([int]$Port)
    $list = @()
    try {
        $connections = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)
    } catch {
        $script:PortQueryFailed = $true
        return @()
    }
    foreach ($conn in $connections) {
        $procId = [int]$conn.OwningProcess
        if ($procId -le 4) { continue }
        $name = ''
        $exe = ''
        $cmd = ''
        try {
            $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction Stop
            if ($proc) {
                $name = [string]$proc.Name
                $exe = [string]$proc.ExecutablePath
                $cmd = [string]$proc.CommandLine
            }
        } catch { }
        $owned = $false
        if ($name.ToLowerInvariant() -match '^(python|pythonw|node)\.exe$') {
            if ($exe -and (Test-UnderRoot $exe)) { $owned = $true }
            elseif ($cmd -and $cmd.IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0) { $owned = $true }
        }
        $list += [pscustomobject]@{
            Port      = $Port
            ProcessId = $procId
            Name      = $name
            Path      = $exe
            Owned     = $owned
        }
    }
    return $list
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

function Show-Summary {
    param(
        [string]$OldShort,
        [string]$NewHash,
        [int]$FileCount,
        [int]$CommitCount,
        [string]$ServiceText
    )
    $newShort = $NewHash
    if ($NewHash.Length -gt 12) { $newShort = $NewHash.Substring(0, 12) }
    Write-Host ''
    Write-Host '==========================================================' -ForegroundColor Cyan
    Write-Host ' 更新结果' -ForegroundColor Cyan
    Write-Host "  仓库目录：$root"
    Write-Host "  分支：$Branch"
    Write-Host "  提交：$newShort（更新前 $OldShort）"
    Write-Host "  提交数：$CommitCount 个；变更文件：$FileCount 个"
    Write-Host "  服务：$ServiceText"
    Write-Host '  数据库：未做任何修改'
    Write-Host '==========================================================' -ForegroundColor Cyan
}

# ---------------- 1/8 环境检查 ----------------
Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' 千川盯盘后台 · 一键更新到 master 最新' -ForegroundColor Cyan
Write-Host '==========================================================' -ForegroundColor Cyan
Write-Step '[1/8] 检查运行环境'

$script:GitExe = Resolve-GitExe
if (-not $script:GitExe) {
    Stop-WithError '本机没有找到可用的 git（PATH、GitHub Desktop 自带 git、常见安装目录都没有）。' @(
        '方案一：安装 Git for Windows（https://git-scm.com/download/win），安装时保留“Git from the command line...”选项，装好后重新双击 更新到最新.bat。',
        '方案二（不装命令行 Git）：打开 GitHub Desktop 并选中本仓库，点「Fetch origin」→「Pull origin」把代码更新到 master 最新；然后双击 启动.bat，或以管理员运行 scripts\restart-hidden.ps1 重启服务。',
        '如果 GitHub Desktop 刚安装或刚升级，请先启动它一次，等 app-* 目录和自带 git 落地后再试。'
    ) 1
}
$versionLines = @(& $script:GitExe --version 2>&1 | ForEach-Object { [string]$_ })
if ($LASTEXITCODE -ne 0) {
    Stop-WithError "找到的 git 无法执行 --version：$script:GitExe" @(
        '文件可能被杀毒软件隔离或权限不足。',
        '请安装 Git for Windows，或改用 GitHub Desktop 的「Fetch origin」→「Pull origin」更新代码。'
    ) 1
}
$gitVersion = ''
if ($versionLines.Count -gt 0) { $gitVersion = $versionLines[0].Trim() }
if (-not $gitVersion) { $gitVersion = '版本未知' }
Write-Ok "git：$script:GitExe（$gitVersion）"

# ---------------- 2/8 仓库校验 ----------------
Write-Step '[2/8] 校验仓库目录'

$topRes = Invoke-Git -Arguments @('rev-parse', '--show-toplevel')
if ($topRes.Code -ne 0) {
    $detail = ($topRes.Lines | Where-Object { $_ -and $_.Trim() } | Select-Object -First 1)
    Stop-WithError "当前目录不是 git 仓库：$root" @(
        '请确认 更新到最新.bat 放在 qianchuan-console 仓库根目录（和 启动.bat 同一层）。',
        "git 的提示：$detail"
    ) 1
}

$topPath = Get-CleanPath (($topRes.Lines | Where-Object { $_ -and $_.Trim() } | Select-Object -First 1))
$rootPath = Get-CleanPath $root
if ($topPath -ne $rootPath) {
    Stop-WithError '脚本所在目录与 git 仓库根目录不一致。' @(
        "脚本认为的仓库根目录：$rootPath",
        "git 实际返回的根目录：$topPath",
        '请把 更新到最新.bat 放回仓库根目录后再运行，避免更新到别的目录。'
    ) 1
}
Write-Ok "仓库根目录：$rootPath"

# ---------------- 3/8 未提交改动检查 ----------------
Write-Step '[3/8] 检查本地是否有未提交改动'

$statusRes = Invoke-Git -Arguments @('status', '--porcelain=v1')
if ($statusRes.Code -ne 0) {
    Stop-WithError '读取 git 状态失败。' @(
        '请关掉可能占用仓库的编辑器/同步工具后重试。',
        '如果提示 dubious ownership，请用仓库所有者账号运行，或联系运维处理。'
    ) 3
}
$dirty = @($statusRes.Lines | Where-Object { $_ -and $_.Trim() })
if ($dirty.Count -gt 0) {
    Write-Err "检测到 $($dirty.Count) 项未提交改动，不能直接更新。"
    foreach ($line in ($dirty | Select-Object -First 10)) { Write-Note $line }
    if ($dirty.Count -gt 10) { Write-Note "……其余 $($dirty.Count - 10) 项已省略" }
    Stop-WithError '本地有未提交的改动。' @(
        '本脚本不会 stash、reset 或覆盖任何改动，请先提交给开发/运维，或自行提交后再运行。',
        '如果这些改动只是临时文件，请先备份并移出仓库目录，再重新运行。'
    ) 2
}
Write-Ok '工作区干净，没有未提交改动'

# ---------------- 4/8 更新前备份数据库 ----------------
Write-Step '[4/8] 备份数据库（更新前）'

$dbPath = Join-Path $root 'backend\data\qianchuan_ops.db'
if (-not (Test-Path $dbPath)) {
    Write-Note "数据库文件不存在：$dbPath"
    Write-Note '视为新装环境，跳过备份，继续更新。'
} else {
    $backupScript = Join-Path $root 'scripts\backup_db.ps1'
    if (-not (Test-Path $backupScript)) {
        Stop-WithError "找不到备份脚本：$backupScript" @(
            '请确认 scripts 目录完整（可能被杀毒软件隔离），或联系运维。',
            '为避免没有备份就更新，本次没有执行 git fetch/pull。'
        ) 7
    }
    $backupHost = Resolve-PowerShellHost
    if (-not $backupHost) {
        Stop-WithError '找不到可用的 PowerShell，无法执行更新前备份。' @(
            '请从开始菜单重新打开 PowerShell 后再运行，或联系运维。',
            '为避免没有备份就更新，本次没有执行 git fetch/pull。'
        ) 7
    }
    $backupArgs = @('-NoProfile')
    if ($env:OS -eq 'Windows_NT') { $backupArgs += @('-ExecutionPolicy', 'Bypass') }
    $backupArgs += @('-File', $backupScript, '-NoPause')
    Write-Note '正在在线备份数据库（不需要停后端）...'
    $backupExit = 1
    try {
        & $backupHost @backupArgs
        $backupExit = $LASTEXITCODE
    } catch {
        Write-Warn "调用备份脚本失败：$($_.Exception.Message)"
    }
    if ($backupExit -ne 0) {
        Stop-WithError '更新前的数据库备份失败，已中止更新。' @(
            '尚未执行 git fetch/pull，本地代码保持原样。',
            '请检查磁盘空间和数据库文件权限，或先双击 备份数据库.bat 查看详细原因。',
            '修复后重新双击 更新到最新.bat。'
        ) 7
    }
    Write-Ok '更新前数据库备份完成'
}

# ---------------- 5/8 fetch + 切换 master + pull ----------------
Write-Step '[5/8] 拉取 origin 最新代码'

$curRes = Invoke-Git -Arguments @('rev-parse', '--abbrev-ref', 'HEAD')
$curBranch = ''
if ($curRes.Code -eq 0) { $curBranch = (($curRes.Lines | Select-Object -First 1) -as [string]).Trim() }
$branchSwitched = ($curBranch -and $curBranch -ne $Branch)
if ($branchSwitched) {
    Write-Note "当前分支：$curBranch，将切换到 $Branch（不会删除或修改 $curBranch）"
}

Write-Note "执行 git fetch origin ..."
$fetchRes = Invoke-Git -Arguments @('fetch', 'origin')
if ($fetchRes.Code -ne 0) {
    foreach ($line in $fetchRes.Lines) { if ($line.Trim()) { Write-Note $line } }
    Stop-WithError 'git fetch origin 失败（网络或 GitHub 凭据问题）。' @(
        '确认本机能上网，浏览器能打开 https://github.com。',
        '如果仓库需要登录，先用 GitHub Desktop 登录一次，或联系运维配置凭据。',
        '本地代码没有被修改，可修好网络后重新双击 更新到最新.bat。'
    ) 3
}
Write-Ok '已获取 origin 最新提交信息'

$localRef = Invoke-Git -Arguments @('show-ref', '--verify', '--quiet', "refs/heads/$Branch")
$checkoutRes = $null
if ($localRef.Code -ne 0) {
    $remoteRef = Invoke-Git -Arguments @('show-ref', '--verify', '--quiet', "refs/remotes/origin/$Branch")
    if ($remoteRef.Code -ne 0) {
        Stop-WithError "本地和 origin 都没有 $Branch 分支。" @(
            '请确认仓库地址正确，或联系运维检查默认分支是否已改名。',
            '本脚本不会自行创建其它分支，也不会 force push。'
        ) 3
    }
    Write-Note "本地没有 $Branch 分支，正在从 origin/$Branch 创建并跟踪..."
    $checkoutRes = Invoke-Git -Arguments @('checkout', '-b', $Branch, '--track', "origin/$Branch")
} else {
    Write-Note "切换到分支 $Branch ..."
    $checkoutRes = Invoke-Git -Arguments @('checkout', $Branch)
}
if ($checkoutRes.Code -ne 0) {
    foreach ($line in $checkoutRes.Lines) { if ($line.Trim()) { Write-Note $line } }
    Stop-WithError "切换到 $Branch 分支失败。" @(
        '如果提示文件冲突，请把提示内容发给开发/运维处理；本脚本不会强制覆盖。',
        '本地改动已在第 3 步检查过，理论上不会冲突，除非有其它程序正在占用仓库文件。'
    ) 3
}
Write-Ok "当前分支：$Branch"

$oldRes = Invoke-Git -Arguments @('rev-parse', 'HEAD')
$oldHash = ''
if ($oldRes.Code -eq 0) { $oldHash = (($oldRes.Lines | Select-Object -First 1) -as [string]).Trim() }
if (-not $oldHash) {
    Stop-WithError '读取当前提交 hash 失败。' @('请联系运维检查仓库是否损坏（git fsck）。') 3
}
$oldShort = $oldHash
if ($oldHash.Length -gt 7) { $oldShort = $oldHash.Substring(0, 7) }
Write-Note "更新前提交：$oldShort"

Write-Note "执行 git pull --ff-only origin $Branch ..."
$pullRes = Invoke-Git -Arguments @('pull', '--ff-only', 'origin', $Branch)
if ($pullRes.Code -ne 0) {
    foreach ($line in $pullRes.Lines) { if ($line.Trim()) { Write-Note $line } }
    Stop-WithError "git pull --ff-only 失败：本地 $Branch 与 origin/$Branch 无法快进合并。" @(
        '常见原因：本地 master 上有额外提交，或远端历史被改写。',
        '本脚本不会 force、不会 reset、不会覆盖；请联系开发/运维处理。',
        '本地代码保持原样，现有服务可以继续使用旧版本。'
    ) 3
}
foreach ($line in $pullRes.Lines) { if ($line.Trim()) { Write-Note $line } }

$newRes = Invoke-Git -Arguments @('rev-parse', 'HEAD')
$newHash = ''
if ($newRes.Code -eq 0) { $newHash = (($newRes.Lines | Select-Object -First 1) -as [string]).Trim() }
if (-not $newHash) {
    Stop-WithError '读取更新后的提交 hash 失败。' @('请联系运维检查仓库状态。') 3
}
$newShort = $newHash
if ($newHash.Length -gt 7) { $newShort = $newHash.Substring(0, 7) }

$fileList = @()
$commitCount = 0
if ($newHash -ne $oldHash) {
    $diffRes = Invoke-Git -Arguments @('diff', '--name-only', $oldHash, $newHash)
    if ($diffRes.Code -eq 0) {
        $fileList = @($diffRes.Lines | Where-Object { $_ -and $_.Trim() })
    }
    $countRes = Invoke-Git -Arguments @('rev-list', '--count', "$oldHash..$newHash")
    if ($countRes.Code -eq 0) {
        $countText = (($countRes.Lines | Select-Object -First 1) -as [string]).Trim()
        if ($countText -match '^\d+$') { $commitCount = [int]$countText }
    }
}

$changed = ($newHash -ne $oldHash) -or $branchSwitched
if ($newHash -ne $oldHash) {
    Write-Ok "已更新：$oldShort → $newShort，$commitCount 个提交，$($fileList.Count) 个文件"
    foreach ($file in $fileList) { Write-Note $file }
} elseif ($branchSwitched) {
    Write-Ok "已从分支 $curBranch 切换到 $Branch（$newShort）"
    Write-Note '分支切换会替换工作区文件，因此仍需要重启服务。'
} else {
    Write-Ok "已经是 $Branch 最新（$newShort），没有代码变化"
}

if (-not $changed) {
    Write-Step '[6/8] 前端构建'
    Write-Note '代码没有变化，跳过前端构建。'
    Write-Step '[7/8] 重启服务'
    Write-Note '代码没有变化，无需重启，现有服务继续运行。'
    Show-Summary -OldShort $oldShort -NewHash $newHash -FileCount 0 -CommitCount 0 -ServiceText '无需重启（代码无变化）'
    Exit-AfterPause 0
}

# 依赖变化提示（只提示，不自动安装，避免更新脚本长时间占用网络）
$frontendDepsChanged = @($fileList | Where-Object { $_ -match '^frontend/package(-lock)?\.json$' })
$backendDepsChanged = @($fileList | Where-Object { $_ -match '^backend/requirements(-dev)?\.txt$' })
if ($backendDepsChanged.Count -gt 0) {
    Write-Warn '后端依赖清单有变化，需要时请执行：'
    Write-Note 'backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt'
}
if ($frontendDepsChanged.Count -gt 0) {
    Write-Warn '前端依赖清单有变化，若构建失败请先在 frontend 目录执行 npm install。'
}

# ---------------- 6/8 前端构建 ----------------
Write-Step '[6/8] 前端构建'
$distDir = Join-Path $root 'frontend\dist'
$frontendDir = Join-Path $root 'frontend'

if (Test-Path $distDir) {
    Write-Note '检测到 frontend\dist：当前是 8000 同源托管模式，自动执行 npm run build（否则页面仍是旧版本）。'
    if (-not (Test-Path (Join-Path $frontendDir 'node_modules'))) {
        Stop-WithError '前端依赖目录 frontend\node_modules 不存在，无法构建。' @(
            '先双击 启动.bat 让脚本安装前端依赖，再重新运行 更新到最新.bat。',
            '本次没有重启服务，旧版本仍在正常提供服务。'
        ) 4
    }
    $npmCmd = Resolve-Npm
    if (-not $npmCmd) {
        Stop-WithError '没有找到 Node.js / npm，无法构建前端。' @(
            '安装 Node.js 18 LTS（https://nodejs.org）后重新运行。',
            '如果暂时不用 8000 同源模式，可改用 5173 开发模式（见 docs\局域网部署与运维.md）。'
        ) 4
    }
    Write-Note "使用 npm：$npmCmd"
    Write-Note '正在构建，通常 10-60 秒，请勿关闭窗口...'
    Push-Location $frontendDir
    try {
        & $npmCmd run build
    } finally {
        Pop-Location
    }
    if ($LASTEXITCODE -ne 0) {
        Stop-WithError "npm run build 失败（退出码 $LASTEXITCODE）。" @(
            '常见原因：依赖缺失或源码报错。可先在 frontend 目录执行 npm install 再试。',
            '本次没有重启服务，旧版本仍在正常提供服务；修好后重新双击 更新到最新.bat。'
        ) 4
    }
    Write-Ok '前端构建完成：frontend\dist 已是最新'
} else {
    Write-Note '未检测到 frontend\dist：当前是 5173 开发模式，无需构建。'
    Write-Note '前端源码已更新，浏览器刷新页面即可（Vite 会热更新）；若页面没变化，重启后刷新。'
}

# ---------------- 7/8 重启服务 ----------------
Write-Step '[7/8] 重启服务'

$isAdmin = Test-IsAdmin
$taskExists = Test-TaskExists $TaskName
$serviceText = ''
$exitCode = 0

if ($taskExists) {
    if ($isAdmin) {
        $restartScript = Join-Path $root 'scripts\restart-hidden.ps1'
        if (-not (Test-Path $restartScript)) {
            Stop-WithError "找不到重启脚本：$restartScript" @(
                '请确认 scripts 目录完整（可能被杀毒软件隔离），或联系运维。',
                '本次代码已更新，但服务仍在运行旧版本。'
            ) 5
        }
        Write-Note "检测到计划任务 $TaskName，当前是管理员，调用 restart-hidden.ps1 隐藏重启..."
        & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $restartScript
        if ($LASTEXITCODE -ne 0) {
            Stop-WithError 'restart-hidden.ps1 返回失败，服务可能没有完全恢复。' @(
                '打开 logs\后端.log、logs\前端.log、logs\守护.log 查看原因。',
                '也可以在任务计划程序里查看 QianchuanOps-Web 的上次运行结果。',
                '代码已经更新，修好后再运行一次 scripts\restart-hidden.ps1（管理员）即可。'
            ) 5
        }
        Write-Ok '服务已通过计划任务 QianchuanOps-Web 隐藏重启'
        $serviceText = '已重启（计划任务 QianchuanOps-Web）'
    } else {
        Write-Warn "检测到计划任务 $TaskName，但当前窗口不是管理员，无法调用 restart-hidden.ps1。"
        Write-Note '代码已更新，但服务仍在运行旧版本。请任选一种方式重启：'
        Write-Note '  1) 关闭本窗口，右键 更新到最新.bat →「以管理员身份运行」（会再检查一次，已是最新则很快结束）；'
        Write-Note '  2) 开始菜单搜索 PowerShell → 右键「以管理员身份运行」，执行：'
        Write-Note "     powershell -ExecutionPolicy Bypass -File `"$root\scripts\restart-hidden.ps1`""
        Write-Note '计划任务存在时，本脚本不会按端口结束进程：任务会把服务自动拉回，容易造成双开。'
        $serviceText = '未重启：需以管理员身份运行 restart-hidden.ps1'
        $exitCode = 6
    }
} else {
    Write-Note "没有检测到计划任务 $TaskName，按手动启动模式处理。"
    $hasNetTcp = $null -ne (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue)
    if (-not $hasNetTcp) {
        $script:PortQueryFailed = $true
    }
    $listeners = @()
    if (-not $script:PortQueryFailed) {
        foreach ($port in @($BackendPort, $FrontendPort)) {
            $listeners += @(Get-PortListeners $port)
        }
    }

    if ($script:PortQueryFailed) {
        Write-Warn '无法查询端口占用（Get-NetTCPConnection 不可用），不会自动结束任何进程。'
        Write-Note '请手动关闭现有后端/前端窗口，然后双击 启动.bat。'
        $serviceText = '未自动重启：请手动双击 启动.bat'
        $exitCode = 6
    } elseif ($listeners.Count -eq 0) {
        Write-Note "端口 $BackendPort / $FrontendPort 上没有运行中的进程。"
        Write-Note '请双击 启动.bat 启动服务。'
        $serviceText = '未启动：请双击 启动.bat'
        $exitCode = 6
    } else {
        $foreign = @($listeners | Where-Object { -not $_.Owned })
        if ($foreign.Count -gt 0) {
            Write-Warn '端口上有不属于本项目的进程，已停止自动操作（避免误杀）：'
            foreach ($item in $foreign) {
                Write-Note "端口 $($item.Port)：$($item.Name)（PID $($item.ProcessId)）"
            }
            Write-Note '请确认这些进程是什么，手动关闭后双击 启动.bat；不确定就联系运维。'
            $serviceText = '未自动重启：端口被其它进程占用'
            $exitCode = 6
        } else {
            $uniquePids = @($listeners | Select-Object -ExpandProperty ProcessId -Unique)
            Write-Note '检测到本项目的旧进程，准备结束：'
            foreach ($item in ($listeners | Sort-Object ProcessId -Unique)) {
                Write-Note "端口 $($item.Port)：$($item.Name)（PID $($item.ProcessId)）"
            }
            $stopFailed = $false
            foreach ($procId in $uniquePids) {
                try {
                    Stop-Process -Id $procId -Force -ErrorAction Stop
                    Write-Ok "已结束进程 PID $procId"
                } catch {
                    $stopFailed = $true
                    Write-Warn "结束进程 PID $procId 失败：$($_.Exception.Message)"
                }
            }
            if ($stopFailed) {
                Stop-WithError '结束旧进程失败，未启动新服务（避免端口冲突）。' @(
                    '可能权限不足或进程刚被其它程序接管。',
                    '请手动关闭后端/前端窗口后双击 启动.bat；或联系运维。'
                ) 5
            }
            Start-Sleep -Seconds 2
            if (-not (Start-Launcher)) {
                Stop-WithError '旧进程已结束，但拉起 启动.bat 失败。' @(
                    '请手动双击仓库根目录的 启动.bat。',
                    '然后用 scripts\status.ps1 检查服务状态。'
                ) 5
            }
            Write-Note '已打开 启动.bat，等待后端健康检查（最多 120 秒）...'
            if (Wait-BackendHealth 120) {
                Write-Ok "后端已恢复：http://127.0.0.1:$BackendPort/api/v1/health"
                $serviceText = '已重启（结束旧进程后由 启动.bat 拉起）'
            } else {
                Write-Warn '120 秒内后端健康检查未通过，请查看新打开的启动窗口和 logs\后端.log。'
                $serviceText = '重启中：后端健康检查未通过'
                $exitCode = 5
            }
        }
    }
}

# ---------------- 8/8 结果汇总 ----------------
Write-Step '[8/8] 结果汇总'
Show-Summary -OldShort $oldShort -NewHash $newHash -FileCount $fileList.Count -CommitCount $commitCount -ServiceText $serviceText
Exit-AfterPause $exitCode
