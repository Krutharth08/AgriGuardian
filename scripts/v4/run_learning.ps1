# AgriGuardian learning loop: export expert-reviewed, consented feedback -> retrain -> promote only if better ->
# redeploy. Started by Learn_From_Feedback.bat (by hand, or weekly once Schedule_Weekly_Learning.bat is run).
# Credentials: the live database URL and the Blob token are pulled from Vercel into THIS process only (the
# temporary file is deleted at once and nothing is printed). Log: logs\learning.log
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location -LiteralPath $Root
$Logs = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $Logs | Out-Null
$Log = Join-Path $Logs "learning.log"
$Python = Join-Path $Root ".venv\Scripts\python.exe"
function Say([string]$Text) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Text
    Write-Host $line
    Add-Content -LiteralPath $Log -Value $line
}

$VcJs = Join-Path $env:LOCALAPPDATA "AgriGuardianTools\vercel-68.6.0\node_modules\vercel\dist\vc.js"
if (-not (Test-Path $VcJs)) { Say "Vercel CLI not installed yet: run Deploy_Vercel_Preview.bat once first."; exit 1 }
if (-not (Test-Path (Join-Path $Root "models\vision\v4\agriguardian_v4.pth"))) { Say "No v4 model yet: run Train_AgriGuardian_AI.bat first."; exit 1 }

Say "Learning run started"
$pull = Join-Path $env:TEMP ("ag_learn_" + [guid]::NewGuid().ToString("N") + ".env")
& node $VcJs env pull $pull --environment preview --yes 2>&1 | Out-Null
$wanted = "DATABASE_URL", "BLOB_READ_WRITE_TOKEN", "AGRIGUARDIAN_STORAGE", "AGRIGUARDIAN_UPLOAD_DIR", "AGRIGUARDIAN_DRONE_UPLOAD_DIR"
$found = @{}
if (Test-Path $pull) {
    foreach ($line in Get-Content $pull) {
        if ($line -match '^([A-Z_]+)="?(.*?)"?$' -and $wanted -contains $Matches[1]) { $found[$Matches[1]] = $Matches[2] }
    }
    Remove-Item -Force $pull -ErrorAction SilentlyContinue
}
foreach ($name in $wanted) {
    if (-not $found.ContainsKey($name)) { Say "Could not read $name from Vercel (env pull). Nothing was changed."; exit 1 }
    Set-Item -Path "Env:$name" -Value $found[$name]
}
$found = $null
$env:PYTHONUTF8 = "1"

Say "Exporting reviewed feedback"
$export = & $Python "scripts\v4\export_feedback_v4.py" 2>&1 | ForEach-Object { $_.ToString() } | Tee-Object -FilePath $Log -Append
if ($LASTEXITCODE -ne 0) { Say "Export failed"; exit 1 }
$dir = ($export | Select-String -Pattern "^EXPORT_DIR=(.+)$" | Select-Object -Last 1).Matches.Groups[1].Value
# The database URL and Blob token are not needed for training: remove them before the long step.
Remove-Item Env:DATABASE_URL, Env:BLOB_READ_WRITE_TOKEN -ErrorAction SilentlyContinue

Say "Retraining and checking"
$result = & $Python "scripts\v4\learn_from_feedback.py" --export-dir $dir 2>&1 | ForEach-Object { $_.ToString() } | Tee-Object -FilePath $Log -Append
if ($result -contains "PROMOTED") {
    Say "New model promoted: redeploying the preview"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Root "scripts\deploy\deploy_vercel_preview.ps1") 2>&1 |
        ForEach-Object { $_.ToString() } | Tee-Object -FilePath $Log -Append | Out-Host
} else {
    Say "Model unchanged (see models\vision\v4\learning_report.json)"
}
Say "Learning run finished"
