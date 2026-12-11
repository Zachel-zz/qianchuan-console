# 千川盯盘后台 · 防火墙规则管理
# 用法（普通权限即可检测，添加/删除需要管理员）：
#   powershell -ExecutionPolicy Bypass -File scripts\ensure-firewall.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\ensure-firewall.ps1 -Add -Elevate
#   powershell -ExecutionPolicy Bypass -File scripts\ensure-firewall.ps1 -Remove -Elevate
# 退出码：0 正常/已放行；2 缺少管理员权限；1 其它失败

param(
    # 用字符串接收，避免 powershell -File 传数组时被拆错：-Ports 5173,8000
    [string]$Ports = '5173,8000',
    [ValidateSet('domain,private', 'private', 'domain', 'any')]
    [string]$Profile = 'domain,private',
    [switch]$Add,
    [switch]$Remove,
    [switch]$Elevate
)

$ErrorActionPreference = 'Continue'

$portList = @($Ports -split '[,;\s]+' | Where-Object { $_ -ne '' } | ForEach-Object { [int]$_ })
if ($portList.Count -eq 0) { $portList = @(5173, 8000) }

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

function Get-RuleName([int]$Port) { return "QianchuanOps-$Port" }

function Test-Rule([int]$Port) {
    $null = netsh advfirewall firewall show rule name="$(Get-RuleName $Port)" 2>&1
    return ($LASTEXITCODE -eq 0)
}

function Show-Manual([int[]]$Targets) {
    Write-Warn '需要管理员权限。请二选一：'
    Write-Note '  1) 右键本文件 →「使用 PowerShell 运行」，脚本会自动请求管理员权限'
    Write-Note '  2) 以管理员身份打开 PowerShell，执行：'
    foreach ($p in $Targets) {
        Write-Host ('     netsh advfirewall firewall add rule name="QianchuanOps-{0}" dir=in action=allow protocol=TCP localport={0} profile={1}' -f $p, $Profile) -ForegroundColor White
    }
}

Write-Host '==========================================================' -ForegroundColor Cyan
Write-Host ' 千川盯盘后台 · 防火墙规则' -ForegroundColor Cyan
Write-Host '==========================================================' -ForegroundColor Cyan

$isAdmin = Test-IsAdmin
$notAdmin = -not $isAdmin

# 需要管理员才能做的动作：非管理员时提权或直接给出命令
if ($notAdmin -and ($Add -or $Remove)) {
    if ($Elevate) {
        Write-Note '正在请求管理员权限（会弹出 UAC 确认框）...'
        $argText = '-NoProfile -ExecutionPolicy Bypass -File "{0}" -Ports "{1}" -Profile {2}' -f $PSCommandPath, ($portList -join ','), $Profile
        if ($Add) { $argText += ' -Add' }
        if ($Remove) { $argText += ' -Remove' }
        try {
            $proc = Start-Process powershell -ArgumentList $argText -Verb RunAs -Wait -PassThru
            exit $proc.ExitCode
        } catch {
            Write-Err '提权被取消或失败（UAC 未确认）'
            exit 2
        }
    }
    Show-Manual $portList
    exit 2
}

if ($Remove) {
    foreach ($p in $portList) {
        $name = Get-RuleName $p
        if (Test-Rule $p) {
            $null = netsh advfirewall firewall delete rule name="$name" 2>&1
            if (Test-Rule $p) { Write-Err "删除失败：$name" } else { Write-Ok "已删除规则：$name" }
        } else {
            Write-Note "规则不存在，跳过：$name"
        }
    }
    exit 0
}

$allOk = $true
foreach ($p in $portList) {
    $name = Get-RuleName $p
    if (Test-Rule $p) {
        Write-Ok "端口 $p 已放行（规则 $name）"
        continue
    }
    if (-not $Add) {
        Write-Warn "端口 $p 未放行（缺少规则 $name）"
        $allOk = $false
        continue
    }
    Write-Note "正在添加规则 $name ..."
    $out = netsh advfirewall firewall add rule name="$name" dir=in action=allow protocol=TCP localport=$p profile=$Profile enable=yes 2>&1
    if (Test-Rule $p) {
        Write-Ok "端口 $p 已放行（网络范围：$Profile）"
    } else {
        Write-Err "端口 $p 添加失败：$($out -join ' ')"
        $allOk = $false
    }
}

# 公用网络会拦截入站访问，给出提示
try {
    $publicProfiles = @(Get-NetConnectionProfile -ErrorAction Stop | Where-Object { $_.NetworkCategory -eq 'Public' })
    if ($publicProfiles.Count -gt 0) {
        Write-Warn '当前网络类型是「公用网络」，Windows 会拦截入站访问'
        Write-Note ('  以管理员执行：Set-NetConnectionProfile -InterfaceAlias "{0}" -NetworkCategory Private' -f $publicProfiles[0].InterfaceAlias)
        if ($Profile -ne 'any') {
            Write-Note ('  或把规则改成全网络：重新执行本脚本并加 -Profile any（或直接 delete 后重加 profile=any）')
        }
    }
} catch { }

if ($allOk) {
    Write-Ok '防火墙检查通过'
    exit 0
}
if (-not $Add) {
    Write-Note '未放行不影响本机使用，但同事无法访问'
    Show-Manual $portList
}
exit 1
