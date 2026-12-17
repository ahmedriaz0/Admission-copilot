# DEMO launcher: simulated identity, codes shown on screen, placeholder universities, synthetic chance model.
# Everything it sets lives in this PowerShell session only and is put back when the server stops. It never reads or writes .env.
# Usage:  .\dev-demo.ps1            (add -NoServer to do every step except stopping port 8000 and starting the server)
param([switch]$NoServer)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "No .venv found. Create it first: python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt" }

# Activate the virtual environment for this session (without needing Activate.ps1, so no execution-policy problems).
$saved = @{}
$demoEnv = [ordered]@{
    DJANGO_DEBUG = "1"; DEMO_MODE = "1"; SMS_BACKEND = "console"; IDENTITY_BACKEND = "mock"; ALLOW_UNVERIFIED_IDENTITY = "1"; SHOW_DEV_OTP = "1"
    DJANGO_ALLOWED_HOSTS = "localhost,127.0.0.1"
    DB_ENGINE = "sqlite"; SQLITE_PATH = (Join-Path $PSScriptRoot "db.demo.sqlite3")   # a separate demo database: never your real one
    PRIVATE_STORAGE_ROOT = (Join-Path $PSScriptRoot "private_storage\demo")           # git-ignored, separate from real cards
    VIRTUAL_ENV = (Join-Path $PSScriptRoot ".venv"); PATH = ((Join-Path $PSScriptRoot ".venv\Scripts") + ";" + $env:PATH)
}
foreach ($k in $demoEnv.Keys) { $saved[$k] = [Environment]::GetEnvironmentVariable($k, "Process") }

# Asks the app itself what it would run with (a line starting with RESULT; other output such as import notices is ignored).
function Probe($expr) {
    $code = "import os; os.environ.setdefault('DJANGO_SETTINGS_MODULE','config.settings'); from django.conf import settings; print('RESULT', $expr)"
    $out = @($code | & $py -)
    if ($LASTEXITCODE -ne 0) { return $null }
    $line = $out | Where-Object { $_ -like "RESULT *" } | Select-Object -First 1
    if (-not $line) { return $null }
    return $line.Substring(7).Trim()
}
function Step($text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Run($what, [scriptblock]$cmd) { & $cmd; if ($LASTEXITCODE -ne 0) { throw "$what failed (exit code $LASTEXITCODE). Stopping." } }

try {
    foreach ($k in $demoEnv.Keys) { [Environment]::SetEnvironmentVariable($k, $demoEnv[$k], "Process") }

    Step "Checking that demo mode is really on"
    $demo = Probe "settings.DEMO_MODE, settings.IDENTITY_BACKEND, settings.SMS_BACKEND"
    if ($LASTEXITCODE -ne 0 -or $demo -ne "True mock console") { throw "Demo mode would not be on (settings say: '$demo'). Refusing to continue." }
    Write-Host "DEMO_MODE=on, identity=mock, SMS=console (this session only)"

    Step "migrate (demo database)";                Run "migrate" { & $py manage.py migrate }
    Step "seed_demo (placeholder universities)";   Run "seed_demo" { & $py manage.py seed_demo }
    Step "train_chance_model --synthetic";         Run "train_chance_model" { & $py manage.py train_chance_model --synthetic }
    Step "check_readiness (the strict MISSING lines for demo_mode, identity and sms are expected in a demo: they are simulations)"
    $ErrorActionPreference = "Continue"   # a failing check writes to stderr; we read the exit code instead
    & $py manage.py check_readiness       # in demo mode it judges by what a demo needs; it still fails if the demo data is not there
    $code = $LASTEXITCODE
    $ErrorActionPreference = "Stop"
    if ($code -ne 0) { throw "The demo is not ready (see above)." }

    Write-Host ""
    Write-Host "############################################################" -ForegroundColor Yellow
    Write-Host "#  DEMO MODE: placeholder universities and made-up numbers  #" -ForegroundColor Yellow
    Write-Host "#  Simulated identity, codes shown on screen. NOT real data. #" -ForegroundColor Yellow
    Write-Host "#  Do not give this to students.                            #" -ForegroundColor Yellow
    Write-Host "############################################################" -ForegroundColor Yellow

    if ($NoServer) { Write-Host "`n-NoServer: everything is ready; not starting the server."; return }

    Step "Stopping anything listening on port 8000"
    $conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
    foreach ($id in ($conns | Select-Object -ExpandProperty OwningProcess -Unique)) { Write-Host "stopping process $id"; Stop-Process -Id $id -Force }
    if ($conns) { Start-Sleep -Seconds 1 }

    Step "Starting the demo server at http://127.0.0.1:8000/  (Ctrl+C to stop)"
    & $py manage.py runserver 127.0.0.1:8000
}
finally {
    foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k], "Process") }   # leave the session as we found it
}
