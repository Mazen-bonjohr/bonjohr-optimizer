@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0runtime\python.exe" (
  set "PATH=%~dp0runtime;%PATH%"
)
if exist "%~dp0Bonjohr Optimizer.exe" (
  start "" "%~dp0Bonjohr Optimizer.exe" %*
  exit /b 0
)
powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%~dp0launch_win.ps1"
