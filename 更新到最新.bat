@echo off
rem Qianchuan Ops - one-click update from git master and restart the service.
rem All Chinese messages are printed by scripts\update_local.ps1.
chcp 65001 >nul
cd /d "%~dp0"
title Qianchuan Ops Updater

where powershell.exe >nul 2>nul
if errorlevel 1 (
  echo.
  echo [X] powershell.exe not found. Windows 7 or later is required.
  echo.
  pause
  exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\update_local.ps1"
exit /b %ERRORLEVEL%
