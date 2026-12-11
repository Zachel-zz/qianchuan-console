@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "E:\qianchuan-console\backend\scripts\install_service.ps1" > "E:\qianchuan-console\logs\install_service.log" 2>&1
exit /b %ERRORLEVEL%
