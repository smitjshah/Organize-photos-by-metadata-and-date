# Builds the shareable files into dist\release\ :
#   PhotoOrganizer-Setup-<version>.exe     installer (Start Menu, uninstaller, no admin needed)
#   PhotoOrganizer-Portable-<version>.exe  single file, runs without installing
#   SHA256SUMS.txt                         lets recipients check their download
# Run from anywhere: powershell -ExecutionPolicy Bypass -File photo_organizer\packaging\build.ps1

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $RepoRoot
$Spec = "photo_organizer\packaging\photo_organizer.spec"
$PyInstaller = ".\.venv\Scripts\pyinstaller.exe"
$Version = [regex]::Match((Get-Content photo_organizer\__init__.py -Raw), '"([\d.]+)"').Groups[1].Value

function Invoke-SelfTest([string]$Exe) {
    $out = Join-Path ([IO.Path]::GetTempPath()) "photo_organizer_selftest.txt"
    Remove-Item $out -ErrorAction SilentlyContinue
    $p = Start-Process $Exe -ArgumentList "--selftest", "`"$out`"" -PassThru
    if (-not $p.WaitForExit(180000)) { $p.Kill(); throw "Self-test timed out: $Exe" }
    if ($p.ExitCode -ne 0) { throw "Self-test FAILED for $Exe`n$(Get-Content $out -Raw -ErrorAction SilentlyContinue)" }
    Write-Host "Self-test passed: $Exe"
}

$iscc = @(
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 not found. Install it from https://jrsoftware.org/isdl.php" }

Write-Host "Cleaning previous build artifacts..."
Remove-Item -Recurse -Force build, dist -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force dist\release | Out-Null

Write-Host "Building app folder (for the installer)..."
$env:PO_ONEDIR = "1"
& $PyInstaller $Spec --noconfirm --distpath dist\app --workpath build\onedir
if ($LASTEXITCODE -ne 0) { throw "PyInstaller (onedir) failed" }
$env:PO_ONEDIR = ""
Invoke-SelfTest "$RepoRoot\dist\app\PhotoOrganizer\PhotoOrganizer.exe"

Write-Host "Building portable single .exe..."
& $PyInstaller $Spec --noconfirm --distpath dist --workpath build\onefile
if ($LASTEXITCODE -ne 0) { throw "PyInstaller (onefile) failed" }
Invoke-SelfTest "$RepoRoot\dist\PhotoOrganizer.exe"
Copy-Item dist\PhotoOrganizer.exe "dist\release\PhotoOrganizer-Portable-$Version.exe"

Write-Host "Building installer..."
& $iscc /Qp "/DMyAppVersion=$Version" photo_organizer\packaging\installer.iss
if ($LASTEXITCODE -ne 0) { throw "Inno Setup failed" }

Get-ChildItem dist\release\*.exe | ForEach-Object {
    "{0}  {1}" -f (Get-FileHash $_ -Algorithm SHA256).Hash, $_.Name
} | Set-Content dist\release\SHA256SUMS.txt -Encoding ascii
Get-ChildItem dist\release | ForEach-Object { "{0,-45} {1,7:N1} MB" -f $_.Name, ($_.Length / 1MB) }
