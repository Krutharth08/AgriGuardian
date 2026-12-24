@echo off
rem AgriGuardian v4.1: adds the "Crop Diseases" photos (corn, potato, rice, sugarcane, wheat) to v4 and fine-tunes
rem from the current v4 model on this laptop GPU (about 40-60 minutes). The live v4 model is NOT changed:
rem results go to models\vision\v4_1. Licence of the new photos was not checked: do not publish this model.
rem Progress: models\vision\v4_1\train_log.txt   Results: models\vision\v4_1\evaluation.json
cd /d "%~dp0"
set PYTHONUTF8=1
set AGRIGUARDIAN_V4_DATA=datasets\processed\agri_guardian_v4_1
set AGRIGUARDIAN_V4_CACHE=datasets\processed\agri_guardian_v4\cache_288
set AGRIGUARDIAN_V4_OUT=models\vision\v4_1
set AGRIGUARDIAN_V4_WORKERS=3
set AGRIGUARDIAN_V4_COOLDOWN=60
if not exist "models\vision\v4_1" mkdir "models\vision\v4_1"
echo [1/2] Building the v4.1 dataset ...> models\vision\v4_1\run_log.txt
".venv\Scripts\python.exe" scripts\v4\build_v41_dataset.py --extra "..\Downloads\archive (1)\Crop Diseases" >> models\vision\v4_1\run_log.txt 2>&1
if errorlevel 1 (echo BUILD FAILED>> models\vision\v4_1\run_log.txt & goto :end)
echo [2/2] Fine-tuning from v4 on the GPU ...>> models\vision\v4_1\run_log.txt
".venv\Scripts\python.exe" scripts\v4\train_v4.py --init models\vision\v4\agriguardian_v4.pth --epochs 6 --samples-per-epoch 20000 >> models\vision\v4_1\run_log.txt 2>&1
echo EXIT=%ERRORLEVEL%>> models\vision\v4_1\run_log.txt
:end
echo.
echo Finished. Results: models\vision\v4_1\evaluation.json. You can close this window.
pause
