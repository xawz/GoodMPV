# Build GoodMPV into dist\GoodMPV (folder with GoodMPV.exe).
# Add -Zip to also make the shareable GoodMPV-windows.zip next to this folder.
param([switch]$Zip)
Set-Location $PSScriptRoot
if (Test-Path dist\GoodMPV\data) {
    Write-Host "STOPPED: dist\GoodMPV\data holds someone's settings (GoodMPV was started from dist). Move that folder away first."
    exit 1
}
Remove-Item -Recurse -Force dist, build -ErrorAction SilentlyContinue
& .venv\Scripts\python.exe -m PyInstaller packaging\GoodMPV.spec --distpath dist --workpath build --noconfirm
Copy-Item packaging\README.txt dist\GoodMPV\README.txt
if (-not $Zip) { Write-Host "Done: dist\GoodMPV (no zip)"; return }
$zipPath = Join-Path (Split-Path $PSScriptRoot) "GoodMPV-windows.zip"
Remove-Item $zipPath -ErrorAction SilentlyContinue
& .venv\Scripts\python.exe -c "import shutil,sys; shutil.make_archive(sys.argv[1][:-4], 'zip', 'dist', 'GoodMPV')" $zipPath
Write-Host "Done: $zipPath"
