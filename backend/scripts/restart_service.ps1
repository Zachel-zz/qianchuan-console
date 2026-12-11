# Restart QianchuanConsole cleanly and make sure port 8000 is free.
# 由 /api/v1/admin/restart-service 通过 WMI 以服务身份启动，父进程应为 WmiPrvSE。
$ErrorActionPreference = "Stop"
$svcName = "QianchuanConsole"
$logDir = Join-Path $PSScriptRoot "..\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$logFile = Join-Path $logDir "restart_service.log"

$self = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $PID) -ErrorAction SilentlyContinue
$parent = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $self.ParentProcessId) -ErrorAction SilentlyContinue
$line = "[{0}] pid={1} parentPid={2} parent={3} svc={4} begin" -f (Get-Date).ToString("yyyy-MM-dd HH:mm:ss"), $PID, $self.ParentProcessId, $parent.Name, $svcName
Add-Content -Path $logFile -Value $line -Encoding UTF8

Stop-Service $svcName -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 5

$conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
foreach ($conn in $conns) {
    taskkill.exe /F /PID $conn.OwningProcess | Out-Null
}
Start-Sleep -Seconds 3
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) {
    throw "port 8000 is still in use"
}

Start-Service $svcName
Start-Sleep -Seconds 18
$status = (Get-Service $svcName).Status
Add-Content -Path $logFile -Value ("[{0}] pid={1} done service={2}" -f (Get-Date).ToString("yyyy-MM-dd HH:mm:ss"), $PID, $status) -Encoding UTF8
Write-Output ("service=" + $status)
