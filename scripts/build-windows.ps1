param([switch]$SkipBuild)

$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "..")
try {
    $expected = "135A40F0A726CAEB169F44BFC0080A598F549C143D16EDD73656D82796CE61E9"
    $actual = (Get-FileHash -Algorithm SHA256 -LiteralPath "backend\separate_stems.py").Hash
    if ($actual -ne $expected) { throw "backend\separate_stems.py differs from the required version." }
    $version = (Get-Content -Raw -LiteralPath "VERSION").Trim()

    if (-not $SkipBuild) {
        & npm.cmd run tauri build -- --no-bundle
        if ($LASTEXITCODE -ne 0) { throw "Tauri build failed." }
    }
    if (-not (Test-Path -LiteralPath "src-tauri\target\release\StemStudioAI.exe")) {
        throw "The Tauri executable was not produced."
    }

    $buildDir = Join-Path (Get-Location) "build\windows"
    New-Item -ItemType Directory -Force -Path $buildDir | Out-Null
    $bootstrapper = Join-Path $buildDir "MicrosoftEdgeWebview2Setup.exe"
    if (-not (Test-Path -LiteralPath $bootstrapper)) {
        Invoke-WebRequest -Uri "https://go.microsoft.com/fwlink/p/?LinkId=2124703" -OutFile $bootstrapper
    }

    $compiler = (Get-Command ISCC.exe -ErrorAction SilentlyContinue).Source
    if (-not $compiler) {
        foreach ($base in @([Environment]::GetFolderPath("ProgramFilesX86"), [Environment]::GetFolderPath("ProgramFiles"), $env:LOCALAPPDATA)) {
            foreach ($folder in @("Inno Setup 6", "Inno Setup 7", "Programs\Inno Setup 6", "Programs\Inno Setup 7")) {
                $candidate = Join-Path (Join-Path $base $folder) "ISCC.exe"
                if (Test-Path -LiteralPath $candidate) { $compiler = $candidate; break }
            }
            if ($compiler) { break }
        }
    }
    if (-not $compiler) { throw "Inno Setup 6.5 or newer is required." }
    & $compiler "/DAppVersion=$version" "scripts\installer.iss"
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed." }
    $installer = Get-Item -LiteralPath "dist_installer\StemStudioAI-Setup.exe"
    if ($installer.Length -ge 100MB) { throw "Installer exceeds the 100 MB size limit." }
    Write-Host ("Installer: {0} ({1:N2} MB)" -f $installer.FullName, ($installer.Length / 1MB))
}
finally {
    Pop-Location
}
