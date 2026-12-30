$ErrorActionPreference = "Stop"
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RuntimeDir = Join-Path $env:TEMP "bonjohr-optimizer"
New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
$InfoFile = Join-Path $RuntimeDir "server.info"
$PidFile  = Join-Path $RuntimeDir "server.pid"

# Stop any prior instance cleanly
if (Test-Path $PidFile) {
    $OldPid = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($OldPid -match '^\d+$') {
        Stop-Process -Id ([int]$OldPid) -Force -ErrorAction SilentlyContinue
    }
}
Remove-Item $InfoFile -Force -ErrorAction SilentlyContinue

# Find Python 3
$PyExe = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $PyExe = "py"
    $PyArgs = @("-3", (Join-Path $AppDir "app_win.py"))
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $PyExe = "python"
    $PyArgs = @((Join-Path $AppDir "app_win.py"))
} else {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show("Python 3 is required to run Bonjohr Optimizer. Install it from python.org or winget install Python.Python.3.12", "Bonjohr Optimizer") | Out-Null
    exit 1
}

$Proc = Start-Process -FilePath $PyExe -ArgumentList $PyArgs -WindowStyle Hidden -RedirectStandardOutput $InfoFile -PassThru
$Proc.Id | Set-Content -Path $PidFile

# Wait for READY <port> <token>
$Port = $null
$Token = $null
for ($i = 0; $i -lt 60; $i++) {
    if (Test-Path $InfoFile) {
        $Line = (Get-Content $InfoFile -ErrorAction SilentlyContinue | Select-Object -First 1)
        if ($Line -match '^READY\s+(\d+)\s+(\S+)') {
            $Port = $Matches[1]
            $Token = $Matches[2]
            break
        }
    }
    Start-Sleep -Milliseconds 150
}

if (-not $Port -or -not $Token) {
    Add-Type -AssemblyName System.Windows.Forms
    $ErrText = if (Test-Path $InfoFile) { Get-Content $InfoFile -Raw } else { "Unknown error" }
    [System.Windows.Forms.MessageBox]::Show("Failed to start Bonjohr Optimizer backend:`n$ErrText", "Bonjohr Optimizer") | Out-Null
    exit 1
}

$Url = "http://127.0.0.1:$Port/?token=$Token"
$ProfileDir = Join-Path $env:LOCALAPPDATA "BonjohrOptimizer\browser-profile"
New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null

# Prefer Edge or Chrome in sleek app mode
$Candidates = @(
    "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
    "${env:ProgramFiles}\Microsoft\Edge\Application\msedge.exe",
    "${env:ProgramFiles}\Google\Chrome\Application\chrome.exe",
    "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe"
)
$Browser = $Candidates | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($Browser) {
    $BrowserArgs = @(
        "--user-data-dir=$ProfileDir",
        "--app=$Url",
        "--window-size=1160,700",
        "--no-first-run",
        "--no-default-browser-check"
    )
    $BProc = Start-Process -FilePath $Browser -ArgumentList $BrowserArgs -PassThru
    $BProc.WaitForExit()
    Stop-Process -Id $Proc.Id -Force -ErrorAction SilentlyContinue
} else {
    Start-Process $Url | Out-Null
}
