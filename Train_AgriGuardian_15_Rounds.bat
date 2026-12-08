@echo off
rem Trains AgriGuardian v4 for 15 rounds (epochs) on this laptop GPU, with cooling pauses.
rem Results go to models\vision\v4_run15 so the model the app uses now is NOT changed.
rem If the laptop stops, double-click this file again: it continues from the best saved round.
rem Keep the laptop plugged in, on a hard flat surface, and awake. Progress: models\vision\v4_run15\train_log.txt
cd /d "%~dp0"
set AGRIGUARDIAN_V4_OUT=models\vision\v4_run15
set AGRIGUARDIAN_V4_WORKERS=3
set AGRIGUARDIAN_V4_COOLDOWN=120
set AGRIGUARDIAN_V4_STEP_PAUSE=0.2
set PYTHONUTF8=1
if not exist "models\vision\v4_run15" mkdir "models\vision\v4_run15"
if exist "models\vision\v4_run15\agriguardian_v4.pth" (
  ".venv\Scripts\python.exe" scripts\v4\train_v4.py --epochs 15 --resume
) else (
  ".venv\Scripts\python.exe" scripts\v4\train_v4.py --epochs 15
)
echo.
echo Finished. Results: models\vision\v4_run15\evaluation.json. You can close this window.
pause
