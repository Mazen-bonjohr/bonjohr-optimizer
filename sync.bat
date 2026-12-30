@echo off
setlocal
cd /d "%~dp0"
echo Syncing Bonjohr Optimizer with GitHub...
git pull --ff-only
echo.
if %errorlevel%==0 (
  echo Up to date! Run launch.bat to start Bonjohr Optimizer.
) else (
  echo Git pull failed. Make sure git and gh auth are configured on this PC.
)
pause
