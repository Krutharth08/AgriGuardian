# Deploy AgriGuardian to Vercel PRODUCTION (the fixed address). See docs/deploy/VERCEL.md.
# Run from the repository root via Deploy_Vercel_Production.bat. Safe to re-run: every step is idempotent.
# Secrets: the database URL is typed by you into a hidden prompt and piped straight to Vercel;
# the cron secret is generated here and piped to Vercel. Neither is printed or written to disk.
# "Continue": the Vercel CLI writes normal progress to stderr, which PowerShell 5.1 would treat as a
# terminating error under "Stop". Failures are detected from exit codes instead.
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $Root
$LogDir = Join-Path $Root "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

if (-not (Get-Command node -ErrorAction SilentlyContinue)) { throw "Node.js is not installed. Install Node.js 22+ from nodejs.org and run again." }
# The Vercel CLI is installed once into a private tools folder and run through node.exe directly.
# (Calling it through the npx PowerShell shim dropped the sub-command, so every call became a deploy.)
$ToolDir = Join-Path $env:LOCALAPPDATA "AgriGuardianTools\vercel-68.6.0"
$VcJs = Join-Path $ToolDir "node_modules\vercel\dist\vc.js"
if (-not (Test-Path $VcJs)) {
    Write-Host "Installing the Vercel CLI 68.6.0 into $ToolDir ..."
    New-Item -ItemType Directory -Force -Path $ToolDir | Out-Null
    & npm.cmd install --prefix $ToolDir vercel@68.6.0 --no-audit --no-fund --loglevel=error
    if (-not (Test-Path $VcJs)) { throw "Vercel CLI install failed." }
}
# Error messages name only the first two words of the command, so a token passed as an argument is never echoed.
function Vc { & node $VcJs @args; if ($LASTEXITCODE -ne 0) { throw "vercel $(($args | Select-Object -First 2) -join ' ') failed (exit $LASTEXITCODE)" } }
function VcQuiet { & node $VcJs @args 2>&1 | Out-String }
function Set-TargetEnv([string]$Name, [string]$Value, [switch]$Secret) {
    $type = if ($Secret) { "--sensitive" } else { "--no-sensitive" }
    $Value | & node $VcJs env add $Name --environment production $type --force --yes | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "Could not set $Name" }
    Write-Host "  set $Name"
}


Write-Host "`n[1/7] Vercel sign-in"
$null = & node $VcJs whoami 2>&1
if ($LASTEXITCODE -ne 0) {
    Write-Host "  A browser window will open: sign in to Vercel as krutharth33@gmail.com, then come back here."
    Vc login
} else { Write-Host "  already signed in" }

Write-Host "`n[2/7] Link this folder to the Vercel project 'agriguardian'"
if (-not (Test-Path (Join-Path $Root ".vercel\project.json"))) { Vc link --yes --project agriguardian }
else { Write-Host "  already linked" }

Write-Host "`n[3/7] Private Blob store (Mumbai) for uploads and model files"
$stores = VcQuiet blob list-stores
if ($stores -notmatch "agriguardian-files") {
    Vc blob create-store agriguardian-files --access private --region bom1 --yes --environment preview --environment production
} else { Write-Host "  store already exists" }

Write-Host "`n[4/7] Upload the AI models in use (160-330 MB; may take a few minutes)"
$models = @(
    "models/vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth",
    "models/vision/v2_1/D/convnext_tiny/best.pth"
)
# AgriGuardian v4 is uploaded when it exists; the app only switches on the heads its evaluation.json released.
$v4 = "models/vision/v4/agriguardian_v4.pth"
if (Test-Path (Join-Path $Root ($v4 -replace "/", "\"))) { $models += $v4 }
# Blob uploads use the store's read-write token, which Vercel added to the project when the store was
# connected. It is pulled into this process only (temporary file, deleted at once; never printed).
Remove-Item Env:VERCEL_OIDC_TOKEN, Env:BLOB_STORE_ID -ErrorAction SilentlyContinue
$pull = Join-Path $env:TEMP ("ag_vc_env_" + [guid]::NewGuid().ToString("N") + ".env")
& node $VcJs env pull $pull --environment production --yes 2>&1 | Out-Null
$rw = $null
if (Test-Path $pull) {
    foreach ($line in Get-Content $pull) { if ($line -match '^BLOB_READ_WRITE_TOKEN="?([^"]*)"?$') { $rw = $Matches[1] } }
    Remove-Item -Force $pull -ErrorAction SilentlyContinue
}
if (-not $rw) { throw "Could not get the Blob store token from Vercel (env pull)." }
foreach ($m in $models) {
    $local = Join-Path $Root ($m -replace "/", "\")
    if (-not (Test-Path $local)) { throw "Model file missing: $local" }
    Vc blob put $local --pathname $m --access private --force --rw-token $rw
}
$rw = $null
if ($models -contains $v4) {
    # Pin the v4 checkpoint's SHA-256 so the app refuses a replaced Blob object (security review D-08).
    $hash = (Get-FileHash -Algorithm SHA256 (Join-Path $Root ($v4 -replace "/", "\"))).Hash.ToLower()
    $pinValue = "vision/v4/agriguardian_v4.pth=$hash"
}

Write-Host "`n[5/7] Production settings (non-secret)"
$cfg = Get-Content (Join-Path $Root "frontend\config.js") -Raw
$supabaseUrl = [regex]::Match($cfg, "supabaseUrl:\s*'([^']+)'").Groups[1].Value
$supabaseKey = [regex]::Match($cfg, "supabaseAnonKey:\s*'([^']+)'").Groups[1].Value
if (-not $supabaseUrl -or -not $supabaseKey) { throw "Could not read the Supabase URL/public key from frontend\config.js" }
$config = [ordered]@{
    AGRIGUARDIAN_RUNTIME = "vercel"; AGRIGUARDIAN_STORAGE = "blob"; AGRIGUARDIAN_MODEL_SOURCE = "blob"
    AGRIGUARDIAN_UPLOAD_DIR = "/tmp/agriguardian/uploads/analyses"
    AGRIGUARDIAN_DRONE_UPLOAD_DIR = "/tmp/agriguardian/uploads/drone"
    AGRIGUARDIAN_MODEL_CACHE_DIR = "/tmp/agriguardian/models"
    AGRIGUARDIAN_WEATHER_MAX_PASS_SECONDS = "240"
    SUPABASE_URL = $supabaseUrl; SUPABASE_ANON_KEY = $supabaseKey
    VERCEL_SUPPORT_LARGE_FUNCTIONS = "1"
}
if ($pinValue) { $config["AGRIGUARDIAN_MODEL_SHA256"] = $pinValue }
foreach ($k in $config.Keys) { Set-TargetEnv $k $config[$k] }

Write-Host "`n[6/7] Secrets"
$existing = VcQuiet env ls --environment production
if ($existing -notmatch "CRON_SECRET") {
    $bytes = New-Object byte[] 32; [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $cron = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
    Set-TargetEnv "CRON_SECRET" $cron -Secret
    $cron = $null
} else { Write-Host "  CRON_SECRET already set" }
if ($existing -notmatch "DATABASE_URL") {
    Write-Host "  Paste your Supabase *Transaction pooler* connection string (port 6543, password filled in)."
    Write-Host "  Supabase dashboard -> your project -> Connect -> Connection String -> Method: Transaction pooler."
    Write-Host "  The text you paste is hidden and goes straight to Vercel."
    $sec = Read-Host "  DATABASE_URL" -AsSecureString
    $db = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    if ($db -notmatch "^postgres(ql)?://.+:6543/") { throw "That does not look like the Transaction pooler URL (postgresql://...:6543/postgres). Nothing was saved." }
    Set-TargetEnv "DATABASE_URL" $db -Secret
    $db = $null
} else { Write-Host "  DATABASE_URL already set (change it in the Vercel dashboard if needed)" }

Write-Host "`n[7/7] Build and deploy PRODUCTION (5-15 minutes)"
# Deploy from a clean copy WITHOUT the .git folder: on the Hobby plan Vercel blocks deployments whose
# git commit author is not the account owner (this repo's commits use a placeholder email).
$Stage = Join-Path $env:TEMP "agriguardian_vercel_deploy"
& robocopy $Root $Stage /MIR /NFL /NDL /NJH /NJS /NP /XD .git .venv venv datasets uploads logs node_modules __pycache__ .pytest_cache training notebooks /XF *.pth *.pt *.onnx *.safetensors .env .env.* | Out-Null
if ($LASTEXITCODE -ge 8) { throw "Could not prepare the deploy copy (robocopy exit $LASTEXITCODE)" }
$out = & node $VcJs deploy --prod --yes --cwd $Stage 2>&1 | Tee-Object -FilePath (Join-Path $LogDir "vercel_deploy.log")
$deployExit = $LASTEXITCODE
# The staged copy is only needed for the upload; do not leave a second copy of the source in %TEMP%.
Remove-Item -Recurse -Force $Stage -ErrorAction SilentlyContinue
if ($deployExit -ne 0) { throw "Deploy failed. See logs\vercel_deploy.log" }
$url = ($out | Select-String -Pattern "https://[a-z0-9.-]+\.vercel\.app" -AllMatches | ForEach-Object { $_.Matches.Value } | Select-Object -Last 1)
if ($url) {
    Set-Content -Path (Join-Path $LogDir "vercel_production_url.txt") -Value $url
    Write-Host "`nProduction deployed: $url"
    Write-Host "Fixed address: https://agriguardian-two.vercel.app"
    Write-Host "If Google sign-in fails there: Supabase -> Authentication -> URL Configuration -> Site URL / Redirect URLs, add  https://agriguardian-two.vercel.app/**"
    Start-Process "https://agriguardian-two.vercel.app"
} else { Write-Host "Deployed; see logs\vercel_deploy.log for the URL." }
