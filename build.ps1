# Builds dist\Wisp.exe (the app for the shared computer) and dist\WispServer.exe.
# Usage: powershell -ExecutionPolicy Bypass -File build.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$py = '.\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    python -m venv .venv
}
& $py -m pip install -q -r agent\requirements.txt -r server\requirements.txt -r requirements-build.txt
if ($LASTEXITCODE) { throw 'pip install failed' }

New-Item -ItemType Directory -Force build | Out-Null
& $py agent\icon.py build\wisp.ico

& $py -m PyInstaller --noconfirm --clean --onefile --windowed `
    --name Wisp --icon build\wisp.ico --paths agent `
    --collect-submodules aiortc --collect-submodules dxcam --collect-submodules comtypes `
    --hidden-import pystray._win32 `
    agent\wisp_app.py
if ($LASTEXITCODE) { throw 'Wisp.exe build failed' }

& $py -m PyInstaller --noconfirm --onefile --console `
    --name WispServer --icon build\wisp.ico `
    --add-data 'server\static;static' `
    server\server.py
if ($LASTEXITCODE) { throw 'WispServer.exe build failed' }

Get-ChildItem dist\*.exe | Select-Object Name, @{n='MB'; e={[math]::Round($_.Length / 1MB, 1)}}
