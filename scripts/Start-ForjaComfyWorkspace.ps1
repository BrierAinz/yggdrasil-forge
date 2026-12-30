[CmdletBinding()]
param(
    [string]$ConfigPath = (Join-Path $PSScriptRoot '..\config\comfy-workspaces\forja.json'),
    [switch]$Launch
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'ForjaComfy.Common.ps1')

function Resolve-ConfiguredPath {
    param([Parameter(Mandatory)][string]$Path)
    return [System.IO.Path]::GetFullPath($Path)
}

function Assert-PathExists {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$Label,
        [switch]$Container
    )
    if ($Container) {
        if (-not (Test-Path -LiteralPath $Path -PathType Container)) {
            throw "$Label no existe o no es un directorio: $Path"
        }
    } elseif (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "$Label no existe o no es un archivo: $Path"
    }
}

$resolvedConfig = Resolve-ConfiguredPath $ConfigPath
Assert-PathExists -Path $resolvedConfig -Label 'Configuracion del workspace'
$config = Get-Content -Raw -LiteralPath $resolvedConfig | ConvertFrom-Json
$config = Resolve-ForgeWorkspaceConfig $config

if ($config.schema_version -ne 1) {
    throw "schema_version no soportada: $($config.schema_version)"
}

$comfyRoot = Resolve-ConfiguredPath ([string]$config.comfyui_root)
$workspaceRoot = Resolve-ConfiguredPath ([string]$config.workspace_root)
$modelsRoot = Resolve-ConfiguredPath ([string]$config.shared_models_root)
$styleCatalog = Resolve-ConfiguredPath ([string]$config.style_catalog)
$python = Join-Path $comfyRoot '.venv\Scripts\python.exe'
$main = Join-Path $comfyRoot 'main.py'
$extraModels = Join-Path $workspaceRoot 'config\extra_model_paths.yaml'
$manifest = Join-Path $workspaceRoot 'workspace.json'

Assert-PathExists -Path $comfyRoot -Label 'ComfyUI' -Container
Assert-PathExists -Path $workspaceRoot -Label 'Workspace de Forja' -Container
Assert-PathExists -Path $modelsRoot -Label 'Modelos compartidos' -Container
Assert-PathExists -Path $python -Label 'Python de ComfyUI'
Assert-PathExists -Path $main -Label 'main.py de ComfyUI'
Assert-PathExists -Path $extraModels -Label 'extra_model_paths.yaml'
Assert-PathExists -Path $manifest -Label 'Manifiesto privado del workspace'
Assert-PathExists -Path $styleCatalog -Label 'Catalogo de estilos'

$requiredDirectories = @('input', 'output', 'user', 'workflows', 'presets', 'manifests', 'logs')
foreach ($directory in $requiredDirectories) {
    Assert-PathExists -Path (Join-Path $workspaceRoot $directory) -Label "Workspace/$directory" -Container
}

$workspaceManifest = Get-Content -Raw -LiteralPath $manifest | ConvertFrom-Json
if ($workspaceManifest.schema_version -ne 1 -or $workspaceManifest.id -ne $config.id) {
    throw 'El manifiesto privado no coincide con la configuracion versionada.'
}
if ($workspaceManifest.generation_authorized -ne $false -or $workspaceManifest.publication_authorized -ne $false) {
    throw 'El manifiesto no puede conceder autoridad implicita de generacion o publicacion.'
}

$catalog = Get-Content -Raw -LiteralPath $styleCatalog | ConvertFrom-Json
if (-not $catalog.catalog_revision -or -not $catalog.presets) {
    throw 'El catalogo de estilos no tiene la estructura esperada.'
}
$comfyCommit = $null
$gitCommand = Get-Command git -ErrorAction SilentlyContinue
if ($gitCommand -and (Test-Path -LiteralPath (Join-Path $comfyRoot '.git'))) {
    $commitOutput = & $gitCommand.Source -C $comfyRoot rev-parse HEAD 2>$null
    if ($LASTEXITCODE -eq 0) {
        $comfyCommit = [string]$commitOutput
    }
}
$snapshotPath = Join-Path $workspaceRoot 'presets\image-style-presets.json'
Assert-PathExists -Path $snapshotPath -Label 'Snapshot de estilos'
$snapshot = Get-Content -Raw -LiteralPath $snapshotPath | ConvertFrom-Json
if ([string]$snapshot.catalog_revision -ne [string]$catalog.catalog_revision) {
    throw 'El snapshot de estilos no coincide con la revision del catalogo.'
}
$catalogHash = (Get-FileHash -LiteralPath $styleCatalog -Algorithm SHA256).Hash.ToLowerInvariant()
if ([string]$snapshot.source_catalog_sha256 -ne $catalogHash) {
    throw 'El snapshot de estilos no coincide con los bytes del catalogo.'
}
$presetDigest = Get-Sha256Text -Text (@($snapshot.presets) | ConvertTo-Json -Depth 10 -Compress)
if ([string]$snapshot.presets_digest_sha256 -ne $presetDigest) {
    throw 'El digest canonico de presets no coincide.'
}
[void](Assert-ExtraModelPathsConfined -Path $extraModels -ModelsRoot $modelsRoot)

$endpoint = [uri][string]$config.endpoint
if ($endpoint.Scheme -notin @('http', 'https') -or $endpoint.Host -notin @('127.0.0.1', 'localhost', '::1')) {
    throw 'El endpoint debe usar HTTP(S) y loopback.'
}
if ([string]$config.launch.listen -notin @('127.0.0.1', 'localhost', '::1')) {
    throw 'launch.listen debe permanecer en loopback.'
}

$port = [int]$config.launch.port
if ($port -lt 1 -or $port -gt 65535 -or $endpoint.Port -ne $port) {
    throw 'El puerto del endpoint y launch.port debe coincidir y ser valido.'
}
$lifecycleLock = if ($Launch) {
    Enter-ForjaFileLock -Path (Join-Path $workspaceRoot 'manifests\comfy-lifecycle.lock')
} else { $null }
try {
$listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    $owners = ($listener | Select-Object -ExpandProperty OwningProcess -Unique) -join ', '
    throw "El puerto $port ya esta ocupado por PID: $owners"
}

$summary = [ordered]@{
    status = 'valid'
    workspace_id = [string]$config.id
    comfyui_root = $comfyRoot
    workspace_root = $workspaceRoot
    models_root = $modelsRoot
    style_catalog_revision = [string]$catalog.catalog_revision
    comfyui_commit = $comfyCommit
    endpoint = [string]$config.endpoint
    launch_requested = [bool]$Launch
}

if (-not $Launch) {
    $summary | ConvertTo-Json
    exit 0
}

$timestamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$stdout = Join-Path $workspaceRoot "logs\comfyui-$timestamp.stdout.log"
$stderr = Join-Path $workspaceRoot "logs\comfyui-$timestamp.stderr.log"
$launchPath = Join-Path $workspaceRoot 'manifests\latest-launch.json'
$launchNonce = [guid]::NewGuid().ToString('N')
$arguments = @(
    $main,
    '--listen', [string]$config.launch.listen,
    '--port', [string]$port,
    '--input-directory', (Join-Path $workspaceRoot 'input'),
    '--output-directory', (Join-Path $workspaceRoot 'output'),
    '--user-directory', (Join-Path $workspaceRoot 'user'),
    '--extra-model-paths-config', $extraModels,
    '--disable-auto-launch'
)
$launchRecord = [ordered]@{
    schema_version = 1
    state = 'starting'
    launch_nonce = $launchNonce
    workspace_id = [string]$config.id
    pid = $null
    endpoint = [string]$config.endpoint
    started_at = (Get-Date).ToString('o')
    process_started_at = $null
    stdout = $stdout
    stderr = $stderr
    comfyui_commit = $comfyCommit
    generation_authorized = $false
}
$revision = Write-AtomicJsonNoBom -Path $launchPath -Value $launchRecord
$process = $null
try {
    $process = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $comfyRoot `
        -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
    $launchRecord.pid = $process.Id
    $launchRecord.process_started_at = $process.StartTime.ToString('o')
    $revision = Write-AtomicJsonNoBom -Path $launchPath -Value $launchRecord -ExpectedRevision $revision

    $deadline = [DateTime]::UtcNow.AddSeconds(30)
    $ready = $false
    while ([DateTime]::UtcNow -lt $deadline) {
        $process.Refresh()
        if ($process.HasExited) { throw "ComfyUI termino durante readiness con codigo $($process.ExitCode)" }
        $listeners = @(Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue)
        $ownedLoopback = $listeners.Count -gt 0 -and @(
            $listeners | Where-Object {
                $_.OwningProcess -ne $process.Id -or -not (Test-LoopbackAddress -Address ([string]$_.LocalAddress))
            }
        ).Count -eq 0
        if ($ownedLoopback) {
            try {
                $healthUri = [uri]::new([uri][string]$config.endpoint, 'system_stats')
                $health = Invoke-WebRequest -Uri $healthUri -UseBasicParsing -TimeoutSec 2
                if ($health.StatusCode -eq 200) { $ready = $true; break }
            } catch { }
        }
        Start-Sleep -Milliseconds 250
    }
    if (-not $ready) { throw 'ComfyUI no alcanzo readiness loopback dentro del timeout.' }
    $launchRecord.state = 'ready'
    $launchRecord.ready_at = (Get-Date).ToString('o')
    [void](Write-AtomicJsonNoBom -Path $launchPath -Value $launchRecord -ExpectedRevision $revision)
} catch {
    if ($process -and -not $process.HasExited) {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        [void](Wait-ForProcessExitCompat -Id $process.Id -TimeoutSeconds 10)
    }
    $launchRecord.state = 'failed'
    $launchRecord.failed_at = (Get-Date).ToString('o')
    $launchRecord.failure = [string]$_
    try { [void](Write-AtomicJsonNoBom -Path $launchPath -Value $launchRecord -ExpectedRevision $revision) } catch { }
    throw
}
$launchRecord | ConvertTo-Json
} finally {
    Exit-ForjaFileLock -Handle $lifecycleLock
}
