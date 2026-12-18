@echo off
rem Qianchuan Ops - online SQLite backup (the backend can keep running).
rem All Chinese messages are printed by scripts\backup_db.ps1.
chcp 65001 >nul
cd /d "%~dp0"
title Qianchuan Ops Database Backup

where powershell.exe >nul 2>nul
if errorlevel 1 (
  echo.
  echo [X] powershell.exe not found. Windows 7 or later is required.
  echo.
  pause
  exit /b 1
)

if not exist "%~dp0scripts\backup_db.ps1" (
  echo.
  echo [X] scripts\backup_db.ps1 not found. Please restore the scripts folder.
  echo.
  pause
  exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\backup_db.ps1"
exit /b %ERRORLEVEL%
