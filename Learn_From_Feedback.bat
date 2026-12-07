@echo off
rem Retrains the AgriGuardian AI on expert-reviewed farmer feedback and redeploys ONLY if the new model is better.
rem Needs this PC's GPU; log: logs\learning.log ; decision: models\vision\v4\learning_report.json
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\v4\run_learning.ps1"
