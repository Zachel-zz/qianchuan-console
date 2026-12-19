# 千川盯盘台 · P1 发布检查单（六项门禁）
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\release-check.ps1
#   powershell -ExecutionPolicy Bypass -File scripts\release-check.ps1 -SkipApi
#   powershell -ExecutionPolicy Bypass -File scripts\release-check.ps1 -Profile rollback
#
# 规则：六项（DATA_SOURCE / EXECUTOR / BOOST_REAL_EXECUTE / AUTO_BOOST_REAL_EXECUTE /
#       REPORT_DATA_PERIOD / PRODUCT_PLAN_CREATE_API）任一项缺项或取值非法，退出码 1。
# 说明：只读 backend\.env 与 /api/v1/meta/system，不修改任何配置、不重启服务。

param(
    [string]$EnvFile = '',
    [string]$ApiBase = 'http://127.0.0.1:8000',
    [ValidateSet('release', 'rollback')][string]$Profile = 'release',
    [switch]$SkipApi,
    [string]$JsonOut = '',
    [switch]$NoPause
)

$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }

$scriptDir = $PSScriptRoot
if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
$root = Split-Path -Parent $scriptDir

if (-not $EnvFile) { $EnvFile = Join-Path $root 'backend\.env' }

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

$argsList = @(
    (Join-Path $scriptDir 'release_check.py'),
    '--env-file', $EnvFile,
    '--api-base', $ApiBase,
    '--profile', $Profile
)
if ($SkipApi) { $argsList += '--skip-api' }
if ($JsonOut) { $argsList += @('--json-out', $JsonOut) }

& $python @argsList
$code = $LASTEXITCODE
if ($null -eq $code) { $code = 0 }

if (-not $NoPause) {
    Write-Host ''
    try { [void](Read-Host '按回车键关闭窗口') } catch { }
}
exit $code
