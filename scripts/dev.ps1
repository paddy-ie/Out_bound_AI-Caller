param(
  [int]$Port = 5000,
  [string]$App = 'inbound.py',
  [string]$WebhookPath = '/vapi/inbound',
  [string]$Python = '' ,
  [switch]$NoBrowser
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-RepoRoot {
  return (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
}

function Wait-HttpOk {
  param([string]$Url, [int]$TimeoutSec = 30)
  $sw = [Diagnostics.Stopwatch]::StartNew()
  while ($sw.Elapsed.TotalSeconds -lt $TimeoutSec) {
    try {
      $resp = Invoke-WebRequest -Uri $Url -TimeoutSec 2 -UseBasicParsing
      if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500) { return $true }
    } catch {}
    Start-Sleep -Milliseconds 300
  }
  return $false
}

function Wait-NgrokUrl {
  param([int]$Tries = 120)
  $api = 'http://127.0.0.1:4040/api/tunnels'
  for ($i = 0; $i -lt $Tries; $i++) {
    try {
      $resp = Invoke-RestMethod -Uri $api -TimeoutSec 2 -ErrorAction Stop
      $https = $resp.tunnels | Where-Object { $_.proto -eq 'https' } | Select-Object -First 1
      if ($https -and $https.public_url) { return $https.public_url }
    } catch {}
    Start-Sleep -Milliseconds 250
  }
  return $null
}

$root = Get-RepoRoot
$appPath = Join-Path $root $App
if (-not (Test-Path $appPath)) {
  Write-Error "App not found: $appPath"
  exit 1
}

if (-not $Python) {
  $venvPy = Join-Path $root '.venv/ Scripts/python.exe'.Replace(' ', '')
  if (Test-Path $venvPy) { $Python = $venvPy } else { $Python = 'python' }
}

$ngrok = Get-Command ngrok -ErrorAction SilentlyContinue
if (-not $ngrok) {
  Write-Error 'ngrok not found on PATH. Install from https://ngrok.com/download and try again.'
  exit 1
}

Write-Host "Starting Flask app: $appPath on :$Port" -ForegroundColor Cyan
$flaskProc = Start-Process -FilePath $Python -ArgumentList @($appPath) -PassThru -WorkingDirectory $root

$ready = Wait-HttpOk -Url "http://127.0.0.1:$Port/" -TimeoutSec 30
if (-not $ready) {
  Write-Warning "Flask health check did not respond yet; continuing."
}

Write-Host "Starting ngrok on :$Port ..." -ForegroundColor Cyan
$ngrokProc = Start-Process -FilePath $ngrok.Source -ArgumentList @('http', $Port) -PassThru -WorkingDirectory $root

$public = Wait-NgrokUrl -Tries 200
if (-not $public) {
  Write-Warning 'Could not obtain ngrok public URL from http://127.0.0.1:4040. Opening inspector anyway.'
} else {
  $webhook = "$public$WebhookPath"
  Write-Host "ngrok public URL: $public" -ForegroundColor Green
  Write-Host "Suggested webhook: $webhook" -ForegroundColor Yellow
  Write-Host "Health: $public/" -ForegroundColor Yellow
}

if (-not $NoBrowser) {
  try { Start-Process 'http://127.0.0.1:4040' } catch {}
  if ($public) {
    try { Start-Process $public } catch {}
  }
}

Write-Host "\nRunning. To stop:" -ForegroundColor Cyan
Write-Host "  Stop-Process -Id $($flaskProc.Id)  # python app" -ForegroundColor DarkGray
Write-Host "  Stop-Process -Id $($ngrokProc.Id)  # ngrok" -ForegroundColor DarkGray

