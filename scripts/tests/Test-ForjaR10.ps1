<# Standalone R10 release-contract acceptance; no Pester dependency. #>
[CmdletBinding()]
param([switch]$RequireVisual)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..") | Select-Object -ExpandProperty Path
$passed = 0
$skipped = 0

function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "ASSERT: $Message" }
    $script:passed++
}

$tokens = $null
$errors = $null
[void][System.Management.Automation.Language.Parser]::ParseFile(
    $PSCommandPath, [ref]$tokens, [ref]$errors
)
Assert-True ($errors.Count -eq 0) "Test-ForjaR10.ps1 tiene errores de parser"

$version = (Get-Content (Join-Path $RepoRoot "VERSION") -Raw).Trim()
$backend = Get-Content (Join-Path $RepoRoot "backend\pyproject.toml") -Raw
$backendVersion = [regex]::Match(
    $backend,
    '(?m)^version\s*=\s*"(?<version>[^"]+)"\s*\r?$'
).Groups["version"].Value
$main = Get-Content (Join-Path $RepoRoot "backend\app\main.py") -Raw
$package = Get-Content (Join-Path $RepoRoot "frontend\package.json") -Raw | ConvertFrom-Json
$lock = Get-Content (Join-Path $RepoRoot "frontend\package-lock.json") -Raw
Assert-True ($version -eq "1.0.0") "VERSION es 1.0.0"
Assert-True ($backendVersion -eq $version) "backend coincide con VERSION"
Assert-True ($main -match 'version="1\.0\.0"') "FastAPI declara 1.0.0"
Assert-True ($package.version -eq $version) "frontend coincide con VERSION"
Assert-True ($lock -match '"version":\s*"1\.0\.0"') "package-lock coincide con VERSION"

$budgets = Get-Content (Join-Path $RepoRoot "config\release-budgets.json") -Raw |
    ConvertFrom-Json
Assert-True ($budgets.schema -eq "forja-release-budgets/1") "schema de presupuestos"
Assert-True ($budgets.version -eq $version) "presupuestos coinciden con VERSION"
Assert-True ($budgets.runtime.release_workspace_bytes -eq 2147483648) `
    "presupuesto de workspace de 2 GiB"

& node (Join-Path $RepoRoot "frontend\scripts\check_release_budgets.mjs")
if ($LASTEXITCODE -ne 0) { throw "presupuesto frontend falló" }
Assert-True $true "presupuesto estático frontend"

if ($RequireVisual) {
    $smokePath = Join-Path $RepoRoot "frontend\.smoke\report.json"
    Assert-True (Test-Path -LiteralPath $smokePath) "reporte visual existe"
    $smoke = Get-Content $smokePath -Raw | ConvertFrom-Json
    Assert-True (@($smoke.failures).Count -eq 0) "reporte visual sin fallos"
    & node (Join-Path $RepoRoot "frontend\scripts\check_release_budgets.mjs") --require-smoke
    if ($LASTEXITCODE -ne 0) { throw "presupuesto visual falló" }
    Assert-True $true "presupuesto visual completo"
}

Push-Location (Join-Path $RepoRoot "backend")
try {
    & uv run pytest -q tests/test_release_r10.py tests/test_openapi_contract.py tests/test_sbom_r7.py
    if ($LASTEXITCODE -ne 0) { throw "tests R10/OpenAPI/SBOM fallaron" }
    Assert-True $true "tests dirigidos R10/OpenAPI/SBOM"
} finally {
    Pop-Location
}

if (Get-Command docker -ErrorAction SilentlyContinue) {
    foreach ($profile in @("minimal", "creator", "full")) {
        & docker compose --project-directory $RepoRoot --profile $profile config --quiet
        if ($LASTEXITCODE -ne 0) { throw "Compose $profile inválido" }
        Assert-True $true "Compose $profile"
    }
} else {
    Write-Host "SKIP Compose: Docker CLI no está disponible; CI Linux lo valida." `
        -ForegroundColor Yellow
    $skipped += 3
}

$backendIgnore = Get-Content (Join-Path $RepoRoot "backend\.dockerignore") -Raw
$frontendIgnore = Get-Content (Join-Path $RepoRoot "frontend\.dockerignore") -Raw
Assert-True ($backendIgnore -match '\.venv/') "backend excluye venv del contexto"
Assert-True ($frontendIgnore -match 'node_modules/') "frontend excluye node_modules"

Write-Host "R10 acceptance: $passed checks passed; $skipped skipped." -ForegroundColor Green
exit 0
