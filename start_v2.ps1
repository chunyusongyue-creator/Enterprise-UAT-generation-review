# Bank AI UAT V2 - Windows local launcher
# Reuses the existing .venv and only starts the processes this script creates.
# It never terminates unrelated Python/Node processes.
[CmdletBinding()]
param(
    [int]$Port = 8765,
    [switch]$Dev,
    [switch]$NoBrowser,
    [switch]$Install,
    [switch]$ForceBuild,
    [switch]$WithStreamlit
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

function Write-Step([string]$Message) { Write-Host "[V2] $Message" -ForegroundColor Cyan }
function Write-Warn([string]$Message) { Write-Host "[V2] WARN: $Message" -ForegroundColor Yellow }
function Fail([string]$Message) { Write-Host "[V2] ERROR: $Message" -ForegroundColor Red; exit 1 }

Write-Step "Project: $Root"

# ---------------------------------------------------------------- Python
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $VenvPython) {
    $Python = $VenvPython
    Write-Step "Using existing virtual environment: .venv"
} else {
    $Python = "python"
    Write-Warn "No .venv found; falling back to 'python' on PATH."
}
& $Python -c "import sys; print(sys.version.split()[0])"
if ($LASTEXITCODE -ne 0) { Fail "Python is not available." }

if ($Install) {
    Write-Step "Installing V2 web dependencies into the existing environment..."
    & $Python -m pip install --disable-pip-version-check -r (Join-Path $Root "requirements_v2.txt")
    if ($LASTEXITCODE -ne 0) { Fail "Dependency installation failed." }
}

& $Python -c "import fastapi, uvicorn, multipart" 2>$null
if ($LASTEXITCODE -ne 0) {
    Fail "FastAPI dependencies are missing. Run: .\start_v2.ps1 -Install"
}

$AiMain = Join-Path $Root "ai_main.py"
if (-not (Test-Path $AiMain)) { Fail "ai_main.py not found; this is not the project root." }

# ---------------------------------------------------------------- Node / frontend
$Node = Get-Command node -ErrorAction SilentlyContinue
$Npm = Get-Command npm -ErrorAction SilentlyContinue
$FrontendDir = Join-Path $Root "frontend"
$DistIndex = Join-Path $FrontendDir "dist\index.html"

function Build-Frontend {
    if (-not $Npm) { Fail "Node.js/npm is required to build the frontend. Install Node 18+ and retry." }
    Push-Location $FrontendDir
    try {
        if (-not (Test-Path (Join-Path $FrontendDir "node_modules"))) {
            Write-Step "Installing frontend dependencies (free open-source packages)..."
            $env:npm_config_cache = Join-Path $Root ".npm-cache"
            & npm install --no-audit --no-fund --ignore-scripts
            if ($LASTEXITCODE -ne 0) { Fail "npm install failed." }
        }
        Write-Step "Building the React frontend..."
        & npm run build
        if ($LASTEXITCODE -ne 0) { Fail "Frontend build failed." }
    } finally {
        Pop-Location
    }
}

if ($Dev) {
    if (-not $Npm) { Fail "Node.js/npm is required for -Dev mode." }
} elseif ($ForceBuild -or -not (Test-Path $DistIndex)) {
    Build-Frontend
} else {
    Write-Step "Using the existing frontend build (use -ForceBuild to rebuild)."
}

# ---------------------------------------------------------------- environment
$env:PYTHONPATH = $Root
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$env:UAT_WEB_PORT = "$Port"
$env:UAT_WEB_HOST = "127.0.0.1"

$Children = @()
$BrowserJob = $null

function Stop-StartedProcesses {
    foreach ($process in $Children) {
        try {
            if ($process -and -not $process.HasExited) {
                # Stop only the exact process started by this script (and its tree).
                & taskkill /PID $process.Id /T /F 2>$null | Out-Null
            }
        } catch {
            Write-Warn "Could not stop process $($process.Id): $($_.Exception.Message)"
        }
    }
    if ($BrowserJob) { Remove-Job -Job $BrowserJob -Force -ErrorAction SilentlyContinue }
}

try {
    if (-not $NoBrowser) {
        $Url = "http://127.0.0.1:$Port"
        $BrowserJob = Start-Job -ScriptBlock {
            param($Target)
            Start-Sleep -Seconds 3
            try { Start-Process $Target } catch { }
        } -ArgumentList $Url
    }

    if ($WithStreamlit) {
        Write-Step "Starting the original Streamlit app on port 8501 (fallback only)..."
        $StreamlitArgs = @("-m", "streamlit", "run", "app.py",
                           "--server.address", "127.0.0.1", "--server.port", "8501",
                           "--server.headless", "true")
        $Streamlit = Start-Process -FilePath $Python -ArgumentList $StreamlitArgs `
            -WorkingDirectory $Root -PassThru -WindowStyle Hidden
        $Children += $Streamlit
        Write-Step "Streamlit: http://127.0.0.1:8501"
    }

    if ($Dev) {
        Write-Step "Starting Vite dev server on http://127.0.0.1:5173 ..."
        Push-Location $FrontendDir
        $DevProcess = Start-Process -FilePath "npm.cmd" -ArgumentList @("run", "dev") `
            -WorkingDirectory $FrontendDir -PassThru -WindowStyle Hidden
        $Children += $DevProcess
        Pop-Location
        Start-Sleep -Seconds 2
    }

    Write-Step "Starting FastAPI on http://127.0.0.1:$Port ..."
    if (-not $Dev) {
        Write-Step "Open http://127.0.0.1:$Port (API docs: /api/docs). Press Ctrl+C to stop."
    } else {
        Write-Step "Open http://127.0.0.1:5173 (Vite proxies /api to $Port). Press Ctrl+C to stop."
    }
    & $Python -m uvicorn api.main:app --host 127.0.0.1 --port $Port --log-level info
} finally {
    Write-Step "Stopping processes started by this script..."
    Stop-StartedProcesses
}
