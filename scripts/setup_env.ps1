<#
.SYNOPSIS
Zero-to-ready Windows bootstrap for hp-prime-g2-cli (CLI, linter, tests, and HP Prime Virtual Calculator).
#>
[CmdletBinding()]
param(
    [switch]$SkipEmulator
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Push-Location $RepoRoot

try {
    Write-Host "=== 1. Checking Python >= 3.10 ===" -ForegroundColor Cyan
    $pyVer = & python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}'); raise SystemExit(0 if sys.version_info >= (3, 10) else 1)"
    if ($LASTEXITCODE -ne 0) {
        throw "Python 3.10+ not found on PATH (found: $pyVer)."
    }
    Write-Host "Found Python $pyVer"

    $venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
    if (-not (Test-Path $venvPython)) {
        Write-Host "=== 2. Creating .venv ===" -ForegroundColor Cyan
        & python -m venv .venv
    } else {
        Write-Host "=== 2. Reusing existing .venv ===" -ForegroundColor Cyan
    }

    Write-Host "=== 3. Installing hpprime[emu] in editable mode ===" -ForegroundColor Cyan
    & $venvPython -m pip install --upgrade pip
    & $venvPython -m pip install -e ".[emu]"

    if (-not $SkipEmulator) {
        $emuExe = "C:\Program Files\HP\HP Prime Virtual Calculator\HPPrime.exe"
        if (-not (Test-Path $emuExe)) {
            Write-Host "=== 4. Installing HP Prime Virtual Calculator via winget ===" -ForegroundColor Cyan
            if (Get-Command winget -ErrorAction SilentlyContinue) {
                & winget install --id HP.PrimeVirtualCalculator --exact --accept-package-agreements --accept-source-agreements
            } else {
                Write-Warning "winget not found. Install HP Prime Virtual Calculator manually if you want live emulator testing."
            }
        } else {
            Write-Host "=== 4. HP Prime Virtual Calculator already installed ===" -ForegroundColor Cyan
        }
    } else {
        Write-Host "=== 4. Skipping HP Prime Virtual Calculator install (-SkipEmulator) ===" -ForegroundColor Cyan
    }

    Write-Host "=== 5. Running offline & syntax regression tests ===" -ForegroundColor Cyan
    & $venvPython -m unittest discover -s tests -v
    if ($LASTEXITCODE -ne 0) {
        throw "Unit tests failed with exit code $LASTEXITCODE."
    }

    Write-Host "`nSetup complete! Activate with: .\.venv\Scripts\Activate.ps1" -ForegroundColor Green
}
finally {
    Pop-Location
}
