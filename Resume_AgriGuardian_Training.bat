@echo off
rem Resumes an interrupted v4 training run from its best saved epoch, with pauses so the laptop runs cooler.
rem Keep the laptop plugged in, on a hard flat surface, and awake. Progress: models\vision\v4\train_log.txt
cd /d "%~dp0"
set AGRIGUARDIAN_V4_WORKERS=4
set AGRIGUARDIAN_V4_COOLDOWN=60
set AGRIGUARDIAN_V4_STEP_PAUSE=0.08
set PYTHONUTF8=1
".venv\Scripts\python.exe" scripts\v4\train_v4.py --resume
echo.
echo Finished. You can close this window.
pause
