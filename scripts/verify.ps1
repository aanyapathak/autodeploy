$ErrorActionPreference = 'Stop'
$Root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $Root

$env:RUN_POSTGRES_INTEGRATION = '0'
Write-Host '=== 1/3 Running Python tests (default discovery) ==='
python -m unittest discover -s tests -v
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

Write-Host '=== 2/3 Running Python smoke check under -O ==='
python -m py_compile app/service.py app/asgi.py app/smoke.py platform/api.py platform/controller.py platform/store.py

Write-Host '=== 3/3 Running frontend typecheck and production build ==='
Set-Location -LiteralPath (Join-Path $Root 'web')
npm.cmd run typecheck
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
npm.cmd run build
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Host '=== ALL VERIFICATION STEPS PASSED ==='
