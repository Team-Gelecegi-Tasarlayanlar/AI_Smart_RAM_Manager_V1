param(
    [switch]$InstallDeps,
    [switch]$Portable,
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$SpecFile = Join-Path $ProjectRoot "build\ai_smart_ram_manager.spec"
$DistDir = Join-Path $ProjectRoot "dist\AI_Smart_RAM_Manager"
$WorkDir = Join-Path $ProjectRoot "build\ai_smart_ram_manager"

if (-not (Test-Path $VenvPython)) {
    throw "Sanal ortam bulunamadi: $VenvPython"
}

$ArchInfo = & $VenvPython -c "import platform, struct; print(platform.machine() + '|' + str(struct.calcsize('P') * 8))"
if ($ArchInfo.Trim() -notmatch "64$") {
    throw "64-bit (AMD64/x86_64) Python bekleniyor, bulunan: $($ArchInfo.Trim())"
}

$HasPyInstaller = & $VenvPython -c "import importlib.util; print(importlib.util.find_spec('PyInstaller') is not None)"
if ($HasPyInstaller.Trim() -ne "True") {
    if ($InstallDeps) {
        Write-Host "[1/3] Derleme bagimliliklari kuruluyor..." -ForegroundColor Cyan
        & $VenvPython -m pip install -r (Join-Path $ProjectRoot "requirements-build.txt")
        $HasPyInstaller = & $VenvPython -c "import importlib.util; print(importlib.util.find_spec('PyInstaller') is not None)"
    }
    if ($HasPyInstaller.Trim() -ne "True") {
        throw "PyInstaller kurulu degil. Kurmak icin: .\scripts\build_windows.ps1 -InstallDeps veya pip install -r requirements-build.txt"
    }
}

if ($Clean -and (Test-Path $WorkDir)) {
    Remove-Item -Recurse -Force $WorkDir
}
if ($Clean -and (Test-Path $DistDir)) {
    Remove-Item -Recurse -Force $DistDir
}

Write-Host "[2/3] PyInstaller ile Windows paketi derleniyor..." -ForegroundColor Cyan
& $VenvPython -m PyInstaller --noconfirm --workpath $WorkDir --distpath (Join-Path $ProjectRoot "dist") $SpecFile

$ExePath = Join-Path $DistDir "AI_Smart_RAM_Manager.exe"
if (-not (Test-Path $ExePath)) {
    throw "Derleme tamamlandi ancak .exe bulunamadi: $ExePath"
}

if ($Portable) {
    New-Item -ItemType File -Force -Path (Join-Path $DistDir "portable.flag") | Out-Null
    Write-Host "Tasinabilir mod aktif edildi (portable.flag olusturuldu)." -ForegroundColor Green
}

Write-Host "[3/3] Basarili: $ExePath" -ForegroundColor Green
