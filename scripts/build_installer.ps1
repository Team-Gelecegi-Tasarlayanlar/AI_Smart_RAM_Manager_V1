param(
    [string]$Version = "1.0.0",
    [switch]$BuildApp,
    [switch]$InstallTools,
    [switch]$UsePythonInstaller,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$DistAppDir = Join-Path $ProjectRoot "dist\AI_Smart_RAM_Manager"
$AppExePath = Join-Path $DistAppDir "AI_Smart_RAM_Manager.exe"
$InnoScript = Join-Path $ProjectRoot "installer\windows\setup.iss"
$SetupSpec = Join-Path $ProjectRoot "build\ai_smart_ram_manager_setup.spec"
$SetupWorkDir = Join-Path $ProjectRoot "build\setup_wizard"
$SetupOutPath = Join-Path $ProjectRoot "dist\AI_Smart_RAM_Manager_Setup.exe"

function Find-Iscc {
    $cmd = Get-Command "ISCC.exe" -ErrorAction SilentlyContinue
    if ($cmd) {
        return $cmd.Source
    }
    $candidates = @(
        "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
        "C:\Program Files\Inno Setup 6\ISCC.exe",
        (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) {
            return $candidate
        }
    }
    return $null
}

if (-not (Test-Path $VenvPython)) {
    throw "Sanal ortam bulunamadi: $VenvPython"
}

if ($Clean -and (Test-Path $SetupOutPath)) {
    Remove-Item -Force $SetupOutPath
}
if ($Clean -and (Test-Path $SetupWorkDir)) {
    Remove-Item -Recurse -Force $SetupWorkDir
}

if ($BuildApp -or (-not (Test-Path $AppExePath))) {
    Write-Host "[1/3] Uygulama paketi derleniyor (build_windows.ps1)..." -ForegroundColor Cyan
    $buildArgs = @{}
    if ($InstallTools) {
        $buildArgs["InstallDeps"] = $true
    }
    if ($Clean) {
        $buildArgs["Clean"] = $true
    }
    & (Join-Path $PSScriptRoot "build_windows.ps1") @buildArgs
    if (-not (Test-Path $AppExePath)) {
        throw "Uygulama paketi olusturulamadi: $AppExePath"
    }
}

if ($UsePythonInstaller) {
    $HasPyInstaller = & $VenvPython -c "import importlib.util; print(importlib.util.find_spec('PyInstaller') is not None)"
    if ($HasPyInstaller.Trim() -ne "True") {
        if ($InstallTools) {
            Write-Host "[2/3] PyInstaller kuruluyor..." -ForegroundColor Cyan
            & $VenvPython -m pip install -r (Join-Path $ProjectRoot "requirements-build.txt")
        } else {
            throw "PyInstaller kurulu degil. Kurmak icin: .\scripts\build_installer.ps1 -InstallTools -UsePythonInstaller"
        }
    }

    Write-Host "[2/3] Python GUI kurulum sihirbazi paketleniyor..." -ForegroundColor Cyan
    & $VenvPython -m PyInstaller --noconfirm --workpath $SetupWorkDir --distpath (Join-Path $ProjectRoot "dist") $SetupSpec
} else {
    $IsccPath = Find-Iscc
    if (-not $IsccPath) {
        if ($InstallTools) {
            $winget = Get-Command "winget" -ErrorAction SilentlyContinue
            if (-not $winget) {
                throw "Inno Setup (ISCC.exe) ve winget bulunamadi. Inno Setup 6 kurun veya -UsePythonInstaller kullanin."
            }
            Write-Host "[2/3] Inno Setup 6 winget ile kuruluyor..." -ForegroundColor Cyan
            & $winget.Source install -e --id JRSoftware.InnoSetup --accept-package-agreements --accept-source-agreements
            $IsccPath = Find-Iscc
        }
        if (-not $IsccPath) {
            throw "Inno Setup (ISCC.exe) bulunamadi. Kurmak icin: winget install -e --id JRSoftware.InnoSetup (veya -InstallTools), alternatif olarak: .\scripts\build_installer.ps1 -UsePythonInstaller"
        }
    }

    Write-Host "[2/3] Inno Setup ile Setup.exe derleniyor ($IsccPath)..." -ForegroundColor Cyan
    & $IsccPath "/DMyAppVersion=$Version" $InnoScript
    if ($LASTEXITCODE -ne 0) {
        throw "Inno Setup derlemesi basarisiz oldu (cikis kodu: $LASTEXITCODE)."
    }
}

if (-not (Test-Path $SetupOutPath)) {
    throw "Kurulum dosyasi olusturulamadi: $SetupOutPath"
}

$SizeMB = [Math]::Round((Get-Item $SetupOutPath).Length / 1MB, 2)
Write-Host "[3/3] Basarili: $SetupOutPath ($SizeMB MB)" -ForegroundColor Green
