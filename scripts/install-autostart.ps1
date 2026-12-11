# 千川盯盘后台 · 开机自启 + 每日备份（Windows 任务计划程序）
#
# 安装（推荐以管理员身份运行，才能自动放行防火墙并创建「开机启动」任务）：
#   powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1 -AtStartup     # 开机即启动，无需登录
#   powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1 -BackupTime 03:30 -Keep 14 -BackupDir D:\backup\qianchuan
#
# 卸载：
#   powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1 -Remove

param(
    [switch]$Remove,
    [switch]$AtStartup,
    [switch]$SkipFirewall,
    [switch]$SkipBackup,
    [switch]$StartNow,
    [int]$FrontendPort = 5173,
    [int]$BackendPort = 8000,
    [string]$BackupTime = '02:00',
    [int]$Keep = 30,
    [string]$BackupDir
)

$ErrorActionPreference = 'Continue'

$scriptDir = $PSScriptRoot
$root = Split-Path -Parent $scriptDir
$startScript = Join-Path $root 'start.ps1'
$backupScript = Join-Path $scriptDir 'backup-db.ps1'
$firewallScript = Join-Path $scriptDir 'ensure-firewall.ps1'
$deployDir = Join-Path $root 'deploy'
$configPath = Join-Path $deployDir 'autostart.json'
$webTask = 'QianchuanOps-Web'
$backupTask = 'QianchuanOps-Backup'
$keepAliveTask = 'QianchuanOps-KeepAlive'
$keepAliveScript = Join-Path $scriptDir 'keep-alive.ps1'
$userName = "$env:USERDOMAIN\$env:USERNAME"
$powerShellExe = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

function Write-Ok([string]$t) { Write-Host "  [OK] $t" -ForegroundColor Green }
function Write-Warn([string]$t) { Write-Host "  [!] $t" -ForegroundColor Yellow }
function Write-Err([string]$t) { Write-Host "  [X] $t" -ForegroundColor Red }
function Write-Note([string]$t) { Write-Host "  $t" -ForegroundColor DarkGray }

function Test-IsAdmin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        $p = New-Object Security.Principal.WindowsPrincipal($id)
        return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}

function Test-TaskExists([string]$Name) {
    $null = schtasks /query /tn "$Name" 2>&1
    return ($LASTEXITCODE -eq 0)
}

Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' 千川盯盘后台 · 开机自启 / 每日备份 安装程序' -ForegroundColor Cyan
Write-Host '==========================================================' -ForegroundColor Cyan

$isAdmin = Test-IsAdmin
if ($isAdmin) { Write-Note '当前以管理员身份运行' } else { Write-Note '当前不是管理员：防火墙规则和「开机启动」任务会受限，脚本会给出提示' }

# ---------------- 卸载 ----------------
if ($Remove) {
    foreach ($name in @($webTask, $backupTask, $keepAliveTask)) {
        if (Test-TaskExists $name) {
            try {
                if (Get-Command Stop-ScheduledTask -ErrorAction SilentlyContinue) {
                    Stop-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue
                }
            } catch { }
            try {
                Unregister-ScheduledTask -TaskName $name -Confirm:$false -ErrorAction Stop
                Write-Ok "已删除任务：$name"
            } catch {
                $null = schtasks /delete /tn "$name" /f 2>&1
                if (Test-TaskExists $name) {
                    Write-Err "删除任务失败：$name（需要管理员权限）"
                } else {
                    Write-Ok "已删除任务：$name"
                }
            }
        } else {
            Write-Note "任务不存在，跳过：$name"
        }
    }
    if (Test-Path $configPath) { Remove-Item $configPath -Force -ErrorAction SilentlyContinue }
    Write-Note '开机自启已卸载；正在运行的服务不会自动停止，需要停止请运行 scripts\stop-service.ps1'
    Write-Note '防火墙规则未删除，如需删除：scripts\ensure-firewall.ps1 -Remove -Elevate'
    exit 0
}

if (-not (Test-Path $startScript)) {
    Write-Err "找不到启动脚本：$startScript"
    exit 1
}

# ---------------- 1/4 防火墙 ----------------
Write-Host ''
Write-Host ' [1/4] 防火墙放行' -ForegroundColor Cyan
if ($SkipFirewall) {
    Write-Note '已跳过（-SkipFirewall）'
} elseif (-not (Test-Path $firewallScript)) {
    Write-Warn "找不到防火墙脚本：$firewallScript"
} else {
    # -File 传参时，数组要写成 "5173,8000" 这样的单个参数，否则会被拆成多个参数
    $portArg = '{0},{1}' -f $FrontendPort, $BackendPort
    & $powerShellExe -NoProfile -ExecutionPolicy Bypass -File $firewallScript -Ports $portArg -Add
    if ($LASTEXITCODE -ne 0 -and -not $isAdmin) {
        Write-Warn '防火墙未配置完成：请按上面的命令以管理员身份执行一次'
    }
}

# ---------------- 2/4 开机自启任务 ----------------
Write-Host ''
Write-Host ' [2/4] 注册开机自启任务' -ForegroundColor Cyan

$arguments = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Background -NoBrowser -NoWait -FrontendPort {1} -BackendPort {2}' -f $startScript, $FrontendPort, $BackendPort
$action = New-ScheduledTaskAction -Execute $powerShellExe -Argument $arguments -WorkingDirectory $root

$triggerMode = 'logon'
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
if ($AtStartup) {
    if (-not $isAdmin) {
        Write-Err '「开机即启动」需要管理员权限（要注册为 S4U 任务）。请用管理员 PowerShell 重新执行，或去掉 -AtStartup 改用登录后自启。'
        exit 2
    }
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $triggerMode = 'startup'
}
try {
    # 等 30 秒再拉服务，避开开机 / 登录瞬间的网络与磁盘繁忙
    $trigger.Delay = 'PT30S'
} catch { }

$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 5) -MultipleInstances IgnoreNew

$runLevel = 'Limited'
if ($isAdmin) { $runLevel = 'Highest' }
if ($triggerMode -eq 'startup') {
    # S4U：无需登录、无需保存密码，适合服务器常驻
    $principal = New-ScheduledTaskPrincipal -UserId $userName -LogonType S4U -RunLevel $runLevel
} else {
    $principal = New-ScheduledTaskPrincipal -UserId $userName -LogonType Interactive -RunLevel $runLevel
}

try {
    Register-ScheduledTask -TaskName $webTask -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description '千川多账户盯盘后台：开机/登录后自动后台运行前端与后端（局域网可访问）' -Force -ErrorAction Stop | Out-Null
} catch {
    Write-Err "注册任务失败：$($_.Exception.Message)"
    Write-Note '可改用管理员 PowerShell 执行本脚本，或手动导入任务计划程序'
    exit 1
}

if (Test-TaskExists $webTask) {
    if ($triggerMode -eq 'startup') {
        Write-Ok "已注册：$webTask（开机启动，无需登录；延迟 30 秒）"
    } else {
        Write-Ok "已注册：$webTask（登录 $env:USERNAME 后自动启动；延迟 30 秒）"
    }
    if (-not $isAdmin) {
        Write-Note '提示：当前为非管理员，任务以普通权限运行；如需启动时自动补防火墙规则，请用管理员重新安装一次'
    }
} else {
    Write-Err "任务未创建成功：$webTask"
    exit 1
}

# ---------------- 3/4 每日备份任务 ----------------
Write-Host ''
Write-Host ' [3/4] 注册每日备份任务' -ForegroundColor Cyan
if ($SkipBackup) {
    Write-Note '已跳过（-SkipBackup）'
} else {
    $backupDirFull = $BackupDir
    if (-not $backupDirFull) { $backupDirFull = Join-Path $root 'backups' }
    $backupDirFull = [System.IO.Path]::GetFullPath($backupDirFull)
    if (-not (Test-Path $backupDirFull)) {
        try { New-Item -ItemType Directory -Path $backupDirFull -Force | Out-Null } catch { }
    }

    $timeValue = $null
    try { $timeValue = [datetime]::ParseExact($BackupTime, 'HH:mm', $null) } catch { $timeValue = $null }
    if (-not $timeValue) {
        Write-Warn "备份时间格式不对：$BackupTime，改用 02:00"
        $timeValue = [datetime]::ParseExact('02:00', 'HH:mm', $null)
        $BackupTime = '02:00'
    }

    $backupArgs = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -Quiet -Keep {1} -BackupDir "{2}"' -f $backupScript, $Keep, $backupDirFull
    $backupAction = New-ScheduledTaskAction -Execute $powerShellExe -Argument $backupArgs -WorkingDirectory $root
    $backupTrigger = New-ScheduledTaskTrigger -Daily -At $timeValue
    $backupSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 1) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew
    $backupPrincipal = New-ScheduledTaskPrincipal -UserId $userName -LogonType Interactive -RunLevel $runLevel

    try {
        Register-ScheduledTask -TaskName $backupTask -Action $backupAction -Trigger $backupTrigger -Settings $backupSettings -Principal $backupPrincipal -Description '千川多账户盯盘后台：每天定时备份 SQLite 数据库（自动清理旧备份）' -Force -ErrorAction Stop | Out-Null
    } catch {
        Write-Err "注册备份任务失败：$($_.Exception.Message)"
        exit 1
    }

    if (Test-TaskExists $backupTask) {
        Write-Ok "已注册：$backupTask（每天 $BackupTime，保留最近 $Keep 份）"
        Write-Note "备份目录：$backupDirFull"
        Write-Note "备份日志：$(Join-Path $root 'logs\备份.log')"
    } else {
        Write-Err "任务未创建成功：$backupTask"
        exit 1
    }
}

# ---------------- 3.5/4 守护任务（每分钟保活） ----------------
# 计划任务的动作跑完就退出，进程中途崩溃/被误关时没人拉起；由这个任务每分钟兜底。
Write-Host ''
Write-Host ' [3.5/4] 注册守护任务（每分钟检查端口，异常自动拉起）' -ForegroundColor Cyan
if (-not (Test-Path $keepAliveScript)) {
    Write-Warn "找不到守护脚本：$keepAliveScript"
} else {
    $kaArgs = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "{0}" -BackendPort {1} -FrontendPort {2}' -f $keepAliveScript, $BackendPort, $FrontendPort
    $kaAction = New-ScheduledTaskAction -Execute $powerShellExe -Argument $kaArgs -WorkingDirectory $root
    $kaOnce = New-ScheduledTaskTrigger -Once -At ((Get-Date).AddMinutes(1)) -RepetitionInterval (New-TimeSpan -Minutes 1) -RepetitionDuration (New-TimeSpan -Days 3650)
    $kaLogon = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $kaSettings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 5)
    $kaPrincipal = New-ScheduledTaskPrincipal -UserId $userName -LogonType Interactive -RunLevel $runLevel
    try {
        Register-ScheduledTask -TaskName $keepAliveTask -Action $kaAction -Trigger @($kaOnce, $kaLogon) -Settings $kaSettings -Principal $kaPrincipal -Description '千川盯盘后台守护：每分钟检查 8000/5173，异常自动拉起' -Force -ErrorAction Stop | Out-Null
        Write-Ok ("已注册：{0}（每分钟；日志：{1}）" -f $keepAliveTask, (Join-Path $root 'logs\守护.log'))
    } catch {
        Write-Err "注册守护任务失败：$($_.Exception.Message)"
    }
}

# ---------------- 4/4 保存配置 ----------------
Write-Host ''
Write-Host ' [4/4] 保存部署配置' -ForegroundColor Cyan
if (-not (Test-Path $deployDir)) { New-Item -ItemType Directory -Path $deployDir -Force | Out-Null }
$configBackupDir = Join-Path $root 'backups'
if ($BackupDir) { $configBackupDir = [System.IO.Path]::GetFullPath($BackupDir) }
$config = [pscustomobject]@{
    installedAt  = (Get-Date -Format 'yyyy-MM-dd HH:mm:ss')
    mode         = $triggerMode
    webTask      = $webTask
    backupTask   = $backupTask
    frontendPort = $FrontendPort
    backendPort  = $BackendPort
    backupTime   = $BackupTime
    backupKeep   = $Keep
    backupDir    = $configBackupDir
}
try {
    $config | ConvertTo-Json -Depth 4 | Set-Content -Path $configPath -Encoding UTF8
    Write-Ok "配置已保存：$configPath"
} catch {
    Write-Warn "配置保存失败：$($_.Exception.Message)"
}

if ($StartNow) {
    Write-Host ''
    Write-Note '正在立即启动一次服务任务...'
    try {
        Start-ScheduledTask -TaskName $webTask -ErrorAction Stop
        Write-Ok '已触发启动，约 30-90 秒后可用；用 scripts\status.ps1 查看'
    } catch {
        Write-Warn "触发失败：$($_.Exception.Message)"
    }
}

Write-Host ''
Write-Host '==========================================================' -ForegroundColor Green
Write-Host ' 安装完成' -ForegroundColor Green
Write-Host ' 查看任务：schtasks /query /tn QianchuanOps-Web /v /fo LIST' -ForegroundColor DarkGray
Write-Host ' 查看状态：powershell -ExecutionPolicy Bypass -File scripts\status.ps1' -ForegroundColor DarkGray
Write-Host ' 停止服务：powershell -ExecutionPolicy Bypass -File scripts\stop-service.ps1 -StopTasks' -ForegroundColor DarkGray
Write-Host '==========================================================' -ForegroundColor Green
