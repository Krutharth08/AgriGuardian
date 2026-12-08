@echo off
setlocal
cd /d "%~dp0"
echo Uploading AgriGuardian v4 training data (about 1.3 GB) to a PRIVATE Hugging Face dataset...
".venv\Scripts\python.exe" -c "import huggingface_hub" 2>nul || ".venv\Scripts\python.exe" -m pip install -q huggingface_hub
".venv\Scripts\python.exe" scripts\hf\upload_training_data.py
if errorlevel 2 (
  echo.
  echo Sign in once: paste a WRITE token from https://huggingface.co/settings/tokens when asked.
  ".venv\Scripts\python.exe" -c "from huggingface_hub import login; login()"
  ".venv\Scripts\python.exe" scripts\hf\upload_training_data.py
)
echo.
pause
