@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Qianchuan Ops Diagnostics
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0diag.ps1"
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo Diagnostics failed. See the report file in this folder.
  pause
)
