param([string]$Release = '')

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$environment = Join-Path $root '.tools\desktop-venv'
$desktopPython = Join-Path $environment 'Scripts\python.exe'
if (!(Test-Path -LiteralPath $desktopPython)) {
    uv venv $environment --python 3.13
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
uv pip install --python $desktopPython -r (Join-Path $PSScriptRoot 'requirements-desktop.txt')
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$app = Join-Path $PSScriptRoot 'desktop.py'
$asset = Join-Path $PSScriptRoot 'blender_view.py'
$dist = Join-Path $root 'dist'
if ($Release -and $Release -notmatch '^[a-zA-Z0-9._-]+$') { throw 'Invalid release folder' }
if ($Release -eq '.' -or $Release -eq '..') { throw 'Invalid release folder' }
if ($Release) { $dist = Join-Path $dist $Release }
$work = Join-Path $root ('.tools\desktop-build' + $(if ($Release) { '-' + $Release }))
& $desktopPython -m PyInstaller --noconfirm --windowed --onedir --name 'MadQuest Scan' `
    --distpath $dist --workpath $work --specpath $work --add-data "$asset;pc" $app
exit $LASTEXITCODE
