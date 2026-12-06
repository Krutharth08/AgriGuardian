@echo off
REM Deploys a PREVIEW of AgriGuardian to Vercel (not production). See docs\deploy\VERCEL.md.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\deploy\deploy_vercel_preview.ps1
pause
