# ==============================================================================
# MAVE 1.0 — Windows One-Click Installer & Launcher (PowerShell)
# ==============================================================================

Write-Host "========================================" -ForegroundColor DarkRed
Write-Host "  MAVE 1.0 — Personal AI Operating System" -ForegroundColor Red
Write-Host "========================================" -ForegroundColor DarkRed

$MaveHome = "$env:USERPROFILE\.mave"
New-Item -ItemType Directory -Force -Path "$MaveHome\bin", "$MaveHome\models", "$MaveHome\data", "$MaveHome\logs" | Out-Null

# 1. Ensure `uv` is installed
if (-not (Get-Command "uv" -ErrorAction SilentlyContinue)) {
    Write-Host "● Installing uv Python manager..." -ForegroundColor Cyan
    irm https://astral.sh/uv/install.ps1 | iex
    $env:Path += ";$env:USERPROFILE\.local\bin;$env:USERPROFILE\.cargo\bin"
}

Write-Host "● Runtime manager verified." -ForegroundColor Green

# 2. Locate Orchestrator
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$OrchestratorDir = Join-Path $ScriptDir "os1-her\services\orchestrator"

if (Test-Path $OrchestratorDir) {
    Write-Host "● Syncing MAVE Python environment..." -ForegroundColor Cyan
    Set-Location $OrchestratorDir
    uv sync
}

# 3. Create Windows Batch Launcher
$BatchFile = Join-Path $MaveHome "bin\mave.cmd"
@"
@echo off
cd /d "$OrchestratorDir"
set MAVE_DATA_DIR=%USERPROFILE%\.mave
uv run uvicorn os1_orchestrator.app:app --host 0.0.0.0 --port 9000
"@ | Out-File -FilePath $BatchFile -Encoding ascii

Write-Host "● Created launcher: $BatchFile" -ForegroundColor Green
Write-Host "● Launching MAVE at http://localhost:9000 ..." -ForegroundColor Green
Start-Process "http://localhost:9000"
& $BatchFile
