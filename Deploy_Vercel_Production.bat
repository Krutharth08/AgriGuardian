@echo off
REM Deploys AgriGuardian to Vercel PRODUCTION (https://agriguardian-two.vercel.app). See docs\deploy\VERCEL.md.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\deploy\deploy_vercel_production.ps1
pause
