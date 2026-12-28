$ErrorActionPreference = "Stop"

if (-not (Test-Path ".venv")) {
    Write-Host "Creating Python virtual environment..." -ForegroundColor Cyan
    py -m venv .venv
}

Write-Host "Activating .venv..." -ForegroundColor Cyan
& ".\.venv\Scripts\Activate.ps1"

Write-Host "Installing dependencies..." -ForegroundColor Cyan
py -m pip install -r requirements.txt

Write-Host "Running syntax check..." -ForegroundColor Cyan
py -m py_compile app\audit.py app\rules_gate.py app\main.py

Write-Host "Starting KhataGuard RP-1 (SANDBOX — No live money movement)..." -ForegroundColor Green
py -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
