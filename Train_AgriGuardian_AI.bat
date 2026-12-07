@echo off
rem Trains the AgriGuardian v4 AI models on this PC's GPU (about 1-3 hours, mostly downloads and training).
rem Keep the laptop plugged in and awake. Progress: logs\v4_pipeline.log
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\v4\run_v4_pipeline.ps1"
echo.
echo Finished. You can close this window.
pause
