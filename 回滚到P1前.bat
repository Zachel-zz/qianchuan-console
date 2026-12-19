@echo off
rem Qianchuan Ops - rollback to the pre-p1 tag (detached HEAD).
rem The PowerShell script is copied to TEMP first, because it is removed
rem from the working tree when switching to pre-p1.
chcp 65001 >nul
cd /d "%~dp0"
title Qianchuan Ops Rollback to pre-p1

if not exist "%~dp0scripts\rollback_to_pre_p1.ps1" (
  echo.
  echo [X] scripts\rollback_to_pre_p1.ps1 not found.
  echo     Please restore the scripts folder or update to the latest version first.
  echo.
  pause
  exit /b 1
)

set "ROLLBACK_PS=%TEMP%\qianchuan-rollback-pre-p1-%RANDOM%.ps1"
copy /Y "%~dp0scripts\rollback_to_pre_p1.ps1" "%ROLLBACK_PS%" >nul
if errorlevel 1 (
  echo.
  echo [X] Failed to copy the rollback script to the TEMP folder.
  echo     Check permissions or run this file as administrator.
  echo.
  pause
  exit /b 1
)

where powershell.exe >nul 2>nul
if errorlevel 1 (
  echo.
  echo [X] powershell.exe not found. Windows 7 or later is required.
  echo.
  pause
  exit /b 1
)

powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%ROLLBACK_PS%" -RepoRoot "%~dp0"
exit /b %ERRORLEVEL%
