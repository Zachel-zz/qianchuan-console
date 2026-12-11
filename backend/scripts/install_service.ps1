# Register backend as a native Windows service (run elevated).
$ErrorActionPreference = "Stop"

$svcName = "QianchuanConsole"
$python = "E:\qianchuan-console\backend\.venv\Scripts\python.exe"
$entry = "E:\qianchuan-console\backend\scripts\windows_service.py"

if (-not (Test-Path $python)) { throw "python not found: $python" }
if (-not (Test-Path $entry)) { throw "entry not found: $entry" }

if (Get-Service $svcName -ErrorAction SilentlyContinue) {
    Stop-Service $svcName -Force -ErrorAction SilentlyContinue
    Start-Sleep -Seconds 2
    sc.exe delete $svcName | Out-Null
    Start-Sleep -Seconds 2
}

$conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
foreach ($conn in $conns) {
    taskkill.exe /F /PID $conn.OwningProcess | Out-Null
}
Start-Sleep -Seconds 3
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    throw "port 8000 is still in use, stop the old process first"
}

& $python $entry --startup=auto install
sc.exe config $svcName start= auto | Out-Null
sc.exe failure $svcName reset= 86400 actions= restart/5000/restart/10000/restart/30000 | Out-Null

Start-Service $svcName
Start-Sleep -Seconds 20
$status = (Get-Service $svcName).Status
$health = try {
    (Invoke-RestMethod "http://127.0.0.1:8000/api/v1/health" -TimeoutSec 10).status
} catch {
    "ERR: $_"
}
Write-Output "service=$status health=$health"
if ($status -ne "Running") { exit 1 }
