@echo off
REM Starts AgriGuardian (API, workers, frontend) and opens it in the browser.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\start_local.ps1
pause
