# 千川多账户盯盘后台 · 环境诊断（不启动服务）
# 双击 诊断.bat 运行；结果同时写入项目根目录的 诊断报告.txt

param([switch]$NoWait)

$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

$root = $PSScriptRoot
if (-not $root) { $root = Split-Path -Parent $MyInvocation.MyCommand.Path }
$backendDir = Join-Path $root 'backend'
$frontendDir = Join-Path $root 'frontend'
$pythonExe = Join-Path $backendDir '.venv\Scripts\python.exe'
$reportPath = Join-Path $root '诊断报告.txt'
$problems = New-Object System.Collections.ArrayList

$script:writer = New-Object System.IO.StreamWriter($reportPath, $false, (New-Object System.Text.UTF8Encoding $true))
$script:writer.AutoFlush = $true

function Say([string]$text, [string]$color = 'Gray') {
    Write-Host $text -ForegroundColor $color
    $script:writer.WriteLine($text)
}
function Item([string]$name, [bool]$ok, [string]$detail) {
    $mark = if ($ok) { '[OK]  ' } else { '[X]   ' }
    $color = if ($ok) { 'Green' } else { 'Red' }
    Say "  $mark$name：$detail" $color
    if (-not $ok) { [void]$problems.Add($name) }
}

Say '==========================================================' 'Cyan'
Say '   千川多账户盯盘后台 · 环境诊断（不会启动服务）' 'Cyan'
Say '==========================================================' 'Cyan'
Say ''

# 1 Python
$pyOk = $false
$pyDetail = ''
if (Get-Command python -ErrorAction SilentlyContinue) {
    $ver = ''
    try { $ver = ((& python --version) 2>&1 | Out-String).Trim() } catch { $ver = '' }
    if ($ver -match 'Python 3\.') { $pyOk = $true; $pyDetail = $ver } else { $pyDetail = "版本异常：$ver（可能是应用商店占位程序）" }
} else {
    $pyDetail = '没有找到 python 命令'
}
Item 'Python' $pyOk $pyDetail
$venvOk = Test-Path $pythonExe
$venvDetail = if ($venvOk) { $pythonExe } else { '不存在，双击 启动.bat 会自动创建' }
Item 'Python 虚拟环境 backend\.venv' $venvOk $venvDetail

# 2 后端配置
$envFile = Join-Path $backendDir '.env'
if (Test-Path $envFile) {
    $dbLine = (Get-Content $envFile -Encoding UTF8 | Where-Object { $_ -match '^\s*DATABASE_URL\s*=' } | Select-Object -First 1)
    if (-not $dbLine) { $dbLine = 'DATABASE_URL=（未配置，默认 SQLite）' }
    $isPg = $dbLine -match 'postgresql'
    Item '配置文件 backend\.env' $true ($dbLine.Trim())
    if ($isPg) {
        Say '  [注意] 当前配置指向 PostgreSQL。如果没安装/没启动 PostgreSQL，后端会起不来。' 'Yellow'
        Say '         建议把 DATABASE_URL 改成：DATABASE_URL=sqlite:///./data/qianchuan_ops.db' 'Yellow'
    } else {
        Say '  [说明] 当前使用本地 SQLite 文件，不需要安装任何数据库。' 'DarkGray'
    }
} else {
    Item '配置文件 backend\.env' $false '不存在，双击 启动.bat 会自动从 .env.example 复制'
}

# 3 数据库
$dbFile = Join-Path $backendDir 'data\qianchuan_ops.db'
if (Test-Path $dbFile) {
    $kb = [math]::Round((Get-Item $dbFile).Length / 1KB, 1)
    Item '数据库文件' $true "$dbFile（$kb KB）"
    if (Test-Path $pythonExe) {
        $py = @'
import sqlite3, sys
try:
    con = sqlite3.connect(sys.argv[1])
    cur = con.cursor()
    cur.execute("select name from sqlite_master where type='table'")
    tables = sorted(r[0] for r in cur.fetchall())
    print("表数量=%d" % len(tables))
    for t in ("users", "advertisers", "metric_points", "operation_logs"):
        if t in tables:
            cur.execute("select count(*) from %s" % t)
            print("%s=%d" % (t, cur.fetchone()[0]))
    con.close()
except Exception as exc:
    print("读取失败：%s" % exc)
'@
        $tmp = Join-Path $env:TEMP 'qc_diag_db.py'
        [IO.File]::WriteAllText($tmp, $py, (New-Object System.Text.UTF8Encoding $false))
        $out = (& $pythonExe $tmp $dbFile 2>&1 | Out-String).Trim()
        foreach ($line in ($out -split "`r?`n")) { if ($line.Trim()) { Say "         $line" 'DarkGray' } }
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    }
} else {
    Item '数据库文件' $false "不存在：$dbFile（首次启动后端会自动创建）"
}

# 4 Node
$nodeOk = $false
if (Get-Command npm -ErrorAction SilentlyContinue) {
    $nodeVer = ((& node -v) 2>&1 | Out-String).Trim()
    Item 'Node.js' $true $nodeVer
    $nodeOk = $true
} else {
    Item 'Node.js / npm' $false '没有找到 npm 命令'
}
$nodeModulesOk = Test-Path (Join-Path $frontendDir 'node_modules')
$nodeModulesDetail = if ($nodeModulesOk) { '已安装' } else { '未安装，双击 启动.bat 会自动安装' }
Item '前端依赖 frontend\node_modules' $nodeModulesOk $nodeModulesDetail

# 5 端口
Say ''
Say '  ---- 端口占用 ----' 'Cyan'
foreach ($port in @(8000, 5173)) {
    $conns = @()
    try { $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop } catch { $conns = @() }
    if ($conns.Count -eq 0) {
        Say "  端口 $port：空闲" 'DarkGray'
    } else {
        $owners = @()
        foreach ($c in $conns) {
            $procName = '未知进程'
            try { $procName = (Get-Process -Id $c.OwningProcess -ErrorAction Stop).ProcessName } catch { }
            $owners += "$($c.LocalAddress):$port <- $procName(PID=$($c.OwningProcess))"
        }
        Say "  端口 $port：被占用 —— $($owners -join '；')" 'Yellow'
    }
}

# 6 现有服务是否可用
Say ''
Say '  ---- 服务可用性 ----' 'Cyan'
function Test-Http([string]$Url) {
    try {
        $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 3 -ErrorAction Stop
        return "$($resp.StatusCode)"
    } catch {
        return '连接失败'
    }
}
Say ("  后端 http://127.0.0.1:8000/api/v1/health -> " + (Test-Http 'http://127.0.0.1:8000/api/v1/health')) 'DarkGray'
Say ("  前端 http://localhost:5173/ -> " + (Test-Http 'http://localhost:5173/')) 'DarkGray'

# 7 最近日志
Say ''
Say '  ---- 最近一次启动日志（尾部） ----' 'Cyan'
foreach ($f in @((Join-Path $root '启动日志.txt'), (Join-Path $root 'logs\后端.log'), (Join-Path $root 'logs\前端.log'))) {
    if (Test-Path $f) {
        Say "  >> $f" 'DarkGray'
        Get-Content $f -Tail 8 -ErrorAction SilentlyContinue | ForEach-Object { Say "     $_" 'DarkGray' }
    }
}

# 8 结论
Say ''
Say '==========================================================' 'Cyan'
if ($problems.Count -eq 0) {
    Say ' 结论：环境正常。如果页面仍打不开，直接双击 启动.bat 再试一次。' 'Green'
} else {
    Say (' 结论：发现 {0} 个问题：{1}' -f $problems.Count, ($problems -join '、')) 'Yellow'
    if ($problems -contains 'Python' -or $problems -contains 'Python 虚拟环境 backend\.venv' -or $problems -contains '配置文件 backend\.env' -or $problems -contains '数据库文件') {
        Say ' 建议：先双击 启动.bat，它会自动补齐虚拟环境、配置和数据库。' 'Yellow'
    }
    if ($problems -contains 'Node.js / npm') {
        Say ' 建议：安装 Node.js 18 LTS（https://nodejs.org）后重新双击 启动.bat。' 'Yellow'
    }
}
Say ' 完整报告已保存：诊断报告.txt（把它发给技术同学即可）' 'DarkGray'
Say '==========================================================' 'Cyan'

if ($script:writer) { $script:writer.Flush(); $script:writer.Close() }
if (-not $NoWait) { Read-Host '按回车键关闭本窗口' }
