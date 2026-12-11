# 千川盯盘后台 · 运行状态自检
# 用法：powershell -ExecutionPolicy Bypass -File scripts\status.ps1
# 退出码：0 前后端都正常；1 有服务未运行

param(
    [int]$FrontendPort = 0,
    [int]$BackendPort = 0
)

$ErrorActionPreference = 'Continue'

$scriptDir = $PSScriptRoot
$root = Split-Path -Parent $scriptDir
$configPath = Join-Path $root 'deploy\autostart.json'

$config = $null
if (Test-Path $configPath) {
    try { $config = Get-Content $configPath -Raw -Encoding UTF8 | ConvertFrom-Json } catch { $config = $null }
}

if ($FrontendPort -le 0) {
    if ($config -and $config.frontendPort) { $FrontendPort = [int]$config.frontendPort } else { $FrontendPort = 5173 }
}
if ($BackendPort -le 0) {
    if ($config -and $config.backendPort) { $BackendPort = [int]$config.backendPort } else { $BackendPort = 8000 }
}
$backupDir = Join-Path $root 'backups'
$backupKeep = 30
if ($config) {
    if ($config.backupDir) { $backupDir = [string]$config.backupDir }
    if ($config.backupKeep) { $backupKeep = [int]$config.backupKeep }
}

function Write-Ok([string]$t) { Write-Host "  [OK] $t" -ForegroundColor Green }
function Write-Warn([string]$t) { Write-Host "  [!] $t" -ForegroundColor Yellow }
function Write-Err([string]$t) { Write-Host "  [X] $t" -ForegroundColor Red }
function Write-Note([string]$t) { Write-Host "    $t" -ForegroundColor DarkGray }
function Write-Title([string]$t) { Write-Host ''; Write-Host " $t" -ForegroundColor Cyan }

function Test-Http([string]$Url) {
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500)
    } catch { return $false }
}

function Get-Listener([int]$Port) {
    try {
        $conns = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop)
        if ($conns.Count -eq 0) { return $null }
        # 优先取 0.0.0.0 的监听（同事要用它访问）；同端口有多个进程时也带出来
        $conn = $conns | Where-Object { $_.LocalAddress -eq '0.0.0.0' -or $_.LocalAddress -eq '::' } | Select-Object -First 1
        if (-not $conn) { $conn = $conns | Select-Object -First 1 }
        $procName = ''
        try { $procName = (Get-Process -Id $conn.OwningProcess -ErrorAction Stop).ProcessName } catch { }
        return [pscustomobject]@{ Address = [string]$conn.LocalAddress; Process = $procName; Pid = $conn.OwningProcess; Count = $conns.Count }
    } catch { return $null }
}

function Test-FirewallRule([int]$Port) {
    $null = netsh advfirewall firewall show rule name="QianchuanOps-$Port" 2>&1
    return ($LASTEXITCODE -eq 0)
}

function Get-LanIp {
    try {
        $defaultAlias = ''
        try {
            $route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction Stop | Sort-Object RouteMetric | Select-Object -First 1
            if ($route) { $defaultAlias = [string]$route.InterfaceAlias }
        } catch { }
        $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop | Where-Object { $_.IPAddress -notmatch '^(127\.|169\.254\.)' }
        if ($defaultAlias) {
            $hit = $ips | Where-Object { $_.InterfaceAlias -eq $defaultAlias } | Select-Object -First 1
            if ($hit) { return $hit }
        }
        $hit = $ips | Where-Object { $_.InterfaceAlias -notmatch '(?i)(vEthernet|VMware|VirtualBox|Hyper-V|Loopback|Teredo|Tailscale|ZeroTier|Docker|WSL)' } | Select-Object -First 1
        if ($hit) { return $hit }
        return ($ips | Select-Object -First 1)
    } catch { return $null }
}

function Get-TaskInfo([string]$Name) {
    try {
        $task = Get-ScheduledTask -TaskName $Name -ErrorAction Stop
        $info = Get-ScheduledTaskInfo -TaskName $Name -ErrorAction Stop
        return [pscustomobject]@{
            Exists   = $true
            State    = [string]$task.State
            LastRun  = $info.LastRunTime
            LastCode = $info.LastTaskResult
            NextRun  = $info.NextRunTime
        }
    } catch {
        # 非管理员时 Get-ScheduledTask 可能被拒绝，退回 schtasks 只判断是否存在
        $null = schtasks /query /tn "$Name" 2>&1
        if ($LASTEXITCODE -eq 0) {
            return [pscustomobject]@{ Exists = $true; State = '未知（需要管理员才能看详情）'; LastRun = $null; LastCode = $null; NextRun = $null }
        }
        return [pscustomobject]@{ Exists = $false }
    }
}

$hasError = $false

Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' 千川盯盘后台 · 状态自检' -ForegroundColor Cyan
Write-Host '==========================================================' -ForegroundColor Cyan

# ---------------- 访问地址 ----------------
Write-Title '访问地址'
$lan = Get-LanIp
if ($lan) {
    Write-Ok ("局域网 IP：{0}（{1}）" -f $lan.IPAddress, $lan.InterfaceAlias)
    Write-Note ("同事访问：http://{0}:{1}" -f $lan.IPAddress, $FrontendPort)
    Write-Note ("接口文档：http://{0}:{1}/docs" -f $lan.IPAddress, $BackendPort)
} else {
    Write-Warn '未探测到局域网 IPv4 地址（检查网线 / Wi-Fi）'
    $hasError = $true
}
Write-Note ("本机访问：http://127.0.0.1:{0}" -f $FrontendPort)

# ---------------- 监听端口 ----------------
Write-Title '监听端口'
foreach ($item in @(
        @{ Name = '后端'; Port = $BackendPort },
        @{ Name = '前端'; Port = $FrontendPort })) {
    $listener = Get-Listener $item.Port
    if ($listener) {
        if ($listener.Address -eq '0.0.0.0' -or $listener.Address -eq '::') {
            Write-Ok ("{0} 端口 {1} 正在监听（{2}，PID {3}）" -f $item.Name, $item.Port, $listener.Process, $listener.Pid)
            if ($listener.Count -gt 1) {
                Write-Warn ("端口 {1} 有 {0} 个进程同时监听，可能重复启动了服务，建议 scripts\stop-service.ps1 -StopTasks 后重新启动" -f $listener.Count, $item.Port)
            }
        } else {
            Write-Warn ("{0} 端口 {1} 只监听 {2}，同事访问不到（应监听 0.0.0.0）" -f $item.Name, $item.Port, $listener.Address)
            $hasError = $true
        }
    } else {
        Write-Err ("{0} 端口 {1} 没有进程监听——服务没在运行" -f $item.Name, $item.Port)
        $hasError = $true
    }
}

# ---------------- HTTP 可用性 ----------------
Write-Title 'HTTP 检查'
if (Test-Http ("http://127.0.0.1:{0}/api/v1/health" -f $BackendPort)) {
    Write-Ok '后端健康检查通过 /api/v1/health'
} else {
    Write-Err '后端健康检查失败（服务刚启动时可稍等 30 秒再试）'
    $hasError = $true
}
if (Test-Http ("http://127.0.0.1:{0}/" -f $FrontendPort)) {
    Write-Ok '前端页面可以打开'
} else {
    Write-Err '前端页面打不开'
    $hasError = $true
}
if (Test-Http ("http://127.0.0.1:{0}/api/v1/health" -f $FrontendPort)) {
    Write-Ok '前端 → 后端代理正常（/api 转发可用）'
} else {
    Write-Warn '前端代理 /api 转发失败：检查 vite.config.js 的 BACKEND_ORIGIN 或后端是否在运行'
}
if ($lan) {
    if (Test-Http ("http://{0}:{1}/" -f $lan.IPAddress, $FrontendPort)) {
        Write-Ok ("局域网地址可访问：http://{0}:{1}" -f $lan.IPAddress, $FrontendPort)
    } else {
        Write-Warn '用局域网 IP 访问本机失败：多为防火墙未放行或网络类型是「公用网络」'
    }
}

# ---------------- 防火墙 / 网络类型 ----------------
Write-Title '防火墙与网络'
foreach ($p in @($FrontendPort, $BackendPort)) {
    if (Test-FirewallRule $p) {
        Write-Ok "端口 $p 已放行（QianchuanOps-$p）"
    } else {
        Write-Warn "端口 $p 未放行：scripts\ensure-firewall.ps1 -Add -Elevate"
    }
}
try {
    $profiles = @(Get-NetConnectionProfile -ErrorAction Stop)
    foreach ($p in $profiles) {
        $label = [string]$p.NetworkCategory
        if ($label -eq 'Public') {
            Write-Warn ("网络「{0}」是公用网络，会拦截同事访问；改成专用网络：Set-NetConnectionProfile -InterfaceAlias '{0}' -NetworkCategory Private" -f $p.InterfaceAlias)
        } else {
            Write-Ok ("网络「{0}」类型：{1}" -f $p.Name, $label)
        }
    }
} catch { }

# ---------------- 电源 / 休眠 ----------------
Write-Title '电源（休眠会导致同事访问中断）'
function Get-PowerAcValue([string]$Sub, [string]$Setting) {
    try {
        $out = (powercfg /query SCHEME_CURRENT $Sub $Setting 2>&1 | Out-String)
        $m = [regex]::Match($out, '(?i)(AC Power Setting Index|当前交流电源设置索引)[^\r\n]*?(0x[0-9a-fA-F]+)')
        if ($m.Success) { return [Convert]::ToInt32($m.Groups[2].Value, 16) }
    } catch { }
    return -1
}
$standby = Get-PowerAcValue 'SUB_SLEEP' 'STANDBYIDLE'
$hibernate = Get-PowerAcValue 'SUB_SLEEP' 'HIBERNATEIDLE'
if ($standby -gt 0 -or $hibernate -gt 0) {
    if ($standby -gt 0) { Write-Warn ("插电空闲 {0} 分钟后睡眠" -f [int]($standby / 60)) }
    if ($hibernate -gt 0) { Write-Warn ("插电空闲 {0} 分钟后休眠" -f [int]($hibernate / 60)) }
    Write-Note '关闭：powercfg /change standby-timeout-ac 0 ; powercfg /change hibernate-timeout-ac 0（需管理员）'
} elseif ($standby -eq 0 -and $hibernate -eq 0) {
    Write-Ok '插电时不会自动睡眠/休眠'
} else {
    Write-Note '未能读取电源方案，请到「电源和睡眠」里确认'
}

# ---------------- 开机自启 ----------------
Write-Title '开机自启（任务计划程序）'
$webTask = 'QianchuanOps-Web'
$backupTask = 'QianchuanOps-Backup'
if ($config -and $config.webTask) { $webTask = [string]$config.webTask }
if ($config -and $config.backupTask) { $backupTask = [string]$config.backupTask }

$webInfo = Get-TaskInfo $webTask
if ($webInfo.Exists) {
    $modeText = '登录后启动'
    if ($config -and $config.mode -eq 'startup') { $modeText = '开机即启动' }
    Write-Ok ("{0} 已注册（{1}，状态：{2}）" -f $webTask, $modeText, $webInfo.State)
    if ($webInfo.LastRun -and $webInfo.LastRun.Year -gt 2000) {
        Write-Note ("上次运行：{0}，结果码：{1}" -f $webInfo.LastRun, $webInfo.LastCode)
    }
    if ($webInfo.NextRun -and $webInfo.NextRun.Year -gt 2000) {
        Write-Note ("下次运行：{0}" -f $webInfo.NextRun)
    }
} else {
    Write-Warn "未安装开机自启（运行 scripts\install-autostart.ps1 安装）"
}

# ---------------- 备份 ----------------
Write-Title '数据库备份'
$latestJson = Join-Path $backupDir '_最新备份.json'
$failMarker = Join-Path $backupDir '备份失败.txt'
if (Test-Path $failMarker) {
    Write-Err "最近一次备份失败，详见：$failMarker"
    try { Get-Content $failMarker -Encoding UTF8 | ForEach-Object { Write-Note $_ } } catch { }
}
if (Test-Path $latestJson) {
    try {
        $last = Get-Content $latestJson -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($last.status -eq 'ok') {
            $when = [datetime]::Parse([string]$last.time)
            $hours = [math]::Round(((Get-Date) - $when).TotalHours, 1)
            if ($hours -gt 48) {
                Write-Warn ("最近一次成功备份在 {0}（{1} 小时前），超过 48 小时请检查备份任务" -f $last.time, $hours)
            } else {
                Write-Ok ("最近一次备份：{0}（{1} MB）" -f $last.time, $last.size_mb)
            }
        } else {
            Write-Err ("最近一次备份失败：{0} {1}" -f $last.time, $last.reason)
        }
    } catch { Write-Warn "备份状态文件无法解析：$latestJson" }
} else {
    Write-Warn "还没有备份记录（目录：$backupDir）"
}
$files = @()
if (Test-Path $backupDir) {
    $files = @(Get-ChildItem $backupDir -Filter 'qianchuan_ops_*.db' -File -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending)
}
if ($files.Count -gt 0) {
    $totalMb = [math]::Round((($files | Measure-Object Length -Sum).Sum / 1MB), 1)
    Write-Ok ("备份文件 {0} 份，共 {1} MB（保留上限 {2} 份）" -f $files.Count, $totalMb, $backupKeep)
    Write-Note ("最新：{0}" -f $files[0].FullName)
} else {
    Write-Warn "备份目录里没有备份文件：$backupDir"
}
$backupInfo = Get-TaskInfo $backupTask
if ($backupInfo.Exists) {
    Write-Ok ("{0} 已注册（每天 {1}）" -f $backupTask, $(if ($config) { $config.backupTime } else { '02:00' }))
} else {
    Write-Warn "未安装每日备份任务（运行 scripts\install-autostart.ps1）"
}

Write-Host ''
Write-Host '==========================================================' -ForegroundColor Cyan
if ($hasError) {
    Write-Host ' 结论：有服务未正常运行，按上面的红色提示处理' -ForegroundColor Red
} else {
    Write-Host ' 结论：前后端都在运行，同事可以正常访问' -ForegroundColor Green
}
Write-Host '==========================================================' -ForegroundColor Cyan
if ($hasError) { exit 1 }
exit 0
