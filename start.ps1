# 千川多账户盯盘后台 · 一键启动（局域网版）
# 双击 启动.bat 即可；也可在 PowerShell 中执行 .\start.ps1
# 数据库：本地 SQLite 文件（backend\data\qianchuan_ops.db），不需要安装 PostgreSQL / MySQL。
# 局域网：前后端都监听 0.0.0.0，启动后会打印同事可直接打开的地址。
# 全过程写入项目根目录的 启动日志.txt，出问题把这个文件发回来即可。
#
# 参数说明：
#   -Background   后台无窗口运行（任务计划程序开机自启用这个）
#   -NoBrowser    不自动打开浏览器
#   -NoWait       结束时不等待按键
#   -BackendPort / -FrontendPort  自定义端口（默认 8000 / 5173）

param(
    [switch]$NoWait,
    [switch]$NoBrowser,
    [switch]$Background,
    [int]$BackendPort = 8000,
    [int]$FrontendPort = 5173
)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

$root = $PSScriptRoot
if (-not $root) { $root = Split-Path -Parent $MyInvocation.MyCommand.Path }
$backendDir = Join-Path $root 'backend'
$frontendDir = Join-Path $root 'frontend'
$pythonExe = Join-Path $backendDir '.venv\Scripts\python.exe'
$logsDir = Join-Path $root 'logs'
$logPath = Join-Path $root '启动日志.txt'
$backendLog = Join-Path $logsDir '后端.log'
$frontendLog = Join-Path $logsDir '前端.log'
$bindHost = '0.0.0.0'
$backendUrl = "http://127.0.0.1:$BackendPort"
$frontendLocalUrl = "http://127.0.0.1:$FrontendPort"

if (-not (Test-Path $logsDir)) { New-Item -ItemType Directory -Path $logsDir | Out-Null }
if (-not $Background) { foreach ($f in @($backendLog, $frontendLog)) { if (Test-Path $f) { Remove-Item $f -Force -ErrorAction SilentlyContinue } } }

$script:logWriter = New-Object System.IO.StreamWriter($logPath, $false, (New-Object System.Text.UTF8Encoding $true))
$script:logWriter.AutoFlush = $true

function Write-Log([string]$text, [string]$color = 'Gray') {
    $line = '[{0}] {1}' -f (Get-Date -Format 'HH:mm:ss'), $text
    if (-not $Background) { Write-Host $line -ForegroundColor $color }
    $script:logWriter.WriteLine($line)
}

function Write-Step([string]$text) { Write-Log '' ; Write-Log $text 'Cyan' }
function Write-Ok([string]$text) { Write-Log "  [OK] $text" 'Green' }
function Write-Note([string]$text) { Write-Log "  $text" 'DarkGray' }
function Write-Warn([string]$text) { Write-Log "  [!] $text" 'Yellow' }
function Write-Err([string]$text) { Write-Log "  [X] $text" 'Red' }

function Wait-Key([string]$text) {
    if ($NoWait -or $Background) { return }
    Read-Host $text
}

function Close-Log {
    if ($script:logWriter) { try { $script:logWriter.Flush(); $script:logWriter.Close() } catch { } }
}

function Stop-WithMessage([string]$text) {
    Write-Log ''
    Write-Log '==========================================================' 'Red'
    Write-Log ' 启动失败，请按下面的提示做一件事：' 'Red'
    Write-Log ''
    Write-Log " $text" 'Yellow'
    Write-Log '==========================================================' 'Red'
    Write-Log ''
    Write-Log " 完整日志已保存到：$logPath" 'DarkGray'
    Write-Log ' 如果看不懂，把 启动日志.txt 发给技术同学即可。' 'DarkGray'
    Close-Log
    Wait-Key '按回车键关闭本窗口'
    exit 1
}

# 端口/HTTP 探测：同时兼容 IPv4 与 IPv6
function Test-Port([int]$Port) {
    foreach ($addr in @('127.0.0.1', '::1')) {
        try {
            $client = New-Object Net.Sockets.TcpClient
            $iar = $client.BeginConnect($addr, $Port, $null, $null)
            if ($iar.AsyncWaitHandle.WaitOne(300)) {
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
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
        return ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500)
    } catch { return $false }
}

# 端口上已有的监听地址：用于判断旧方式启动的服务是否只绑了 127.0.0.1
function Get-ListenAddresses([int]$Port) {
    $addrs = @()
    try {
        $addrs = @(Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop | Select-Object -ExpandProperty LocalAddress -Unique)
    } catch { }
    return $addrs
}

function Test-WideBinding([int]$Port) {
    $addrs = Get-ListenAddresses $Port
    return (($addrs -contains '0.0.0.0') -or ($addrs -contains '::'))
}

function Show-Tail([string]$Path, [string]$Title) {
    if (-not (Test-Path $Path)) { Write-Log "  （没有找到 $Title 日志）" 'DarkGray'; return }
    $lines = Get-Content -Path $Path -Tail 15 -ErrorAction SilentlyContinue
    if (-not $lines) { Write-Log "  （$Title 日志为空，可能是窗口没能启动）" 'DarkGray'; return }
    Write-Log "  ---- $Title 日志最后 15 行 ----" 'DarkGray'
    foreach ($l in $lines) { Write-Log "  $l" 'DarkGray' }
}

# ---------------- 局域网地址探测 ----------------
# 返回本机所有可用的 IPv4 地址，并标记虚拟网卡（Hyper-V / VMware / WSL / 虚拟专用网等）
function Get-LanAddresses {
    $list = New-Object System.Collections.ArrayList
    try {
        $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop
        foreach ($ip in $ips) {
            $addr = [string]$ip.IPAddress
            if ($addr -match '^127\.' -or $addr -match '^169\.254\.') { continue }
            $alias = [string]$ip.InterfaceAlias
            $virtual = $false
            if ($alias -match '(?i)(vEthernet|VMware|VirtualBox|Hyper-V|Loopback|Teredo|Tailscale|ZeroTier|Docker|WSL|Bluetooth|VPN)') { $virtual = $true }
            [void]$list.Add([pscustomobject]@{ IP = $addr; Alias = $alias; Virtual = $virtual })
        }
    } catch {
        try {
            foreach ($nic in [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces()) {
                if ($nic.OperationalStatus -ne 'Up') { continue }
                if ($nic.NetworkInterfaceType -eq 'Loopback') { continue }
                foreach ($u in $nic.GetIPProperties().UnicastAddresses) {
                    if ($u.Address.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { continue }
                    $addr = $u.Address.ToString()
                    if ($addr -match '^127\.' -or $addr -match '^169\.254\.') { continue }
                    [void]$list.Add([pscustomobject]@{ IP = $addr; Alias = $nic.Name; Virtual = $false })
                }
            }
        } catch { }
    }
    return @($list)
}

# 优先选「有默认网关」的那块网卡，其次选非虚拟网卡
function Get-PrimaryLanIp([object[]]$Addresses) {
    if (-not $Addresses -or $Addresses.Count -eq 0) { return $null }
    $defaultAlias = ''
    try {
        $route = Get-NetRoute -DestinationPrefix '0.0.0.0/0' -ErrorAction Stop | Sort-Object RouteMetric | Select-Object -First 1
        if ($route) { $defaultAlias = [string]$route.InterfaceAlias }
    } catch { }
    if ($defaultAlias) {
        $hit = $Addresses | Where-Object { $_.Alias -eq $defaultAlias } | Select-Object -First 1
        if ($hit) { return $hit }
    }
    $hit = $Addresses | Where-Object { -not $_.Virtual } | Select-Object -First 1
    if ($hit) { return $hit }
    return ($Addresses | Select-Object -First 1)
}

function Test-IsAdmin {
    try {
        $id = [Security.Principal.WindowsIdentity]::GetCurrent()
        $p = New-Object Security.Principal.WindowsPrincipal($id)
        return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch { return $false }
}

# ---------------- 防火墙 ----------------
function Get-FirewallRuleName([int]$Port) { return "QianchuanOps-$Port" }

function Test-FirewallRule([int]$Port) {
    $name = Get-FirewallRuleName $Port
    $null = netsh advfirewall firewall show rule name="$name" 2>&1
    return ($LASTEXITCODE -eq 0)
}

# 返回当前活动网络的类别（Domain / Private / Public），用于判断是否需要额外提示
function Get-ActiveNetworkCategories {
    $result = @()
    try {
        $result = @(Get-NetConnectionProfile -ErrorAction Stop | ForEach-Object { [string]$_.NetworkCategory })
    } catch { }
    return $result
}

function Show-FirewallManualCommands([int[]]$Ports) {
    Write-Log '      以「管理员身份」打开 PowerShell，然后执行下面两条命令（复制整段即可）：' 'Yellow'
    foreach ($p in $Ports) {
        Write-Log ('      netsh advfirewall firewall add rule name="QianchuanOps-{0}" dir=in action=allow protocol=TCP localport={0} profile=domain,private' -f $p) 'White'
    }
    Write-Log '      或者：右键 scripts\ensure-firewall.ps1 →「使用 PowerShell 运行」（会自动请求管理员权限）' 'DarkGray'
}

# ---------------- 电源 / 休眠 ----------------
function Get-PowerAcValue([string]$Sub, [string]$Setting) {
    try {
        $out = (powercfg /query SCHEME_CURRENT $Sub $Setting 2>&1 | Out-String)
        $m = [regex]::Match($out, '(?i)(AC Power Setting Index|当前交流电源设置索引)[^\r\n]*?(0x[0-9a-fA-F]+)')
        if ($m.Success) { return [Convert]::ToInt32($m.Groups[2].Value, 16) }
    } catch { }
    return -1
}

Clear-Host
if ($Background) { $Host.UI.RawUI.WindowTitle = 'Qianchuan Ops (background)' }
Write-Log '==========================================================' 'Cyan'
Write-Log '   千川多账户盯盘后台 · 一键启动（局域网模式）' 'Cyan'
Write-Log '   数据库：本地 SQLite 文件，无需安装数据库' 'DarkGray'
Write-Log "   监听地址：$bindHost（本机与局域网均可访问）" 'DarkGray'
Write-Log "   启动日志：$logPath" 'DarkGray'
Write-Log '==========================================================' 'Cyan'

# ---------------- 1/7 检查 Python ----------------
Write-Step '[1/7] 检查依赖（Python）'
# 已建好虚拟环境时直接用 venv 里的 python，不依赖 PATH（任务计划后台运行也能用）
$systemPython = ''
try {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if ($pyCmd) { $systemPython = $pyCmd.Source }
} catch { }

if (-not (Test-Path $pythonExe)) {
    if (-not $systemPython) {
        Write-Err '没有找到 Python'
        Stop-WithMessage '没有找到 Python。请安装 Python 3.11 或更高版本（安装时务必勾选 Add Python to PATH），装好后重新双击 启动.bat。'
    }
    $sysVersion = ''
    try { $sysVersion = ((& $systemPython --version) 2>&1 | Out-String).Trim() } catch { $sysVersion = '' }
    if ($sysVersion -notmatch 'Python 3\.') {
        Write-Err "Python 不可用：$sysVersion"
        Stop-WithMessage 'Python 不可用（可能只是应用商店的占位程序）。请到 https://www.python.org 安装 3.11+ 并勾选 Add Python to PATH，然后重新双击 启动.bat。'
    }
    Write-Ok "$sysVersion（$systemPython）"
    Write-Note '首次运行，正在创建 backend\.venv（约 1-3 分钟，请勿关闭窗口）...'
    & $systemPython -m venv (Join-Path $backendDir '.venv')
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $pythonExe)) {
        Stop-WithMessage '创建 Python 虚拟环境失败。请重装 Python（勾选 Add Python to PATH）后重新双击 启动.bat。'
    }
} else {
    $pyVersion = ''
    try { $pyVersion = ((& $pythonExe --version) 2>&1 | Out-String).Trim() } catch { $pyVersion = '' }
    Write-Ok "$pyVersion（backend\.venv）"
}
Write-Note '正在检查后端依赖（已安装时会很快跳过）...'
& $pythonExe -m pip install -q -r (Join-Path $backendDir 'requirements.txt')
if ($LASTEXITCODE -ne 0) {
    # 开机自启时可能还没联网：依赖已装好就继续启动，不要把服务卡死
    & $pythonExe -c "import fastapi, uvicorn" 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) {
        Write-Warn '依赖检查失败（可能暂时没网），但已安装的依赖可用，继续启动'
    } else {
        Stop-WithMessage '后端依赖安装失败，通常是网络问题。请检查网络后重新双击 启动.bat。'
    }
}
Write-Ok '后端依赖就绪'

# ---------------- 2/7 准备配置与数据库 ----------------
Write-Step '[2/7] 准备配置与数据库'
$envFile = Join-Path $backendDir '.env'
if (-not (Test-Path $envFile)) {
    Copy-Item (Join-Path $backendDir '.env.example') $envFile
    Write-Ok '已生成 backend\.env（SQLite + 模拟数据源，无需修改）'
} else {
    Write-Ok '复用已有 backend\.env（不改动其中的任何配置）'
}
$dbFile = Join-Path $backendDir 'data\qianchuan_ops.db'
Write-Note '数据库类型：本地 SQLite 文件（不需要安装 PostgreSQL / MySQL）'
Write-Note "数据库文件：$dbFile"
if (Test-Path $dbFile) {
    Write-Ok '数据库已存在，启动后会自动补齐/更新演示数据'
} else {
    Write-Note '数据库不存在，后端首次启动时会自动建表并灌入演示数据（约 10-20 秒）'
}

# ---------------- 3/7 检查 Node ----------------
Write-Step '[3/7] 检查依赖（Node.js / 前端）'
# 解析 npm 的绝对路径，避免任务计划后台运行时 PATH 不完整
$npmCmd = ''
try {
    $npmInfo = Get-Command npm -ErrorAction SilentlyContinue
    if ($npmInfo) { $npmCmd = $npmInfo.Source }
} catch { }
if ($npmCmd -and $npmCmd -match '\.ps1$') {
    $sibling = Join-Path (Split-Path $npmCmd) 'npm.cmd'
    if (Test-Path $sibling) { $npmCmd = $sibling }
}
if (-not $npmCmd -and (Test-Path 'C:\Program Files\nodejs\npm.cmd')) {
    $npmCmd = 'C:\Program Files\nodejs\npm.cmd'
}
if (-not $npmCmd -or -not (Test-Path $npmCmd)) {
    Write-Err '没有找到 Node.js / npm'
    Stop-WithMessage '没有找到 Node.js / npm。请安装 Node.js 18 LTS（https://nodejs.org），装好后重新双击 启动.bat。'
}
$nodeVersion = ''
try { $nodeVersion = ((& (Join-Path (Split-Path $npmCmd) 'node.exe') -v) 2>&1 | Out-String).Trim() } catch { $nodeVersion = '' }
if ($nodeVersion -notmatch '^v') {
    try { $nodeVersion = ((& node -v) 2>&1 | Out-String).Trim() } catch { }
}
Write-Ok "Node.js $nodeVersion（$npmCmd）"
if (-not (Test-Path (Join-Path $frontendDir 'node_modules'))) {
    Write-Note '首次运行，正在安装前端依赖（约 1-3 分钟，请勿关闭窗口）...'
    Push-Location $frontendDir
    try { & $npmCmd install --no-fund --no-audit } finally { Pop-Location }
    if ($LASTEXITCODE -ne 0) {
        Stop-WithMessage '前端依赖安装失败，通常是网络问题。请检查网络后重新双击 启动.bat。'
    }
}
Write-Ok '前端依赖就绪'

# ---------------- 4/7 局域网地址 + 防火墙 ----------------
Write-Step '[4/7] 局域网地址与防火墙'
$lanAddrs = Get-LanAddresses
$primaryLan = Get-PrimaryLanIp $lanAddrs
if (-not $primaryLan) {
    Write-Warn '没有探测到局域网 IPv4 地址（可能没连网线/Wi-Fi），同事暂时无法访问'
    $lanIp = ''
} else {
    $lanIp = $primaryLan.IP
    Write-Ok ("本机局域网 IP：{0}（网卡：{1}）" -f $lanIp, $primaryLan.Alias)
    foreach ($a in ($lanAddrs | Where-Object { $_.IP -ne $lanIp })) {
        $tag = ''
        if ($a.Virtual) { $tag = '，虚拟网卡，一般不用' }
        Write-Note ("其他地址：{0}（{1}{2}）" -f $a.IP, $a.Alias, $tag)
    }
    Write-Ok ("同事访问地址：http://{0}:{1}" -f $lanIp, $FrontendPort)
    Write-Note ("后端接口文档：http://{0}:{1}/docs" -f $lanIp, $BackendPort)
}

$fwPorts = @($BackendPort, $FrontendPort)
$isAdmin = Test-IsAdmin
$missingPorts = @()
foreach ($p in $fwPorts) {
    if (Test-FirewallRule $p) {
        Write-Ok "防火墙：端口 $p 已放行（规则 QianchuanOps-$p）"
    } else {
        $missingPorts += $p
    }
}
if ($missingPorts.Count -gt 0) {
    if ($isAdmin) {
        Write-Note ("防火墙：正在为端口 {0} 添加放行规则..." -f ($missingPorts -join ', '))
        foreach ($p in $missingPorts) {
            $ruleName = Get-FirewallRuleName $p
            $null = netsh advfirewall firewall add rule name="$ruleName" dir=in action=allow protocol=TCP localport=$p profile=domain,private enable=yes 2>&1
            if (Test-FirewallRule $p) {
                Write-Ok "防火墙：端口 $p 已放行"
            } else {
                Write-Err "防火墙：端口 $p 放行失败（请看上面的 netsh 输出）"
            }
        }
    } else {
        Write-Warn ("防火墙：端口 {0} 还没有放行，同事可能访问不了" -f ($missingPorts -join ', '))
        Write-Warn '当前不是管理员，无法自动添加规则。请二选一：'
        Show-FirewallManualCommands $missingPorts
    }
}

$netCategories = Get-ActiveNetworkCategories
if ($netCategories -contains 'Public') {
    Write-Warn '当前网络类型是「公用网络」，Windows 默认会阻止局域网访问本机服务'
    Write-Log '      以管理员身份执行（二选一）：' 'Yellow'
    Write-Log "      Set-NetConnectionProfile -InterfaceAlias '$($primaryLan.Alias)' -NetworkCategory Private" 'White'
    Write-Log ('      或把防火墙规则改为全网络：netsh advfirewall firewall add rule name="QianchuanOps-{0}" dir=in action=allow protocol=TCP localport={0} profile=any' -f $FrontendPort) 'White'
}

# 休眠检查：机器睡眠后，同事的页面会打不开
$standby = Get-PowerAcValue 'SUB_SLEEP' 'STANDBYIDLE'
$hibernate = Get-PowerAcValue 'SUB_SLEEP' 'HIBERNATEIDLE'
$sleepMinutes = @()
if ($standby -gt 0) { $sleepMinutes += ('睡眠 {0} 分钟' -f [int]($standby / 60)) }
if ($hibernate -gt 0) { $sleepMinutes += ('休眠 {0} 分钟' -f [int]($hibernate / 60)) }
if ($sleepMinutes.Count -gt 0) {
    Write-Warn ('电源设置：插电时空闲后会{0}，睡眠期间同事将无法访问' -f ($sleepMinutes -join '、'))
    Write-Log '      以管理员身份执行一次（永不睡眠/休眠）：' 'Yellow'
    Write-Log '      powercfg /change standby-timeout-ac 0 ; powercfg /change hibernate-timeout-ac 0' 'White'
} elseif ($standby -eq 0 -and $hibernate -eq 0) {
    Write-Ok '电源设置：插电时不会自动睡眠/休眠'
} else {
    Write-Note '电源设置：未能读取当前方案，请在「电源和睡眠」里确认插电时不会睡眠'
}

# ---------------- 5/7 启动后端 ----------------
Write-Step '[5/7] 启动后端'
$startAt = Get-Date
$windowStyle = 'Normal'
if ($Background) { $windowStyle = 'Hidden' }
if (Test-Port $BackendPort) {
    Write-Warn "端口 $BackendPort 已有服务在运行，直接复用（如需重启请先运行 scripts\stop-service.ps1）"
    if (-not (Test-WideBinding $BackendPort)) {
        Write-Warn "但该服务只监听 127.0.0.1（旧方式启动的），同事访问不到；请运行 scripts\stop-service.ps1 后重新启动"
    }
} else {
    $beCmd = "`$env:PYTHONPATH='.'; Set-Location -LiteralPath '$backendDir'; & '$pythonExe' -m uvicorn app.main:app --host $bindHost --port $BackendPort 2>&1 | Tee-Object -FilePath '$backendLog'"
    # 后台模式不要 -NoExit：服务退出后包装用的 powershell 也要退出，否则每次重启都会留下一个隐藏的空壳进程
    $beArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $beCmd)
    if (-not $Background) { $beArgs = @('-NoExit') + $beArgs }
    Start-Process powershell -ArgumentList $beArgs -WindowStyle $windowStyle | Out-Null
    if ($Background) {
        Write-Ok "后端已转入后台运行（无窗口），日志：$backendLog"
    } else {
        Write-Ok "已弹出『后端』窗口，日志：$backendLog"
    }
}

# ---------------- 6/7 启动前端 + 等待就绪 ----------------
Write-Step '[6/7] 启动前端，并等待前后端就绪'
if (Test-Port $FrontendPort) {
    Write-Warn "端口 $FrontendPort 已有服务在运行，直接复用"
    if (-not (Test-WideBinding $FrontendPort)) {
        Write-Warn "但该服务只监听 127.0.0.1（旧方式启动的），同事访问不到；请运行 scripts\stop-service.ps1 后重新启动"
    }
} else {
    $feCmd = "Set-Location -LiteralPath '$frontendDir'; `$env:BROWSER='none'; `$env:BACKEND_ORIGIN='http://127.0.0.1:$BackendPort'; `$env:FRONTEND_PORT='$FrontendPort'; & '$npmCmd' run dev -- --host $bindHost --port $FrontendPort --strictPort 2>&1 | Tee-Object -FilePath '$frontendLog'"
    $feArgs = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', $feCmd)
    if (-not $Background) { $feArgs = @('-NoExit') + $feArgs }
    Start-Process powershell -ArgumentList $feArgs -WindowStyle $windowStyle | Out-Null
    if ($Background) {
        Write-Ok "前端已转入后台运行（无窗口），日志：$frontendLog"
    } else {
        Write-Ok "已弹出『前端』窗口，日志：$frontendLog"
    }
}

$backendReady = $false
$frontendReady = $false
$browserOpened = $false
$backendDeadline = (Get-Date).AddSeconds(60)
$frontendDeadline = (Get-Date).AddSeconds(90)
$openBrowser = (-not $NoBrowser) -and (-not $Background)
$lanFrontendUrl = ''
if ($lanIp) { $lanFrontendUrl = "http://{0}:{1}" -f $lanIp, $FrontendPort }

while ((Get-Date) -lt $frontendDeadline) {
    if (-not $backendReady -and (Get-Date) -lt $backendDeadline) {
        $backendReady = Test-Http "$backendUrl/api/v1/health"
        if ($backendReady) {
            Write-Ok ('后端就绪（用时 {0:N0} 秒）：{1}/docs' -f ((Get-Date) - $startAt).TotalSeconds, $backendUrl)
        }
    }
    if (-not $frontendReady) {
        $frontendReady = Test-Http "$frontendLocalUrl/"
        if ($frontendReady) {
            Write-Ok ('前端就绪（用时 {0:N0} 秒）：{1}' -f ((Get-Date) - $startAt).TotalSeconds, $frontendLocalUrl)
        }
    }
    if ($frontendReady -and -not $browserOpened -and $openBrowser) {
        Write-Note '正在打开浏览器...'
        if ($lanFrontendUrl) { Start-Process $lanFrontendUrl | Out-Null } else { Start-Process $frontendLocalUrl | Out-Null }
        $browserOpened = $true
        Write-Ok '浏览器已打开'
    }
    if ($backendReady -and $frontendReady) { break }
    $elapsed = ((Get-Date) - $startAt).TotalSeconds
    if ([math]::Floor($elapsed) % 10 -eq 0) {
        $b = if ($backendReady) { '就绪' } else { '等待中' }
        $f = if ($frontendReady) { '就绪' } else { '等待中' }
        Write-Note ('已等待 {0:N0} 秒 —— 后端：{1}，前端：{2}' -f $elapsed, $b, $f)
    }
    Start-Sleep -Seconds 1
}

# ---------------- 7/7 结果 ----------------
Write-Step '[7/7] 检查结果'
$dbReady = Test-Path $dbFile
if ($backendReady) {
    Write-Ok "后端可用：$backendUrl/docs"
    if ($dbReady) {
        $size = [math]::Round((Get-Item $dbFile).Length / 1KB, 1)
        Write-Ok "数据库正常：$dbFile（$size KB）"
    } else {
        Write-Warn "数据库文件还没生成：$dbFile"
    }
} else {
    Write-Err '后端 60 秒内没有就绪'
    Show-Tail $backendLog '后端'
}
if ($frontendReady) {
    Write-Ok "前端可用：$frontendLocalUrl"
    if ($lanFrontendUrl) {
        if (Test-Http "$lanFrontendUrl/") {
            Write-Ok "局域网地址可用：$lanFrontendUrl"
        } else {
            Write-Warn "本机能打开，但 $lanFrontendUrl 暂时打不开——通常是防火墙/网络类型（公用网络）问题，见上面的提示"
        }
    }
} else {
    Write-Err '前端 90 秒内没有就绪'
    Show-Tail $frontendLog '前端'
}
Write-Note "完整启动日志：$logPath"

$autostartInstalled = $false
$null = schtasks /query /tn 'QianchuanOps-Web' 2>&1
if ($LASTEXITCODE -eq 0) { $autostartInstalled = $true }

if (-not ($backendReady -and $frontendReady)) {
    Write-Log ''
    Write-Log '==========================================================' 'Red'
    Write-Log ' 没有启动成功，请做这一件事：' 'Red'
    if (-not $backendReady) {
        Write-Log ' 把项目根目录的 启动日志.txt 发给技术同学（已包含后端报错）。' 'Yellow'
    } else {
        Write-Log ' 把项目根目录的 启动日志.txt 发给技术同学（已包含前端报错）。' 'Yellow'
    }
    Write-Log '==========================================================' 'Red'
    Close-Log
    Wait-Key '按回车键关闭本窗口（后端/前端窗口会保留，方便查看报错）'
    exit 1
}

Write-Log ''
Write-Log '----------------------------------------------------------' 'Green'
Write-Log (' 启动完成，用时 {0:N0} 秒' -f ((Get-Date) - $startAt).TotalSeconds) 'Green'
if ($lanFrontendUrl) {
    Write-Log " 同事访问：$lanFrontendUrl" 'Green'
} else {
    Write-Log " 本机访问：$frontendLocalUrl" 'Green'
}
if ($openBrowser) { Write-Log ' （本机浏览器已打开）' 'DarkGray' }
Write-Log ' 演示账号：admin / Admin@123' 'Yellow'
Write-Log ''
if ($autostartInstalled) {
    Write-Log ' 开机自启：已配置（任务计划程序 QianchuanOps-Web）' 'Green'
} else {
    Write-Log ' 开机自启：未配置。需要重启后自动运行，请以管理员身份执行：' 'Yellow'
    Write-Log '   powershell -ExecutionPolicy Bypass -File scripts\install-autostart.ps1' 'White'
}
Write-Log ' 停止服务：powershell -ExecutionPolicy Bypass -File scripts\stop-service.ps1' 'DarkGray'
Write-Log ' 查看状态：powershell -ExecutionPolicy Bypass -File scripts\status.ps1' 'DarkGray'
Write-Log " 数据库：$dbFile（删掉后重启会自动重建演示数据）" 'DarkGray'
Write-Log ' 部署/运维说明：docs\局域网部署与运维.md' 'DarkGray'
Write-Log " 启动日志：$logPath" 'DarkGray'
Write-Log '----------------------------------------------------------' 'Green'
Close-Log
Wait-Key '按回车键关闭本窗口（不影响前后端继续运行）'
