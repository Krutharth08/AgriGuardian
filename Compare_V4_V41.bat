@echo off
rem Scores the live v4 and the v4.1 candidate on the same test photos. Results: models\vision\v4_1\compare\comparison.json
cd /d "%~dp0"
set PYTHONUTF8=1
if not exist "models\vision\v4_1\compare" mkdir "models\vision\v4_1\compare"
".venv\Scripts\python.exe" scripts\v4\compare_v4_v41.py > models\vision\v4_1\compare\compare_log.txt 2>&1
echo EXIT=%ERRORLEVEL%>> models\vision\v4_1\compare\compare_log.txt
echo Finished. You can close this window.
pause
