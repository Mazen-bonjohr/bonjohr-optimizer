$ErrorActionPreference = "Stop"
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RuntimeDir = Join-Path $env:TEMP "bonjohr-optimizer"
New-Item -ItemType Directory -Force -Path $RuntimeDir | Out-Null
$InfoFile = Join-Path $RuntimeDir "server.info"
$ErrFile  = Join-Path $RuntimeDir "server.err"
$PidFile  = Join-Path $RuntimeDir "server.pid"

# Stop any prior instance cleanly
if (Test-Path $PidFile) {
    $OldPid = (Get-Content $PidFile -ErrorAction SilentlyContinue | Select-Object -First 1)
    if ($OldPid -match '^\d+$') {
        Stop-Process -Id ([int]$OldPid) -Force -ErrorAction SilentlyContinue
    }
}
Remove-Item $InfoFile, $ErrFile -Force -ErrorAction SilentlyContinue

# Quote helper so spaces in Windows usernames/paths never break arguments
$ScriptPath = Join-Path $AppDir "app_win.py"
$PortablePyDir = Join-Path $AppDir "runtime"
$PortablePyExe = Join-Path $PortablePyDir "python.exe"

function Test-RealPython {
    param([string]$ExePath, [string[]]$ExtraArgs = @())
    if (-not $ExePath -or -not (Test-Path $ExePath)) { return $false }
    # Ignore the fake Microsoft Store execution alias stub
    if ($ExePath -like "*\Microsoft\WindowsApps\*") { return $false }
    try {
        $ver = & $ExePath @ExtraArgs -c "import sys; print(sys.version_info[0])" 2>$null
        return ($LASTEXITCODE -eq 0 -and "$ver".Trim() -eq "3")
    } catch {
        return $false
    }
}

$PyExe = $null
$PyArgStr = "`"$ScriptPath`""

if (Test-RealPython $PortablePyExe) {
    $PyExe = $PortablePyExe
} elseif ((Get-Command py -ErrorAction SilentlyContinue) -and (Test-RealPython (Get-Command py).Source @("-3"))) {
    $PyExe = (Get-Command py).Source
    $PyArgStr = "-3 `"$ScriptPath`""
} elseif ((Get-Command python -ErrorAction SilentlyContinue) -and (Test-RealPython (Get-Command python).Source)) {
    $PyExe = (Get-Command python).Source
} else {
    # Automatically fetch tiny portable Python 3.12 Embeddable (~11 MB) into runtime\ — no Windows install needed
    $PyZipUrl = "https://www.python.org/ftp/python/3.12.8/python-3.12.8-embed-amd64.zip"
    $PyZipTmp = Join-Path $RuntimeDir "python-embed.zip"
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        New-Item -ItemType Directory -Force -Path $PortablePyDir | Out-Null
        Invoke-WebRequest -Uri $PyZipUrl -OutFile $PyZipTmp -UseBasicParsing
        Expand-Archive -Path $PyZipTmp -DestinationPath $PortablePyDir -Force
        Remove-Item $PyZipTmp -Force -ErrorAction SilentlyContinue
        if (Test-RealPython $PortablePyExe) {
            $PyExe = $PortablePyExe
        }
    } catch {
        Remove-Item $PyZipTmp -Force -ErrorAction SilentlyContinue
    }
}

if (-not $PyExe) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show(
        "Could not find or download portable Python 3.`nCheck your internet connection or download Bonjohr-Optimizer-Windows.zip from GitHub Releases (includes Python).",
        "Bonjohr Optimizer"
    ) | Out-Null
    exit 1
}

$Proc = Start-Process -FilePath $PyExe `
    -ArgumentList $PyArgStr `
    -WindowStyle Hidden `
    -RedirectStandardOutput $InfoFile `
    -RedirectStandardError $ErrFile `
    -PassThru
$Proc.Id | Set-Content -Path $PidFile

# Wait for READY <port> <token>
$Port = $null
$Token = $null
for ($i = 0; $i -lt 80; $i++) {
    if ($Proc.HasExited) { break }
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
    $OutText = if (Test-Path $InfoFile) { (Get-Content $InfoFile -Raw -ErrorAction SilentlyContinue) } else { "" }
    $ErrText = if (Test-Path $ErrFile) { (Get-Content $ErrFile -Raw -ErrorAction SilentlyContinue) } else { "" }
    $Details = ($ErrText + "`n" + $OutText).Trim()
    if (-not $Details) { $Details = "Backend exited unexpectedly." }
    [System.Windows.Forms.MessageBox]::Show("Failed to start Bonjohr Optimizer backend:`n`n$Details", "Bonjohr Optimizer") | Out-Null
    if (-not $Proc.HasExited) { Stop-Process -Id $Proc.Id -Force -ErrorAction SilentlyContinue }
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
    $BrowserArgStr = "--user-data-dir=`"$ProfileDir`" --app=`"$Url`" --window-size=1160,700 --no-first-run --no-default-browser-check"
    Start-Process -FilePath $Browser -ArgumentList $BrowserArgStr | Out-Null

    # Give browser time to spawn its real window process, then keep backend alive until window closes
    Start-Sleep -Seconds 3
    while (-not $Proc.HasExited) {
        $Alive = Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -and $_.CommandLine -like "*BonjohrOptimizer*browser-profile*" }
        if (-not $Alive) { break }
        Start-Sleep -Seconds 2
    }
    if (-not $Proc.HasExited) {
        Stop-Process -Id $Proc.Id -Force -ErrorAction SilentlyContinue
    }
} else {
    Start-Process $Url | Out-Null
}
