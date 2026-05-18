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
$hammerRepo = (Resolve-Path (Join-Path $root "..\..")).Path
$hammerWiki = Join-Path $hammerRepo "wiki"
if (Test-Path (Join-Path $hammerWiki "demo-public-site-copy.md")) {
  $env:REALTIME_SALES_REPO_ROOT = $hammerRepo
  Remove-Item Env:REALTIME_SALES_WIKI_DIR -ErrorAction SilentlyContinue
  Write-Host "Wiki for /api/site_copy: $hammerWiki" -ForegroundColor DarkGray
} else {
  Write-Host "Using wiki from server/.env or auto-detect (not $hammerWiki)" -ForegroundColor DarkYellow
}
py -3 -m pip install -r requirements.txt -q

$envPath = Join-Path (Get-Location) ".env"
$hasKey = $false
if (Test-Path $envPath) {
  foreach ($line in Get-Content $envPath) {
    if ($line -match '^\s*OPENAI_API_KEY=(.+)$' -and $Matches[1].Trim().Length -gt 10) {
      $hasKey = $true
      break
    }
  }
}
if (-not $hasKey -and -not $env:OPENAI_API_KEY) {
  Write-Host ""
  Write-Host "OPENAI_API_KEY is missing — voice will return HTTP 503." -ForegroundColor Red
  Write-Host "Add your key to: $envPath" -ForegroundColor Yellow
  Write-Host "  OPENAI_API_KEY=sk-..." -ForegroundColor DarkGray
  Write-Host ""
}

Write-Host "Starting uvicorn on http://127.0.0.1:8780 ..." -ForegroundColor Green
Write-Host "In another terminal: cd web; npm run dev  ->  http://localhost:5173/" -ForegroundColor DarkGray
py -3 -m uvicorn app:app --host 127.0.0.1 --port 8780 --reload --reload-include .env
