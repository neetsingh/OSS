<#
.SYNOPSIS
    Idempotent developer environment setup for the NTN OSS stack (Windows PowerShell).
.USAGE
    .\scripts\setup-dev.ps1
    .\scripts\setup-dev.ps1 -SkipDeps
#>
param(
    [switch]$SkipDeps
)

$ErrorActionPreference = "Stop"

$RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RootDir

Write-Host "==> Setting up NTN OSS dev environment in $RootDir"

# 1. Check required tools
$PythonCmd = $null
foreach ($candidate in @("python3", "python")) {
    if (Get-Command $candidate -ErrorAction SilentlyContinue) {
        $PythonCmd = $candidate
        break
    }
}
if (-not $PythonCmd) {
    throw "Required tool 'python3' or 'python' not found on PATH."
}
foreach ($cmd in @("docker", "node", "npm")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        throw "Required tool '$cmd' not found on PATH."
    }
}
docker compose version | Out-Null
Write-Host "  [ok] docker, docker compose, node, npm, $PythonCmd found"

# 2. Ensure .env exists (never overwrite)
if (-not (Test-Path ".env")) {
    if (Test-Path ".env.example") {
        Copy-Item ".env.example" ".env"
        Write-Host "  [created] .env from .env.example"
    } else {
        Write-Warning ".env.example not found; create .env manually."
    }
} else {
    Write-Host "  [ok] .env already exists"
}

# 3. Ensure .local-secrets exist (64-char hex, never overwrite)
New-Item -ItemType Directory -Force -Path ".local-secrets" | Out-Null

function Ensure-SecretFile {
    param([string]$Path)
    if (Test-Path $Path -PathType Container) {
        Remove-Item $Path
    }
    if ((-not (Test-Path $Path -PathType Leaf)) -or ((Get-Item $Path).Length -eq 0)) {
        $bytes = New-Object byte[] 32
        [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $hex = ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
        [System.IO.File]::WriteAllText((Join-Path $RootDir $Path), $hex)
        Write-Host "  [created] $Path"
    } else {
        Write-Host "  [ok] $Path already exists"
    }
}

Ensure-SecretFile ".local-secrets\jwt-signing-key"

# 4. Optionally install local dependencies
if (-not $SkipDeps) {
    Write-Host "==> Installing frontend dependencies..."
    npm --prefix frontend install

    if (-not (Test-Path ".venv")) {
        Write-Host "==> Creating Python virtual environment (.venv)..."
        & $PythonCmd -m venv .venv
    }
    $VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
    Write-Host "==> Installing backend Python dependencies in .venv..."
    & $VenvPython -m pip install --upgrade pip | Out-Null
    & $VenvPython -m pip install -e backend debugpy pytest
} else {
    Write-Host "==> Skipping local npm/pip installs (-SkipDeps)"
}

Write-Host @"

==> Dev environment ready!

Next steps:
  1. Start the full stack:
       docker compose up -d --build
  2. Create a local operator account (first time only):
       docker compose exec backend python3 -m backend.core.create_user
  3. (Optional) Start backend services with VS Code Docker debugging:
       docker compose -f docker-compose.yml -f docker-compose.debug.yml up -d backend order-relay order-orchestrator activation_stub inventory-api inventory-reconciliation trace-collector
     Then press F5 in VS Code with "Docker: Debug ALL Backend Services".

URLs:
  Frontend UI:  http://localhost:4200
  Backend API:  http://localhost:8000/docs
  Grafana:      http://localhost:3000
  Prometheus:   http://localhost:9090
"@
