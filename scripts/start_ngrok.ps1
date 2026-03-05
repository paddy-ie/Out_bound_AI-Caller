param(
  [int]$Port = 5000,
  [string]$Path = '/vapi/inbound'
)

# Starts ngrok for local Flask on the given port and prints the public HTTPS URL.
# Requires ngrok installed and on PATH.

function Wait-NgrokUrl {
  param([int]$Tries = 80)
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

$ngrok = Get-Command ngrok -ErrorAction SilentlyContinue
if (-not $ngrok) {
  Write-Error 'ngrok not found on PATH. Install from https://ngrok.com/download and try again.'
  exit 1
}

# Try to start ngrok in the background if nothing is listening on the API yet
$apiUp = $false
try {
  Invoke-RestMethod -Uri 'http://127.0.0.1:4040/api/tunnels' -TimeoutSec 1 | Out-Null
  $apiUp = $true
} catch { $apiUp = $false }

if (-not $apiUp) {
  Write-Host "Starting ngrok for http://localhost:$Port ..." -ForegroundColor Cyan
  Start-Process -WindowStyle Hidden -FilePath $ngrok.Source -ArgumentList @('http', $Port)
}

$public = Wait-NgrokUrl -Tries 120
if (-not $public) {
  Write-Error 'Could not obtain ngrok public URL from http://127.0.0.1:4040. Is ngrok running?'
  exit 2
}

Write-Host "ngrok public URL: $public" -ForegroundColor Green
Write-Host "Suggested webhook: $public$Path" -ForegroundColor Yellow
Write-Host "Health check: $public/" -ForegroundColor Yellow
