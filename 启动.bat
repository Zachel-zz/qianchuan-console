@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Qianchuan Ops Launcher
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Startup failed. Please read the message in the window above.
  pause
)
