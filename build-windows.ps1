$ErrorActionPreference = 'Stop'
$navegadoresOriginais = $env:PLAYWRIGHT_BROWSERS_PATH
Push-Location -LiteralPath $PSScriptRoot
try {
    $pythonJobHunter = Join-Path $PSScriptRoot 'venv\Scripts\python.exe'
    if (-not (Test-Path -LiteralPath $pythonJobHunter -PathType Leaf)) {
        & py -3.14 -m venv venv
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    & $pythonJobHunter -c "import platform, struct, sys; sys.exit(0 if sys.platform == 'win32' and platform.machine().upper() == 'AMD64' and struct.calcsize('P') == 8 else 'Use Python x64 para gerar o pacote Windows.')"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $pythonJobHunter -m pip install -r requirements.txt 'pyinstaller==6.22.3' 'pyinstaller-hooks-contrib==2026.11'
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $env:PLAYWRIGHT_BROWSERS_PATH = Join-Path $PSScriptRoot 'build\playwright-browsers'
    & $pythonJobHunter -m playwright install chromium
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $dadosNavegador = @()
    $pastasNavegador = Get-ChildItem -LiteralPath $env:PLAYWRIGHT_BROWSERS_PATH -Directory |
        Where-Object { $_.Name -match '^(chromium|chromium_headless_shell|ffmpeg|winldd)-[0-9]+$' }
    foreach ($pasta in $pastasNavegador) {
        $dadosNavegador += '--add-data', ("build/playwright-browsers/{0}:playwright-browsers/{0}" -f $pasta.Name)
    }
    & $pythonJobHunter -m PyInstaller --noconfirm --onedir --name JobHunter `
        --collect-all playwright --add-data 'src/templates:templates' --add-data 'src/static:static' `
        @dadosNavegador `
        --add-data 'profile/template_cv.html:profile' src/desktop.py
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $pythonJobHunter -c "import shutil; shutil.make_archive('dist/JobHunter-Windows-x64', 'zip', 'dist', 'JobHunter')"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
} finally {
    $env:PLAYWRIGHT_BROWSERS_PATH = $navegadoresOriginais
    Pop-Location
}
