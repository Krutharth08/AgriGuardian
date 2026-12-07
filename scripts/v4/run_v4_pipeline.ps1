# AgriGuardian v4 training pipeline (crop identification + health + condition) on this PC's GPU.
# Started by Train_AgriGuardian_AI.bat. Every step appends to logs\v4_pipeline.log.
# Steps: install the three extra packages into .venv -> download data -> build dataset -> train + evaluate.
# Safe to re-run: downloads resume and finished steps are skipped where possible.
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location -LiteralPath $Root
$Logs = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $Logs | Out-Null
$Log = Join-Path $Logs "v4_pipeline.log"
$Python = Join-Path $Root ".venv\Scripts\python.exe"

function Say([string]$Text) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Text
    Write-Host $line
    Add-Content -LiteralPath $Log -Value $line
}

function Step([string]$Name, [string[]]$Arguments) {
    Say "=== $Name ==="
    & $Python @Arguments 2>&1 | ForEach-Object { $_.ToString() } | Tee-Object -FilePath $Log -Append | Out-Host
    if ($LASTEXITCODE -ne 0) {
        Say "FAILED: $Name (exit $LASTEXITCODE). See $Log"
        Say "PIPELINE STOPPED"
        exit $LASTEXITCODE
    }
    Say "OK: $Name"
}

if (-not (Test-Path -LiteralPath $Python)) {
    Say "Python environment not found at $Python"
    exit 1
}
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
Say "AgriGuardian v4 pipeline started in $Root"
Step "Check GPU" @("-c", "import torch; print('CUDA', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'no GPU')")
Step "Install packages" @("-m", "pip", "install", "--disable-pip-version-check", "open_clip_torch==4.2.2", "huggingface_hub", "pyarrow")
Step "Download training data" @("scripts\v4\fetch_v4.py")
Step "Build dataset" @("scripts\v4\build_v4_dataset.py")
Step "Train and evaluate" @("scripts\v4\train_v4.py")
Say "PIPELINE FINISHED"
