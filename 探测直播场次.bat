@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if not exist "backend\.venv\Scripts\python.exe" (
  echo [ERROR] backend\.venv\Scripts\python.exe not found.
  echo Install backend dependencies first, then run this file again.
  pause
  exit /b 1
)
"backend\.venv\Scripts\python.exe" "backend\scripts\probe_live_analysis.py" %*
echo.
pause
