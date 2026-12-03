param(
    [string]$ExeName = 'HumanMouseStudio'
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$venvDir = Join-Path $PSScriptRoot '.build-venv'
$venvPy = Join-Path $venvDir 'Scripts\python.exe'
$pyinstaller = Join-Path $venvDir 'Scripts\pyinstaller.exe'

if (-not (Test-Path $venvPy)) {
    Write-Host 'Creating isolated build venv (.build-venv)...'
    python -m venv $venvDir
}

if (-not (Test-Path $pyinstaller)) {
    Write-Host 'Installing PyInstaller into .build-venv...'
    & $venvPy -m pip install --upgrade pip
    & $venvPy -m pip install pyinstaller
}

Write-Host 'Generating application icon...'
& $venvPy (Join-Path $PSScriptRoot 'scripts\make_icon.py')

Write-Host "Building single-file $ExeName.exe..."
& $pyinstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name $ExeName `
    --icon assets\app_icon.ico `
    --paths . `
    --exclude-module unittest `
    --exclude-module pydoc `
    --exclude-module doctest `
    --exclude-module test `
    launch_app.pyw

if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller exited with code $LASTEXITCODE"
}

$exePath = Join-Path $PSScriptRoot "dist\$ExeName.exe"
if (-not (Test-Path $exePath)) {
    throw "Expected output executable not found: $exePath"
}

$sizeMb = [Math]::Round((Get-Item $exePath).Length / 1MB, 2)
Write-Host "Build succeeded: $exePath ($sizeMb MB)"
