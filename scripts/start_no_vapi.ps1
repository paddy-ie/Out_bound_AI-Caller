param(
    [string]$ListenHost = "0.0.0.0",
    [int]$ListenPort = 8000
)

$ErrorActionPreference = "Stop"

$scriptRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Resolve-Path (Join-Path $scriptRoot "..")
$activatePath = Join-Path $projectRoot ".venv\Scripts\Activate.ps1"

if (-not (Test-Path $activatePath)) {
    throw "Virtual environment not found at $activatePath. Run 'python -m venv .venv' first."
}

. $activatePath

$uvicornArgs = @(
    "goldfish_ai_dialer.app:app",
    "--host", $ListenHost,
    "--port", $ListenPort
)

Write-Host "Starting Goldfish AI dialer on $ListenHost`:$ListenPort..."
uvicorn @uvicornArgs
