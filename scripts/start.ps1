# Start everything for a demo session (run from the project root in PowerShell):
#   powershell -ExecutionPolicy Bypass -File scripts\start.ps1
# Assumes the one-time setup in docs/setup-guide.md has been done.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Test-DockerEngine {
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        docker info *> $null
        return ($LASTEXITCODE -eq 0)
    } finally {
        $ErrorActionPreference = $previousPreference
    }
}

function Get-MySqlHealthStatus {
    $previousPreference = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $status = docker inspect -f "{{.State.Health.Status}}" pds-mysql 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        return ($status -join "").Trim()
    } finally {
        $ErrorActionPreference = $previousPreference
    }
}

function Test-HttpEndpoint {
    param([string]$Uri)
    try {
        $response = Invoke-WebRequest -Uri $Uri -TimeoutSec 2 -UseBasicParsing
        return ($response.StatusCode -eq 200)
    } catch {
        return $false
    }
}

Write-Host "1/5 Docker Desktop..."
if (-not (Test-DockerEngine)) {
    $dockerDesktop = Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\Docker Desktop.exe"
    if (-not (Test-Path $dockerDesktop)) {
        throw "Docker Desktop was not found. Install and start Docker Desktop, then rerun this script."
    }
    Start-Process $dockerDesktop
    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep 5
        if (Test-DockerEngine) { break }
    }
}
if (-not (Test-DockerEngine)) {
    throw "Docker is not running."
}

Write-Host "2/5 MySQL..."
docker compose up -d mysql | Out-Null
$mysqlHealthy = $false
for ($i = 0; $i -lt 30; $i++) {
    if ((Get-MySqlHealthStatus) -eq "healthy") {
        $mysqlHealthy = $true
        break
    }
    Start-Sleep 2
}
if (-not $mysqlHealthy) {
    throw "MySQL did not become healthy. Check Docker Desktop and the MySQL container logs."
}

Write-Host "3/5 Fabric containers (start any that are stopped)..."
$stopped = docker ps -a --filter "status=exited" --format "{{.Names}}" | Where-Object { $_ -match "peer0|orderer|ca_org|ca_orderer|^dev-peer" }
if ($stopped) { docker start $stopped | Out-Null; Start-Sleep 8 }

Write-Host "4/5 Fabric gateway (new window)..."
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\fabric-gateway'; npm start"

Write-Host "5/5 Flask web app (new window)..."
Start-Process powershell -ArgumentList "-NoExit", "-Command", "cd '$root\backend'; .\.venv\Scripts\python wsgi.py"

Write-Host "Waiting for Flask and the Fabric gateway..."
$servicesReady = $false
for ($i = 0; $i -lt 30; $i++) {
    if ((Test-HttpEndpoint "http://127.0.0.1:5000/login") -and (Test-HttpEndpoint "http://127.0.0.1:3001/health")) {
        $servicesReady = $true
        break
    }
    Start-Sleep 2
}
if (-not $servicesReady) {
    throw "The Flask app or Fabric gateway did not become ready. Check the two service windows."
}

& "$root\backend\.venv\Scripts\python" "$root\scripts\health_check.py"
if ($LASTEXITCODE -ne 0) {
    throw "The stack health check failed. Review the output above."
}
Write-Host "`nOpen http://localhost:5000  (log in with a seeded user; password is SEED_PASSWORD in .env)"
