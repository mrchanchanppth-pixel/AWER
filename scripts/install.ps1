#requires -Version 5.1
<#
.SYNOPSIS
    One-line installer for StemStudio AI Terminal (TUI) on Windows.

.DESCRIPTION
    Checks Python 3.10+ and FFmpeg, then installs the Textual TUI package into an
    isolated virtual environment. On a PC that already has the StemStudio AI
    Desktop app, the installer reuses the Desktop app's portable Python runtime,
    FFmpeg, and model folder. It NEVER downloads into or overwrites the Desktop
    app's models folder (%LOCALAPPDATA%\StemStudioAI\models).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\scripts\install.ps1

.EXAMPLE
    irm https://raw.githubusercontent.com/mrchanchanppth-pixel/AWER/main/scripts/install.ps1 | iex
#>
[CmdletBinding()]
param(
    [string]$InstallRoot = (Join-Path $env:LOCALAPPDATA "StemStudioAI"),
    [string]$SourceDir = "",
    [string]$Ref = "main",
    [switch]$SkipFFmpegCheck,
    [switch]$NoPathUpdate,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

function Write-Step([string]$Message) { Write-Host "[stemstudio] $Message" -ForegroundColor Cyan }
function Write-Ok([string]$Message) { Write-Host "[stemstudio] $Message" -ForegroundColor Green }
function Write-Warn([string]$Message) { Write-Host "[stemstudio] $Message" -ForegroundColor Yellow }
function Stop-Install([string]$Message) {
    Write-Host "[stemstudio] ERROR: $Message" -ForegroundColor Red
    exit 1
}

function Invoke-NativeCapture {
    param([string]$Exe, [string[]]$Arguments)
    $previous = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $Exe @Arguments 2>&1
        $code = $LASTEXITCODE
    } catch {
        $output = @()
        $code = 1
    } finally {
        $ErrorActionPreference = $previous
    }
    return [pscustomobject]@{
        ExitCode = $code
        Lines = @($output | ForEach-Object { "$_".Trim() } | Where-Object { $_ })
    }
}

function Find-Python {
    $candidates = New-Object System.Collections.ArrayList
    if ($env:STEMSTUDIO_SETUP_PYTHON) {
        [void]$candidates.Add(@($env:STEMSTUDIO_SETUP_PYTHON, @()))
    }
    $pyLauncher = Get-Command "py" -ErrorAction SilentlyContinue
    if ($pyLauncher) {
        [void]$candidates.Add(@($pyLauncher.Source, @("-3")))
    }
    foreach ($name in @("python", "python3")) {
        $cmd = Get-Command $name -ErrorAction SilentlyContinue
        if ($cmd) {
            [void]$candidates.Add(@($cmd.Source, @()))
        }
    }
    foreach ($candidate in $candidates) {
        $exe = [string]$candidate[0]
        $prefix = [string[]]$candidate[1]
        $probeArgs = @($prefix) + @("-c", "import sys; print(sys.version_info[0]); print(sys.version_info[1]); print(sys.executable)")
        $result = Invoke-NativeCapture -Exe $exe -Arguments $probeArgs
        if ($result.ExitCode -ne 0 -or $result.Lines.Count -lt 3) { continue }
        if ($result.Lines[0] -ne "3") { continue }
        $minor = 0
        if (-not [int]::TryParse($result.Lines[1], [ref]$minor)) { continue }
        if ($minor -lt 10) { continue }
        return [pscustomobject]@{
            Exe     = $exe
            Prefix  = $prefix
            Major   = 3
            Minor   = $minor
            Version = "3.$minor"
            Real    = $result.Lines[2]
        }
    }
    return $null
}

# ------------------------------------------------------------------ locate source

$scriptDir = ""
if ($PSScriptRoot) { $scriptDir = $PSScriptRoot }
$source = ""
if ($SourceDir) {
    if (-not (Test-Path (Join-Path $SourceDir "pyproject.toml"))) {
        Stop-Install "SourceDir does not contain pyproject.toml: $SourceDir"
    }
    $source = (Resolve-Path $SourceDir).Path
} elseif ($scriptDir) {
    $parent = Split-Path -Parent $scriptDir
    if ((Test-Path (Join-Path $parent "pyproject.toml")) -and (Test-Path (Join-Path $parent "stemstudio_tui"))) {
        $source = $parent
    }
}
$localSource = [bool]$source
$downloadLabel = "GitHub branch '$Ref' (https://github.com/mrchanchanppth-pixel/AWER/archive/refs/heads/$Ref.zip)"

# ------------------------------------------------------------------ checks

$python = Find-Python
if (-not $python) {
    Stop-Install "Python 3.10 or newer was not found. Install Python 3.12 from https://www.python.org/downloads/ (tick 'Add python.exe to PATH') and run this installer again."
}
Write-Ok "Python $($python.Version) found: $($python.Real)"
if ($python.Minor -ge 13) {
    Write-Warn "Python 3.$($python.Minor) detected. audio-separator 0.49.2 is best supported on Python 3.10-3.12; the TUI will still install."
}

$desktopRoot = Join-Path $env:LOCALAPPDATA "StemStudioAI"
$desktopFfmpeg = Join-Path $desktopRoot "bin\ffmpeg.exe"
$desktopFfmpegFallback = Join-Path $desktopRoot "bin\ffmpeg"
$ffmpegLabel = ""
if (Test-Path $desktopFfmpeg) {
    $ffmpegLabel = "$desktopFfmpeg (Desktop app runtime, reused)"
} elseif (Test-Path $desktopFfmpegFallback) {
    $ffmpegLabel = "$desktopFfmpegFallback (Desktop app runtime, reused)"
} else {
    $ffmpegCmd = Get-Command "ffmpeg" -ErrorAction SilentlyContinue
    if ($ffmpegCmd) { $ffmpegLabel = $ffmpegCmd.Source }
}
if (-not $ffmpegLabel -and -not $SkipFFmpegCheck) {
    Stop-Install "FFmpeg was not found. Install it with 'winget install --id Gyan.FFmpeg -e' (or put ffmpeg.exe on PATH / set STEMSTUDIO_FFMPEG), then run this installer again."
}
if ($ffmpegLabel) { Write-Ok "FFmpeg found: $ffmpegLabel" }
else { Write-Warn "FFmpeg check skipped - install FFmpeg before running a separation." }

$desktopPython = Join-Path $desktopRoot "python\python.exe"
$desktopRuntimeOk = $false
if (Test-Path $desktopPython) {
    $probe = Invoke-NativeCapture -Exe $desktopPython -Arguments @("-c", "import audio_separator, numpy, soundfile")
    if ($probe.ExitCode -eq 0) { $desktopRuntimeOk = $true }
}

$venvDir = Join-Path $InstallRoot "tui-venv"
$venvPython = Join-Path $venvDir "Scripts\python.exe"
$launcher = Join-Path $venvDir "Scripts\stemstudio.exe"
$modelsDir = Join-Path $desktopRoot "models"
$desktopLabel = if ($desktopRuntimeOk) { "$desktopPython (Desktop app runtime, reused)" } else { "TUI virtual environment worker (audio-separator, numpy, soundfile)" }

# ------------------------------------------------------------------ plan / dry run

Write-Step "StemStudio AI Terminal installer (Windows)"
Write-Host "  Install root : $InstallRoot"
Write-Host "  Virtual env  : $venvDir"
Write-Host "  Source       : $(if ($localSource) { $source } else { $downloadLabel })"
Write-Host "  Worker       : $desktopLabel"
Write-Host "  FFmpeg       : $(if ($ffmpegLabel) { $ffmpegLabel } else { 'not checked' })"
Write-Host "  Models folder: $modelsDir (shared, reused, never overwritten by this installer)"

if ($DryRun) {
    Write-Ok "Dry run complete - no changes were made."
    exit 0
}

# ------------------------------------------------------------------ download source (one-line install)

$tempRoot = ""
if (-not $localSource) {
    Write-Step "Downloading StemStudio AI source ($Ref) from GitHub..."
    $tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("stemstudio-install-" + [Guid]::NewGuid().ToString("N").Substring(0, 8))
    New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        $zip = Join-Path $tempRoot "source.zip"
        Invoke-WebRequest -Uri "https://github.com/mrchanchanppth-pixel/AWER/archive/refs/heads/$Ref.zip" -OutFile $zip -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath (Join-Path $tempRoot "src") -Force
        $dir = Get-ChildItem (Join-Path $tempRoot "src") -Directory | Select-Object -First 1
        if (-not $dir -or -not (Test-Path (Join-Path $dir.FullName "pyproject.toml"))) {
            throw "The downloaded archive did not contain pyproject.toml."
        }
        $source = $dir.FullName
    } catch {
        Remove-Item -Recurse -Force $tempRoot -ErrorAction SilentlyContinue
        Stop-Install "Could not download the TUI source: $($_.Exception.Message) You can also clone the repository and run 'scripts\install.ps1' from it."
    }
}

try {
    # -------------------------------------------------------------- isolated venv
    if (-not (Test-Path $InstallRoot)) {
        New-Item -ItemType Directory -Path $InstallRoot -Force | Out-Null
    }
    if (-not (Test-Path $venvPython)) {
        Write-Step "Creating an isolated virtual environment at $venvDir ..."
        $venvArgs = @($python.Prefix) + @("-m", "venv", $venvDir)
        & $python.Exe @venvArgs
        if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPython)) {
            Stop-Install "Could not create the virtual environment. Check that the 'venv' module is available for Python $($python.Version)."
        }
    } else {
        Write-Step "Reusing existing virtual environment at $venvDir"
        $existing = Invoke-NativeCapture -Exe $venvPython -Arguments @("-c", "import sys; print(sys.version_info[0]); print(sys.version_info[1])")
        if ($existing.ExitCode -ne 0 -or $existing.Lines.Count -lt 2 -or [int]$existing.Lines[1] -lt 10) {
            Write-Warn "Existing virtual environment looks broken; recreating it."
            Remove-Item -Recurse -Force $venvDir
            $venvArgs = @($python.Prefix) + @("-m", "venv", $venvDir)
            & $python.Exe @venvArgs
            if ($LASTEXITCODE -ne 0 -or -not (Test-Path $venvPython)) {
                Stop-Install "Could not recreate the virtual environment."
            }
        }
    }

    Write-Step "Updating pip inside the isolated environment..."
    & $venvPython -m pip install --upgrade --quiet --disable-pip-version-check pip
    if ($LASTEXITCODE -ne 0) {
        Stop-Install "Could not upgrade pip inside the virtual environment."
    }

    Write-Step "Installing StemStudio AI Terminal (textual, psutil, rich)..."
    & $venvPython -m pip install --upgrade --quiet --disable-pip-version-check $source
    if ($LASTEXITCODE -ne 0) {
        Stop-Install "pip install of StemStudio AI Terminal failed (see the pip output above)."
    }

    if ($desktopRuntimeOk) {
        Write-Ok "Desktop app Python runtime detected - reusing it as the worker (no duplicate Python or model downloads)."
    } else {
        Write-Step "Installing separation worker dependencies (audio-separator[cpu]==0.49.2, audioread==3.1.0, numpy, soundfile)..."
        & $venvPython -m pip install --quiet --disable-pip-version-check "audio-separator[cpu]==0.49.2" "audioread==3.1.0" "numpy>=2.0" "soundfile>=0.12"
        if ($LASTEXITCODE -ne 0) {
            Stop-Install "pip install of the worker dependencies failed. You can retry, or install the Desktop app and re-run this installer to reuse its runtime."
        }
    }

    if (-not (Test-Path $launcher)) {
        Stop-Install "Installation finished but the stemstudio launcher was not created at $launcher."
    }

    # -------------------------------------------------------------- launcher on PATH
    $scriptsDir = Split-Path -Parent $launcher
    if (-not $NoPathUpdate) {
        $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
        $parts = @()
        if ($userPath) { $parts = @($userPath -split ";" | Where-Object { $_ -and $_.Trim() }) }
        $already = $false
        foreach ($part in $parts) {
            if ($part.TrimEnd("\") -ieq $scriptsDir.TrimEnd("\")) { $already = $true; break }
        }
        if (-not $already) {
            $newPath = (@($parts) + $scriptsDir) -join ";"
            [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
            Write-Ok "Added $scriptsDir to your user PATH (open a new terminal to type 'stemstudio')."
        } else {
            Write-Ok "Launcher folder is already on your user PATH."
        }
        $sessionParts = @($env:Path -split ";" | Where-Object { $_ })
        $onSessionPath = $false
        foreach ($part in $sessionParts) {
            if ($part.TrimEnd("\") -ieq $scriptsDir.TrimEnd("\")) { $onSessionPath = $true; break }
        }
        if (-not $onSessionPath) { $env:Path = "$scriptsDir;$env:Path" }
    }

    Write-Host ""
    Write-Ok "StemStudio AI Terminal installed successfully."
    Write-Host "  Run the TUI now : & `"$launcher`""
    if ($NoPathUpdate) {
        Write-Host "  Command         : & `"$launcher`"   (add '$scriptsDir' to PATH to use 'stemstudio')"
    } else {
        Write-Host "  New terminal    : stemstudio        (or 'stemstudio --check' for diagnostics)"
    }
    Write-Host "  Shared models   : $modelsDir (reused when present, never modified by this installer)"
    Write-Host "  Output folder   : $([Environment]::GetFolderPath('UserProfile'))\Downloads\StemStudioAI"
    Write-Host "  Switch layouts  : press V inside the TUI; first launch lets you pick Simple Wizard or Pro Dashboard"
    Write-Host ""

    Write-Step "Running 'stemstudio --check'..."
    & $launcher --check
    $checkExit = $LASTEXITCODE
    if ($checkExit -ne 0) {
        Write-Warn "Installed, but '--check' reported something missing above. Fix it and run 'stemstudio --check' again."
        exit $checkExit
    }
    Write-Ok "Ready! Launch with 'stemstudio' (new terminal) or the launcher path above."
    exit 0
} finally {
    if ($tempRoot -and (Test-Path $tempRoot)) {
        Remove-Item -Recurse -Force $tempRoot -ErrorAction SilentlyContinue
    }
}
