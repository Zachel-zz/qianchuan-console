@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "E:\qianchuan-console\backend\scripts\open_lan_firewall.ps1" > "E:\qianchuan-console\logs\firewall.log" 2>&1
exit /b %ERRORLEVEL%
