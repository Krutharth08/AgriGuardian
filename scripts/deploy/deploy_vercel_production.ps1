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

Write-Host "`n[3/7] AI model files: public Hugging Face model repo"
# The Vercel Blob store that used to hold the checkpoints was suspended (free-plan limit), so the app now streams
# them from Hugging Face (AGRIGUARDIAN_MODEL_SOURCE=hf). Only the three checkpoint files are published.
$Py = Join-Path $Root ".venv\Scripts\python.exe"
if (-not (Test-Path $Py)) { throw "Project .venv not found ($Py)." }
& $Py -c "import huggingface_hub" 2>$null
if ($LASTEXITCODE -ne 0) { & $Py -m pip install -q huggingface_hub }

Write-Host "`n[4/7] Upload the AI models (first time ~300 MB; later runs skip unchanged files)"
$hfOut = & $Py (Join-Path $Root "scripts\hf\upload_models.py") 2>&1
$hfExit = $LASTEXITCODE
$hfOut | ForEach-Object { Write-Host "  $_" }
if ($hfExit -eq 2) { throw "Not signed in to Hugging Face. Run .venv\Scripts\hf.exe auth login, then run this again." }
if ($hfExit -ne 0) { throw "Model upload to Hugging Face failed (exit $hfExit)." }
$hfRepo = ($hfOut | Select-String -Pattern "^HF_REPO=(.+)$" | ForEach-Object { $_.Matches[0].Groups[1].Value } | Select-Object -Last 1)
if (-not $hfRepo) { throw "Could not read the Hugging Face repo name from the upload step." }
# Pin every checkpoint's SHA-256 so the app refuses a replaced file on the Hub (security review D-08).
$pins = @()
foreach ($m in @("vision/v2/health_gate/checkpoints/agriguardian_v2_health_gate_best.pth",
                 "vision/v2_1/D/convnext_tiny/best.pth", "vision/v4/agriguardian_v4.pth")) {
    $hash = (Get-FileHash -Algorithm SHA256 (Join-Path $Root ("models\" + ($m -replace "/", "\")))).Hash.ToLower()
    $pins += "$m=$hash"
}
$pinValue = $pins -join ","

Write-Host "`n[5/7] Production settings (non-secret)"
$cfg = Get-Content (Join-Path $Root "frontend\config.js") -Raw
$supabaseUrl = [regex]::Match($cfg, "supabaseUrl:\s*'([^']+)'").Groups[1].Value
$supabaseKey = [regex]::Match($cfg, "supabaseAnonKey:\s*'([^']+)'").Groups[1].Value
if (-not $supabaseUrl -or -not $supabaseKey) { throw "Could not read the Supabase URL/public key from frontend\config.js" }
$config = [ordered]@{
    # Photo storage (AGRIGUARDIAN_STORAGE) is decided in step 6: Supabase Storage when its secret key is set.
    AGRIGUARDIAN_RUNTIME = "vercel"; AGRIGUARDIAN_MODEL_SOURCE = "hf"; SUPABASE_STORAGE_BUCKET = "agriguardian-uploads"
    AGRIGUARDIAN_HF_MODEL_REPO = $hfRepo; AGRIGUARDIAN_HF_MODEL_REPO_TYPE = "model"
    AGRIGUARDIAN_UPLOAD_DIR = "/tmp/agriguardian/uploads/analyses"
    AGRIGUARDIAN_DRONE_UPLOAD_DIR = "/tmp/agriguardian/uploads/drone"
    AGRIGUARDIAN_SOIL_UPLOAD_DIR = "/tmp/agriguardian/uploads/soil"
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

# Farmer photos and drone files: private Supabase Storage bucket "agriguardian-uploads" (free plan, server-only key).
# The Vercel Blob store was suspended, so without this key photos are kept only on the server's temporary disk.
$existing = VcQuiet env ls --environment production
if ($existing -notmatch "SUPABASE_SECRET_KEY") {
    Write-Host "  Photo storage: paste a Supabase SECRET key (starts with sb_secret_)."
    Write-Host "  Supabase dashboard -> project AgriGuardian -> Project Settings -> API Keys -> Secret keys -> + New secret key -> copy."
    Write-Host "  The text you paste is hidden and goes straight to Vercel. Press Enter on an empty line to skip."
    $sec = Read-Host "  SUPABASE_SECRET_KEY" -AsSecureString
    $sk = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    if ($sk) { $sk = $sk.Trim() }
    if ($sk) {
        if ($sk -notmatch "^sb_secret_[A-Za-z0-9_\-]+$" -and $sk -notmatch "^eyJ[^.]+\.[^.]+\.[^.]+$") { throw "That does not look like a Supabase secret key (got $($sk.Length) characters; a real one starts with sb_secret_ and is about 40+ characters). Use the copy icon next to the key, then run this file again. Nothing was saved." }
        Set-TargetEnv "SUPABASE_SECRET_KEY" $sk -Secret
        $existing = "SUPABASE_SECRET_KEY"
    }
    $sk = $null; $sec = $null
} else { Write-Host "  SUPABASE_SECRET_KEY already set" }
if ($existing -match "SUPABASE_SECRET_KEY") { Set-TargetEnv "AGRIGUARDIAN_STORAGE" "supabase"; Write-Host "  photos: private Supabase Storage" }
else { Set-TargetEnv "AGRIGUARDIAN_STORAGE" "local"; Write-Host "  photos: temporary server disk only (no Supabase secret key yet)" }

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
