# REAL-mode launcher for local work: DEMO_MODE off, self-declared (unverified) identity, SMS settings from your .env.
# It sets only the variables below, for this PowerShell session only, and puts them back afterwards. It never reads or writes .env itself
# (the app loads it). It runs check_readiness first and starts the server only if nothing blocking is missing.
# Usage:  .\dev-real.ps1            (add -NoServer to run the checks without stopping port 8000 or starting the server)
param([switch]$NoServer)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { throw "No .venv found. Create it first: python -m venv .venv; .\.venv\Scripts\pip install -r requirements.txt" }

# Set: the real-mode switches. Cleared: anything dev-demo.ps1 may have left in this session, so .env decides again.
$set = [ordered]@{
    DJANGO_DEBUG = "1"; DEMO_MODE = "0"; IDENTITY_BACKEND = "none"; ALLOW_UNVERIFIED_IDENTITY = "1"
    DJANGO_ALLOWED_HOSTS = "localhost,127.0.0.1"    # local run only; .env keeps its own value for deployment
    VIRTUAL_ENV = (Join-Path $PSScriptRoot ".venv"); PATH = ((Join-Path $PSScriptRoot ".venv\Scripts") + ";" + $env:PATH)
}
$clear = "SMS_BACKEND", "SHOW_DEV_OTP", "SQLITE_PATH", "DB_ENGINE", "PRIVATE_STORAGE_ROOT"
# What a person can do nothing about from this window (data and services still to come) does not stop the server; it is listed instead.
$limits = "sms", "catalog", "merit_depth", "chance_model", "gazette"

$saved = @{}
foreach ($k in @($set.Keys) + $clear) { $saved[$k] = [Environment]::GetEnvironmentVariable($k, "Process") }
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

try {
    foreach ($k in $set.Keys) { [Environment]::SetEnvironmentVariable($k, $set[$k], "Process") }
    foreach ($k in $clear) { [Environment]::SetEnvironmentVariable($k, $null, "Process") }

    Step "Checking that demo mode is off"
    $mode = Probe "settings.DEMO_MODE"
    if ($null -eq $mode) { throw "The app could not start with these settings (see the error above, usually a missing or placeholder value in .env)." }
    if ($mode -ne "False") { throw "DEMO_MODE is on in real mode. Refusing to continue." }
    Write-Host "DEMO_MODE=off, self-declared identity, SMS as set in .env (this session only)"

    Step "check_readiness"
    $ErrorActionPreference = "Continue"   # check_readiness writes its verdict to stderr when something is missing; that is not a script error
    $report = & $py manage.py check_readiness 2>$null
    $ErrorActionPreference = "Stop"
    $report | ForEach-Object { Write-Host $_ }
    $missing = @($report | ForEach-Object { if ($_ -match '^\[MISSING\]\s+(\S+)') { $Matches[1] } })
    $blocking = @($missing | Where-Object { $limits -notcontains $_ })
    $notYet = @($missing | Where-Object { $limits -contains $_ })

    if ($blocking.Count) {
        Write-Host "`nNOT STARTING. Fix these first: $($blocking -join ', ')" -ForegroundColor Red
        if ($blocking -contains "migrations") { Write-Host "  Run: .\.venv\Scripts\python.exe manage.py migrate" -ForegroundColor Red }
        Write-Host "  What each one means: docs\env_values.md" -ForegroundColor Red
        exit 1
    }
    if ($notYet.Count) { Write-Host "`nStarting anyway. Still missing (students will see a 'not ready' notice): $($notYet -join ', ')" -ForegroundColor Yellow }
    else { Write-Host "`nNothing missing." -ForegroundColor Green }

    if ($NoServer) { Write-Host "`n-NoServer: not starting the server."; return }

    Step "Stopping anything listening on port 8000"
    $conns = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
    foreach ($id in ($conns | Select-Object -ExpandProperty OwningProcess -Unique)) { Write-Host "stopping process $id"; Stop-Process -Id $id -Force }
    if ($conns) { Start-Sleep -Seconds 1 }

    Step "Starting the server at http://127.0.0.1:8000/  (Ctrl+C to stop)"
    & $py manage.py runserver 127.0.0.1:8000
}
finally {
    foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k], "Process") }
}
