@echo off
REM Runs the aerial model pipeline (download, build, train, evaluate) on this PC.
cd /d "%~dp0..\.."
title AgriGuardian aerial training
".venv\Scripts\python.exe" scripts\aerial\run_aerial_pipeline.py
echo.
echo Pipeline finished. See models\vision\aerial\v1\pipeline_log.txt
pause
