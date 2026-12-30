<#
Instalador reproducible R9 de Yggdrasil Forge.

Perfiles:
  minimal  API y herramientas de mantenimiento.
  creator  API + frontend; ComfyUI puede ser externo.
  full     API + frontend + ComfyUI local administrado.

Uso:
  .\scripts\forja.ps1 install -Profile creator
  .\scripts\forja.ps1 install -Profile full -ComfyUIDir .\ComfyUI
  .\scripts\forja.ps1 install -Profile minimal -DryRun
#>
[CmdletBinding()]
param(
    [ValidateSet("minimal", "creator", "full")]
    [string]$Profile = "creator",
    [string]$ComfyUIDir = "",
    [switch]$Dev,
    [switch]$SkipBackend,
    [switch]$SkipFrontend,
    [switch]$Force,
    [switch]$NoShortcut,
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "forja-common.ps1")

$RepoAlias = Split-Path -Parent $PSScriptRoot
$RepoRoot = Resolve-ForjaPhysicalRoot $RepoAlias
$profileSpec = Get-ForjaProfile $RepoRoot $Profile
$installFrontend = [bool]$profileSpec.frontend -and -not $SkipFrontend
$resolvedComfy = Resolve-ForjaComfyUIDir $RepoRoot $ComfyUIDir

function Write-Paso([string]$Text) { Write-Host "`n== $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text) { Write-Host "  [ok] $Text" -ForegroundColor Green }
function Write-Aviso([string]$Text) { Write-Host "  [aviso] $Text" -ForegroundColor Yellow }
function Fail([string]$Text) { Write-Host "`nERROR: $Text" -ForegroundColor Red; exit 1 }

Write-Host @"

   Yggdrasil Forge · instalador R9
   Perfil: $Profile
   Repo:   $RepoRoot
"@ -ForegroundColor Magenta

Write-Paso "Verificando prerequisitos"
$UvExe = Get-Command uv -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
$PythonExe = Get-Command python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
if (-not $SkipBackend) {
    if (-not $UvExe -and -not $PythonExe) {
        Fail "Instala uv o Python 3.10+ y vuelve a ejecutar el instalador."
    }
    if ($UvExe) {
        Write-Ok "uv=$UvExe (backend bloqueado por uv.lock)"
    } else {
        $pythonVersion = & $PythonExe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
        if ([version]$pythonVersion -lt [version]"3.10") {
            Fail "Python $pythonVersion detectado; se requiere 3.10+."
        }
        Write-Aviso "uv no está disponible; pip instalará rangos, no el lock exacto."
    }
}

if ($installFrontend) {
    $NpmExe = Get-Command npm.cmd -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
    if (-not $NpmExe) {
        $NpmExe = Get-Command npm -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
    }
    if (-not $NpmExe) { Fail "Node.js/npm no está disponible en PATH." }
    $nodeVersion = (& node --version)
    Write-Ok "Node.js $nodeVersion; npm=$NpmExe"
}

Write-Paso "Backend FastAPI"
$BackendDir = Join-Path $RepoRoot "backend"
$BackendVenv = Join-Path $BackendDir ".venv"
$VenvPython = Join-Path $BackendVenv "Scripts\python.exe"
if ($SkipBackend) {
    Write-Aviso "backend omitido por -SkipBackend"
} elseif ($DryRun) {
    Write-Host "  [dry-run] sincronizaría backend\uv.lock$(if ($Dev) { ' con extras dev' } else { '' })"
} else {
    if ($Force -and (Test-Path -LiteralPath $BackendVenv)) {
        $resolvedVenv = [System.IO.Path]::GetFullPath($BackendVenv)
        $expectedPrefix = (Normalize-ForjaPath $BackendDir) + '\'
        if (-not (Normalize-ForjaPath $resolvedVenv).StartsWith($expectedPrefix)) {
            Fail "Se rechazó recrear un venv fuera del backend: $resolvedVenv"
        }
        Write-Host "  -Force: recreando $resolvedVenv"
        Remove-Item -LiteralPath $resolvedVenv -Recurse -Force
    }

    if ($UvExe) {
        Push-Location $BackendDir
        try {
            $syncArgs = @("sync", "--frozen")
            if ($Dev) { $syncArgs += "--all-extras" }
            & $UvExe @syncArgs
            if ($LASTEXITCODE -ne 0) { Fail "uv sync falló (exit $LASTEXITCODE)." }
        } finally {
            Pop-Location
        }
    } else {
        if (-not (Test-Path -LiteralPath $VenvPython)) {
            & $PythonExe -m venv $BackendVenv
            if ($LASTEXITCODE -ne 0) { Fail "No se pudo crear backend\.venv." }
        }
        & $VenvPython -m ensurepip --upgrade *> $null
        $editable = if ($Dev) { "$BackendDir[dev]" } else { $BackendDir }
        & $VenvPython -m pip install -e $editable
        if ($LASTEXITCODE -ne 0) { Fail "pip install falló (exit $LASTEXITCODE)." }
    }
    if (-not (Test-Path -LiteralPath $VenvPython)) { Fail "El venv no produjo python.exe." }
    Write-Ok "backend sincronizado$(if ($Dev) { ' con herramientas dev' } else { '' })"
}

Write-Paso "Frontend React"
if (-not [bool]$profileSpec.frontend) {
    Write-Ok "no requerido por minimal"
} elseif ($SkipFrontend) {
    Write-Aviso "frontend omitido por -SkipFrontend"
} elseif ($DryRun) {
    Write-Host "  [dry-run] ejecutaría npm ci y npm run build desde package-lock.json"
} else {
    $FrontendDir = Join-Path $RepoRoot "frontend"
    if (-not (Test-Path -LiteralPath (Join-Path $FrontendDir "package-lock.json"))) {
        Fail "R9 requiere frontend\package-lock.json; no se usa npm install como fallback."
    }
    Push-Location $FrontendDir
    try {
        & $NpmExe ci
        if ($LASTEXITCODE -ne 0) { Fail "npm ci falló (exit $LASTEXITCODE)." }
        & $NpmExe run build
        if ($LASTEXITCODE -ne 0) { Fail "npm run build falló (exit $LASTEXITCODE)." }
    } finally {
        Pop-Location
    }
    Write-Ok "node_modules y build de producción reproducibles"
}

Write-Paso "ComfyUI"
if ([string]$profileSpec.comfyui -eq "disabled") {
    Write-Ok "no administrado por minimal"
} elseif ($resolvedComfy) {
    Write-Ok "descubierto en $resolvedComfy"
} elseif ([string]$profileSpec.comfyui -eq "required") {
    Fail "full requiere ComfyUI; usa -ComfyUIDir o FORJA_COMFYUI_DIR."
} else {
    Write-Aviso "no descubierto; creator funcionará con un proveedor externo configurado."
}

if (-not $DryRun) {
    $runtimeConfig = [pscustomobject]@{
        schema = "forja-runtime-v1"
        profile = $Profile
        comfyui_dir = if ($resolvedComfy) { $resolvedComfy } else { $null }
        installed_at = [datetime]::UtcNow.ToString("o")
    }
    Write-ForjaJsonAtomic (Join-Path $RepoRoot "data\config\runtime.json") $runtimeConfig
}

if ($DryRun -and -not $NoShortcut -and [bool]$profileSpec.frontend) {
    Write-Paso "Acceso directo"
    Write-Host "  [dry-run] crearía un acceso al perfil $Profile"
} elseif (-not $DryRun -and -not $NoShortcut -and [bool]$profileSpec.frontend) {
    Write-Paso "Acceso directo"
    try {
        $Desktop = [Environment]::GetFolderPath("Desktop")
        $ShortcutPath = Join-Path $Desktop "Yggdrasil Forge.lnk"
        $Shell = New-Object -ComObject WScript.Shell
        $Shortcut = $Shell.CreateShortcut($ShortcutPath)
        $Shortcut.TargetPath = "powershell.exe"
        $Shortcut.Arguments = "-NoProfile -ExecutionPolicy Bypass -File `"$RepoAlias\scripts\forja.ps1`" start -Profile $Profile"
        $Shortcut.WorkingDirectory = $RepoAlias
        $Shortcut.Description = "Yggdrasil Forge · perfil $Profile"
        $Shortcut.Save()
        Write-Ok "creado: $ShortcutPath"
    } catch {
        Write-Aviso "no se pudo crear el acceso directo: $($_.Exception.Message)"
    }
}

Write-Host "`nInstalación R9 lista. Verifica con:" -ForegroundColor Magenta
Write-Host "  .\scripts\forja.ps1 doctor -Profile $Profile" -ForegroundColor White
if ([bool]$profileSpec.frontend) {
    Write-Host "  .\scripts\forja.ps1 start -Profile $Profile" -ForegroundColor White
}
