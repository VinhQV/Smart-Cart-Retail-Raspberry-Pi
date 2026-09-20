$ErrorActionPreference = "Stop"

$RepoDirectory = Split-Path -Parent $PSScriptRoot
$BackendDirectory = Join-Path $RepoDirectory "backend"
$Python = Join-Path $BackendDirectory ".venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $Python)) {
    throw "Backend virtual environment is missing. Create backend/.venv and install requirements first."
}

Set-Location -LiteralPath $BackendDirectory
& $Python -m uvicorn main:app --host 0.0.0.0 --port 8000

