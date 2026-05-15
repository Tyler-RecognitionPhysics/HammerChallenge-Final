param(
  [switch] $Build
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root

Write-Host "=== Hammer Realtime sales demo ===" -ForegroundColor Cyan
Write-Host "1) Set OPENAI_API_KEY in this shell if you have not already."
Write-Host "2) This script starts the API on :8780 (matches Vite proxy). In another terminal run:"
Write-Host "   cd web; npm install; npm run dev"
Write-Host ""

if ($Build) {
  Set-Location (Join-Path $root "web")
  npm install
  npm run build
  Set-Location $root
}

Set-Location (Join-Path $root "server")
py -3 -m pip install -r requirements.txt -q
Write-Host "Starting uvicorn on http://127.0.0.1:8780 ..." -ForegroundColor Green
py -3 -m uvicorn app:app --host 127.0.0.1 --port 8780 --reload --reload-include .env
