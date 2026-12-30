<#
Diagnóstico R9 no destructivo de Yggdrasil Forge.

Uso:
  .\scripts\forja.ps1 doctor
  .\scripts\forja.ps1 doctor -Profile minimal -Json
#>
[CmdletBinding()]
param(
    [ValidateSet("minimal", "creator", "full")]
    [string]$Profile = "creator",
    [string]$ComfyUIDir = "",
    [string]$InvokedRoot = "",
    [switch]$Json
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "forja-common.ps1")

$RepoAlias = if ($InvokedRoot) {
    [System.IO.Path]::GetFullPath($InvokedRoot)
} else {
    Split-Path -Parent $PSScriptRoot
}
$RepoRoot = Resolve-ForjaPhysicalRoot $RepoAlias
$profileSpec = Get-ForjaProfile $RepoRoot $Profile
$resolvedComfy = Resolve-ForjaComfyUIDir $RepoRoot $ComfyUIDir
$checks = [System.Collections.Generic.List[object]]::new()

function Add-Check(
    [string]$Name,
    [ValidateSet("ok", "warning", "error")][string]$Status,
    [string]$Detail
) {
    $checks.Add([pscustomobject]@{
        name = $Name
        status = $Status
        detail = $Detail
    })
}

Add-Check "repo_root" "ok" "alias=$RepoAlias; physical=$RepoRoot"
Add-Check "profile" "ok" "${Profile}: $($profileSpec.description)"

$gitDir = Join-Path $RepoRoot ".git"
if (Test-Path -LiteralPath $gitDir) {
    $branch = (& git -C $RepoRoot branch --show-current 2>$null)
    $dirty = @(& git -C $RepoRoot status --porcelain 2>$null).Count
    Add-Check "git" $(if ($dirty -eq 0) { "ok" } else { "warning" }) `
        "branch=$branch; cambios=$dirty"
} else {
    Add-Check "git" "warning" "No hay metadata Git; instalar funciona, update/rollback no."
}

$backendPython = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
if (Test-Path -LiteralPath $backendPython) {
    try {
        $backendJson = & $backendPython -c `
            "import app,json,sys; print(json.dumps({'python':sys.executable,'app':app.__file__}))"
        if ($LASTEXITCODE -ne 0) { throw "python devolvió exit $LASTEXITCODE" }
        $backendInfo = $backendJson | ConvertFrom-Json
        $expectedBackend = Normalize-ForjaPath (Join-Path $RepoRoot "backend")
        $actualApp = Normalize-ForjaPath ([string]$backendInfo.app)
        if ($actualApp.StartsWith($expectedBackend + '\')) {
            Add-Check "backend" "ok" "python=$($backendInfo.python); app=$($backendInfo.app)"
        } else {
            Add-Check "backend" "error" "app se importa fuera del repo: $($backendInfo.app)"
        }
    } catch {
        Add-Check "backend" "error" $_.Exception.Message
    }
} else {
    Add-Check "backend" "error" "Falta $backendPython"
}

$pythonLock = Join-Path $RepoRoot "backend\uv.lock"
$nodeLock = Join-Path $RepoRoot "frontend\package-lock.json"
if (Test-Path -LiteralPath $pythonLock) {
    Add-Check "python_lock" "ok" $pythonLock
} else {
    Add-Check "python_lock" "error" "Falta backend\uv.lock"
}

if ([bool]$profileSpec.frontend) {
    $node = Get-Command node -ErrorAction SilentlyContinue | Select-Object -First 1
    $npm = Get-Command npm.cmd -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $npm) { $npm = Get-Command npm -ErrorAction SilentlyContinue | Select-Object -First 1 }
    if ($node -and $npm) {
        $nodeVersion = & $node.Source --version
        Add-Check "node" "ok" "node=$nodeVersion; npm=$($npm.Source)"
    } else {
        Add-Check "node" "error" "Node.js o npm no está disponible en PATH"
    }

    $nodeModules = Join-Path $RepoRoot "frontend\node_modules"
    if ((Test-Path -LiteralPath $nodeModules) -and (Test-Path -LiteralPath $nodeLock)) {
        Add-Check "frontend" "ok" "node_modules y package-lock.json presentes"
    } else {
        Add-Check "frontend" "error" "Falta node_modules o package-lock.json"
    }
} else {
    Add-Check "frontend" "ok" "No requerido por el perfil minimal"
}

$comfyPolicy = [string]$profileSpec.comfyui
if ($comfyPolicy -eq "disabled") {
    Add-Check "comfyui" "ok" "No administrado por el perfil minimal"
} elseif ($resolvedComfy) {
    Add-Check "comfyui" "ok" $resolvedComfy
} elseif ($comfyPolicy -eq "required") {
    Add-Check "comfyui" "error" `
        "El perfil full requiere ComfyUI. Usa -ComfyUIDir o FORJA_COMFYUI_DIR."
} else {
    Add-Check "comfyui" "warning" `
        "No descubierto; creator puede usar un proveedor externo configurado en la UI."
}

if ($Profile -eq "full") {
    $krita = Get-Command krita.com -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $krita) { $krita = Get-Command krita -ErrorAction SilentlyContinue | Select-Object -First 1 }
    Add-Check "tool_krita" $(if ($krita) { "ok" } else { "warning" }) `
        $(if ($krita) { $krita.Source } else { "Opcional; la conversión KRA no estará disponible." })
    $ffmpeg = Get-Command ffmpeg -ErrorAction SilentlyContinue | Select-Object -First 1
    Add-Check "tool_ffmpeg" $(if ($ffmpeg) { "ok" } else { "warning" }) `
        $(if ($ffmpeg) { $ffmpeg.Source } else { "Opcional; el montaje de video no estará disponible." })
}

$dataRoot = Join-Path $RepoRoot "data"
if (Test-Path -LiteralPath $dataRoot -PathType Container) {
    Add-Check "data" "ok" "raíz persistente accesible en $dataRoot"
} elseif (Test-Path -LiteralPath $RepoRoot -PathType Container) {
    Add-Check "data" "ok" "se creará bajo la raíz resuelta durante install/migrate"
} else {
    Add-Check "data" "error" "La raíz resuelta no es accesible: $RepoRoot"
}

$errors = @($checks | Where-Object status -eq "error").Count
$warnings = @($checks | Where-Object status -eq "warning").Count
$result = [pscustomobject]@{
    ok = ($errors -eq 0)
    profile = $Profile
    alias_root = $RepoAlias
    physical_root = $RepoRoot
    comfyui_dir = if ($resolvedComfy) { $resolvedComfy } else { $null }
    errors = $errors
    warnings = $warnings
    checks = $checks
}

if ($Json) {
    $result | ConvertTo-Json -Depth 6
} else {
    Write-Host "Forja doctor · perfil $Profile" -ForegroundColor Cyan
    Write-Host "  alias:    $RepoAlias" -ForegroundColor DarkGray
    Write-Host "  physical: $RepoRoot" -ForegroundColor DarkGray
    foreach ($check in $checks) {
        $color = switch ($check.status) {
            "ok" { "Green" }
            "warning" { "Yellow" }
            default { "Red" }
        }
        Write-Host ("  [{0,-7}] {1}: {2}" -f $check.status, $check.name, $check.detail) `
            -ForegroundColor $color
    }
    Write-Host ("Resultado: {0} error(es), {1} aviso(s)." -f $errors, $warnings) `
        -ForegroundColor $(if ($errors -eq 0) { "Green" } else { "Red" })
}

if ($errors -gt 0) { exit 1 }
exit 0
