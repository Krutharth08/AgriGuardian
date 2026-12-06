# Start AgriGuardian for local testing: API, job worker, drone worker and frontend, each in its own window.
# Usage (from the repository root):  powershell -ExecutionPolicy Bypass -File scripts\start_local.ps1
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Python)) { throw "Project virtual environment not found at $Python. See docs\SETUP.md." }

# Stop an earlier AgriGuardian run, so the new code is the one serving. Only Python processes
# whose command line is one of THIS project's servers/workers are stopped (a venv python.exe
# starts a child interpreter, so both are matched by command line, not by path).
Write-Host "Stopping any earlier AgriGuardian API, workers and website..."
Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object {
    $_.CommandLine -and (
        $_.CommandLine -match "backend\.app\.main:app" -or
        $_.CommandLine -match "scripts[\\/]workers[\\/]run_job_worker\.py" -or
        $_.CommandLine -match "scripts[\\/]drone[\\/]run_drone_worker\.py" -or
        $_.CommandLine -match "http\.server 4173"
    )
} | ForEach-Object {
    Write-Host "  stopping PID $($_.ProcessId)"
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}
Start-Sleep -Seconds 2

Write-Host "Installing/updating Python packages from requirements.txt (skips what is already installed)..."
& $Python -m pip install --disable-pip-version-check -q -r (Join-Path $Root "requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "Package install failed. See the pip output above." }

Write-Host "Applying database migrations (adds only; never drops data)..."
& $Python -m alembic upgrade head
if ($LASTEXITCODE -ne 0) { throw "Migration failed. Check that PostgreSQL is running and the POSTGRES_* settings in .env." }

Write-Host "Running pre-flight checks..."
& $Python (Join-Path $Root "scripts\preflight.py")
if ($LASTEXITCODE -ne 0) { throw "Pre-flight checks failed. Fix the items marked FAIL, then run this script again." }

# Paths are put inside single-quoted PowerShell strings below; double any apostrophe
# (e.g. "C:\Users\Krutharth's PC") so the quoting stays intact.
$QRoot = $Root -replace "'", "''"
$QPython = $Python -replace "'", "''"

# Each window's output is also written to logs\<name>.log so problems can be read afterwards.
$LogDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Start-Window([string]$Title, [string]$Command) {
    $LogFile = (Join-Path $LogDir (($Title -replace "[^A-Za-z0-9]+", "_") + ".log")) -replace "'", "''"
    Start-Process powershell -WorkingDirectory $Root -ArgumentList @(
        "-NoExit", "-Command", "`$Host.UI.RawUI.WindowTitle = '$Title'; `$env:PYTHONPATH = '$QRoot'; `$env:PYTHONUNBUFFERED = '1'; & '$QPython' $Command 2>&1 | Tee-Object -FilePath '$LogFile'"
    )
}

Start-Window "AgriGuardian API" "-m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000"
Start-Window "AgriGuardian worker" "scripts\workers\run_job_worker.py"
Start-Window "AgriGuardian drone worker" "scripts\drone\run_drone_worker.py"
Start-Window "AgriGuardian frontend" "-m http.server 4173 --bind 127.0.0.1 --directory frontend"

Write-Host "Waiting for the API to load the models..."
$ready = $false
for ($i = 0; $i -lt 90; $i++) {
    try {
        $response = Invoke-WebRequest -Uri "http://127.0.0.1:8000/api/v1/health/ready" -UseBasicParsing -TimeoutSec 3
        if ($response.StatusCode -eq 200) { $ready = $true; break }
    } catch { Start-Sleep -Seconds 2 }
}
if ($ready) { Write-Host "API ready." } else { Write-Warning "API not ready yet; check the 'AgriGuardian API' window." }
Start-Process "http://127.0.0.1:4173/"
Write-Host "Opened http://127.0.0.1:4173/ . Close the four windows to stop everything."
