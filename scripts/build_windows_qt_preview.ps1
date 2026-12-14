param(
    [switch]$Clean
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projectRoot = Resolve-Path (Join-Path $scriptDir "..")
Set-Location $projectRoot

if ($Clean) {
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $projectRoot "build-preview")
    Remove-Item -Recurse -Force -ErrorAction SilentlyContinue (Join-Path $projectRoot "dist-preview")
}

python -m pip install -r (Join-Path $projectRoot "requirements-preview-build.txt")
if ($LASTEXITCODE -ne 0) {
    throw "Falha ao instalar as dependências de build."
}

python -m PyInstaller --noconfirm --clean --distpath (Join-Path $projectRoot "dist-preview") --workpath (Join-Path $projectRoot "build-preview") (Join-Path $projectRoot "InterfaceTradutoresPreview.spec")
if ($LASTEXITCODE -ne 0) {
    throw "Falha ao gerar o executável preview."
}

$exePath = Join-Path $projectRoot "dist-preview\InterfaceTradutoresPreview\InterfaceTradutoresPreview.exe"
if (-not (Test-Path $exePath)) {
    throw "Build executado, mas o preview não foi encontrado em: $exePath"
}

Write-Host "Preview PySide6 gerado: $exePath"
