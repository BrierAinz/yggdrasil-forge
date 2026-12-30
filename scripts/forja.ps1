<#
Supervisor único R9 de Yggdrasil Forge.

  forja.ps1 install|doctor|start|stop|restart|status
  forja.ps1 backup|restore|migrate
  forja.ps1 build|deploy
  forja.ps1 update|rollback

Perfiles: minimal (API), creator (API + UI) y full (ComfyUI + API + UI).
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [ValidateSet(
        "help", "install", "doctor", "start", "stop", "restart", "status",
        "backup", "restore", "migrate", "build", "deploy", "update", "rollback"
    )]
    [string]$Action = "status",
    [ValidateSet("minimal", "creator", "full")]
    [string]$Profile = "creator",
    [string]$ComfyUIDir = "",
    [string]$BackupPath = "",
    [string]$Ref = "origin/main",
    [ValidateRange(1, 65535)]
    [int]$ApiPort = 8000,
    [ValidateRange(1, 65535)]
    [int]$FrontendPort = 5173,
    [switch]$Dev,
    [switch]$DryRun,
    [switch]$Json,
    [switch]$Force,
    [switch]$NoShortcut
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "forja-common.ps1")

$RepoAlias = Split-Path -Parent $PSScriptRoot
$RepoRoot = Resolve-ForjaPhysicalRoot $RepoAlias
$profileSpec = Get-ForjaProfile $RepoRoot $Profile
$resolvedComfy = Resolve-ForjaComfyUIDir $RepoRoot $ComfyUIDir
$LogDir = Join-Path $RepoRoot "logs"
$StatePath = Join-Path (Get-ForjaRuntimeDir $RepoRoot) "processes.json"

if ($ApiPort -eq $FrontendPort -or
    ($Profile -eq "full" -and ($ApiPort -eq 8188 -or $FrontendPort -eq 8188))) {
    throw "Los puertos administrados del perfil deben ser distintos."
}

function Show-Help {
    @"
Forja R9 · supervisor local-first

  .\scripts\forja.ps1 install  -Profile minimal|creator|full [-Dev]
  .\scripts\forja.ps1 doctor   -Profile minimal|creator|full [-Json]
  .\scripts\forja.ps1 start    -Profile minimal|creator|full [-ApiPort 8000] [-FrontendPort 5173] [-DryRun]
  .\scripts\forja.ps1 stop
  .\scripts\forja.ps1 status   [-ApiPort 8000] [-FrontendPort 5173] [-Json]
  .\scripts\forja.ps1 backup
  .\scripts\forja.ps1 restore  -BackupPath <backup.sqlite3>
  .\scripts\forja.ps1 migrate
  .\scripts\forja.ps1 build    -Profile minimal|creator|full
  .\scripts\forja.ps1 deploy   -Profile minimal|creator|full [-DryRun]
  .\scripts\forja.ps1 update   -Ref origin/main [-DryRun]
  .\scripts\forja.ps1 rollback [-DryRun]

Los comandos destructivos nunca reclaman procesos ajenos y restore/update/
rollback exigen API y frontend detenidos.
"@ | Write-Host
}

function Get-State {
    if (-not (Test-Path -LiteralPath $StatePath)) { return $null }
    try {
        return Get-Content -LiteralPath $StatePath -Raw -Encoding utf8 | ConvertFrom-Json
    } catch {
        throw "Estado de procesos inválido: $StatePath"
    }
}

function Get-ServiceDefinitions {
    $definitions = [System.Collections.Generic.List[object]]::new()
    foreach ($service in @($profileSpec.services)) {
        if ($service -eq "comfyui") {
            if (-not $resolvedComfy) {
                throw "full requiere ComfyUI. Usa -ComfyUIDir o FORJA_COMFYUI_DIR."
            }
            $definitions.Add([pscustomobject]@{
                name = "comfyui"
                port = 8188
                executable = Join-Path $resolvedComfy ".venv\Scripts\python.exe"
                arguments = @("main.py", "--port", "8188", "--preview-method", "auto")
                working_directory = $resolvedComfy
                command_token = "main.py"
                timeout_seconds = 90
            })
        } elseif ($service -eq "api") {
            $definitions.Add([pscustomobject]@{
                name = "api"
                port = $ApiPort
                executable = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
                arguments = @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", [string]$ApiPort)
                working_directory = Join-Path $RepoRoot "backend"
                command_token = "uvicorn app.main:app"
                timeout_seconds = 30
            })
        } elseif ($service -eq "frontend") {
            $node = Get-Command node -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -First 1
            $definitions.Add([pscustomobject]@{
                name = "frontend"
                port = $FrontendPort
                executable = $node
                arguments = @(
                    "node_modules/vite/bin/vite.js",
                    "--host", "127.0.0.1", "--port", [string]$FrontendPort, "--strictPort"
                )
                working_directory = Join-Path $RepoRoot "frontend"
                command_token = "vite.js"
                timeout_seconds = 30
            })
        }
    }
    return @($definitions)
}

function Test-RecordMatches([object]$Record, [int]$OwnerPid) {
    if (-not $Record) { return $false }
    $expected = switch ([string]$Record.name) {
        "api" { [pscustomobject]@{ port = [int]$Record.port; token = "uvicorn app.main:app" } }
        "frontend" { [pscustomobject]@{ port = [int]$Record.port; token = "vite.js" } }
        "comfyui" { [pscustomobject]@{ port = 8188; token = "main.py" } }
        default { return $false }
    }
    if ($expected.port -lt 1 -or $expected.port -gt 65535 -or
        [int]$Record.port -ne $expected.port -or
        [string]$Record.command_token -ne $expected.token -or
        [int]$Record.owner_pid -ne $OwnerPid) {
        return $false
    }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $OwnerPid" -ErrorAction SilentlyContinue
    if (-not $process) { return $false }
    $commandLine = ([string]$process.CommandLine).ToLowerInvariant()
    $portPattern = '(?:^|\s)--port(?:=|\s+)' + [regex]::Escape([string]$expected.port) + '(?=\s|$)'
    return $commandLine.Contains($expected.token.ToLowerInvariant()) -and
        $commandLine -match $portPattern
}

function Test-ProcessToken([int]$ProcessId, [string]$Token) {
    if (-not $Token) { return $false }
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if (-not $process) { return $false }
    return ([string]$process.CommandLine).ToLowerInvariant().Contains($Token.ToLowerInvariant())
}

function Stop-Record([object]$Record) {
    $owner = Get-ForjaPortPid ([int]$Record.port)
    if (-not $owner) { return $true }
    if (-not (Test-RecordMatches $Record $owner)) {
        Write-Warning "$($Record.name) en puerto $($Record.port) no coincide con el proceso registrado; no se detendrá."
        return $false
    }
    Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
    $startedPid = [int]$Record.started_pid
    if ($startedPid -ne $owner -and (Test-ProcessToken $startedPid ([string]$Record.command_token))) {
        Stop-Process -Id $startedPid -Force -ErrorAction SilentlyContinue
    }
    return $true
}

function Show-Status {
    $state = Get-State
    $known = @(
        [pscustomobject]@{ name = "comfyui"; port = 8188 },
        [pscustomobject]@{ name = "api"; port = $ApiPort },
        [pscustomobject]@{ name = "frontend"; port = $FrontendPort }
    )
    $rows = foreach ($service in $known) {
        $owner = Get-ForjaPortPid $service.port
        $record = @(if ($state) {
            $state.services | Where-Object name -eq $service.name | Select-Object -First 1
        })
        $recordValue = if ($record.Count -gt 0) { $record[0] } else { $null }
        [pscustomobject]@{
            service = $service.name
            port = $service.port
            running = [bool]$owner
            pid = $owner
            managed = [bool]($owner -and (Test-RecordMatches $recordValue $owner))
        }
    }
    $result = [pscustomobject]@{ profile = $Profile; root = $RepoRoot; services = @($rows) }
    if ($Json) {
        $result | ConvertTo-Json -Depth 5
    } else {
        Write-Host "Estado de Forja · perfil $Profile" -ForegroundColor Cyan
        foreach ($row in $rows) {
            if ($row.running) {
                $ownership = if ($row.managed) { "administrado" } else { "externo" }
                Write-Host ("  {0,-9} :{1} ARRIBA pid={2} ({3})" -f $row.service, $row.port, $row.pid, $ownership) `
                    -ForegroundColor $(if ($row.managed) { "Green" } else { "Yellow" })
            } else {
                Write-Host ("  {0,-9} :{1} apagado" -f $row.service, $row.port) -ForegroundColor DarkGray
            }
        }
    }
}

function Start-Forja {
    $definitions = @(Get-ServiceDefinitions)
    if ($DryRun) {
        $plan = [pscustomobject]@{
            action = "start"
            profile = $Profile
            root = $RepoRoot
            services = @($definitions | ForEach-Object {
                [pscustomobject]@{ name = $_.name; port = $_.port; executable = $_.executable }
            })
        }
        if ($Json) { $plan | ConvertTo-Json -Depth 5 } else { $plan | Format-List | Out-Host }
        return
    }

    & (Join-Path $RepoRoot "scripts\doctor.ps1") -Profile $Profile -ComfyUIDir $resolvedComfy -InvokedRoot $RepoAlias
    if ($LASTEXITCODE -ne 0) { throw "doctor rechazó el arranque." }
    if (-not (Test-Path -LiteralPath $LogDir)) { New-Item -ItemType Directory -Path $LogDir | Out-Null }

    $existingState = Get-State
    $records = [System.Collections.Generic.List[object]]::new()
    if ($existingState) {
        foreach ($record in @($existingState.services)) { $records.Add($record) }
    }
    $startedNow = [System.Collections.Generic.List[object]]::new()
    try {
        foreach ($service in $definitions) {
            if (-not $service.executable -or -not (Test-Path -LiteralPath $service.executable)) {
                throw "Falta ejecutable para $($service.name): $($service.executable)"
            }
            $portOwner = Get-ForjaPortPid $service.port
            if ($portOwner) {
                $known = @($records | Where-Object name -eq $service.name | Select-Object -First 1)
                if ($known.Count -gt 0 -and (Test-RecordMatches $known[0] $portOwner)) {
                    Write-Host "$($service.name) ya estaba administrado (pid $portOwner)."
                    continue
                }
                throw "Puerto $($service.port) ocupado por pid $portOwner no administrado; no se reclamará."
            }

            Write-Host "Levantando $($service.name)..." -ForegroundColor Cyan
            $hadOutputDir = Test-Path Env:FORJA_OUTPUT_DIR
            $previousOutputDir = $env:FORJA_OUTPUT_DIR
            $hadAgentToken = Test-Path Env:FORJA_AGENT_TOKEN
            $previousAgentToken = $env:FORJA_AGENT_TOKEN
            $hadApiUrl = Test-Path Env:FORJA_API_URL
            $previousApiUrl = $env:FORJA_API_URL
            try {
                # La API y ComfyUI deben mirar el mismo directorio. Sin este
                # enlace ComfyUI terminaba bien pero /images y los pipelines no
                # podían resolver el filename devuelto por /history.
                if ($service.name -eq "api" -and $resolvedComfy) {
                    $env:FORJA_OUTPUT_DIR = Join-Path $resolvedComfy "output"
                }
                # El archivo local es la fuente canónica para procesos
                # administrados. Así una rotación invalida también cualquier
                # valor antiguo heredado por la terminal que lanzó el supervisor.
                $agentTokenPath = Join-Path $RepoRoot "data\agent_token"
                if ($service.name -eq "api" -and (Test-Path -LiteralPath $agentTokenPath)) {
                    $agentToken = (Get-Content -LiteralPath $agentTokenPath -Raw).Trim()
                    if ($agentToken) { $env:FORJA_AGENT_TOKEN = $agentToken }
                }
                if ($service.name -eq "frontend") {
                    $env:FORJA_API_URL = "http://127.0.0.1:$ApiPort"
                }
                $process = Start-Process -FilePath $service.executable `
                    -ArgumentList $service.arguments `
                    -WorkingDirectory $service.working_directory `
                    -RedirectStandardOutput (Join-Path $LogDir "$($service.name).log") `
                    -RedirectStandardError (Join-Path $LogDir "$($service.name).err.log") `
                    -WindowStyle Hidden -PassThru
            } finally {
                if ($hadOutputDir) {
                    $env:FORJA_OUTPUT_DIR = $previousOutputDir
                } else {
                    Remove-Item Env:FORJA_OUTPUT_DIR -ErrorAction SilentlyContinue
                }
                if ($hadAgentToken) {
                    $env:FORJA_AGENT_TOKEN = $previousAgentToken
                } else {
                    Remove-Item Env:FORJA_AGENT_TOKEN -ErrorAction SilentlyContinue
                }
                if ($hadApiUrl) {
                    $env:FORJA_API_URL = $previousApiUrl
                } else {
                    Remove-Item Env:FORJA_API_URL -ErrorAction SilentlyContinue
                }
            }
            $deadline = (Get-Date).AddSeconds([int]$service.timeout_seconds)
            do {
                Start-Sleep -Milliseconds 250
                $portOwner = Get-ForjaPortPid $service.port
            } until ($portOwner -or $process.HasExited -or (Get-Date) -gt $deadline)
            if (-not $portOwner) {
                Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
                throw "$($service.name) no abrió :$($service.port) dentro de $($service.timeout_seconds)s."
            }
            $record = [pscustomobject]@{
                name = $service.name
                port = $service.port
                started_pid = $process.Id
                owner_pid = $portOwner
                command_token = $service.command_token
                started_at = [datetime]::UtcNow.ToString("o")
            }
            $replacement = [System.Collections.Generic.List[object]]::new()
            foreach ($current in $records) {
                if ($current.name -ne $service.name) { $replacement.Add($current) }
            }
            $records = $replacement
            $records.Add($record)
            $startedNow.Add($record)
            Write-Host "  $($service.name) listo en :$($service.port) (pid $portOwner)" -ForegroundColor Green
        }
        Write-ForjaJsonAtomic $StatePath ([pscustomobject]@{
            schema = "forja-processes-v1"
            profile = $Profile
            root = $RepoRoot
            services = @($records)
        })
    } catch {
        for ($index = $startedNow.Count - 1; $index -ge 0; $index--) {
            Stop-Record $startedNow[$index] | Out-Null
        }
        throw
    }
    Show-Status
}

function Stop-Forja {
    $state = Get-State
    if (-not $state) {
        Write-Host "No hay procesos registrados; no se tocarán puertos ajenos." -ForegroundColor Yellow
        return
    }
    $remaining = [System.Collections.Generic.List[object]]::new()
    foreach ($record in @($state.services)) {
        if (-not (Stop-Record $record)) { $remaining.Add($record) }
    }
    Write-ForjaJsonAtomic $StatePath ([pscustomobject]@{
        schema = "forja-processes-v1"
        profile = $state.profile
        root = $RepoRoot
        services = @($remaining)
    })
    Write-Host "Procesos administrados detenidos; procesos externos intactos." -ForegroundColor Green
}

switch ($Action) {
    "help" { Show-Help }
    "install" {
        $parameters = @{ Profile = $Profile }
        if ($ComfyUIDir) { $parameters.ComfyUIDir = $ComfyUIDir }
        if ($Dev) { $parameters.Dev = $true }
        if ($DryRun) { $parameters.DryRun = $true }
        if ($Force) { $parameters.Force = $true }
        if ($NoShortcut) { $parameters.NoShortcut = $true }
        & (Join-Path $RepoRoot "scripts\install.ps1") @parameters
        if (-not $?) { exit 1 }
        exit 0
    }
    "doctor" {
        $parameters = @{ Profile = $Profile; InvokedRoot = $RepoAlias }
        if ($ComfyUIDir) { $parameters.ComfyUIDir = $ComfyUIDir }
        if ($Json) { $parameters.Json = $true }
        & (Join-Path $RepoRoot "scripts\doctor.ps1") @parameters
        if (-not $?) { exit 1 }
        exit 0
    }
    "status" { Show-Status }
    "start" { Start-Forja }
    "stop" { Stop-Forja }
    "restart" { Stop-Forja; Start-Forja }
    "backup" {
        Invoke-ForjaPersistence $RepoRoot @("backup")
    }
    "restore" {
        if (-not $BackupPath) { throw "restore requiere -BackupPath <backup.sqlite3>." }
        $resolvedBackup = (Resolve-Path -LiteralPath $BackupPath).Path
        if (Get-ForjaPortPid $ApiPort) { throw "Detén la API antes de restore." }
        if ($DryRun) { Write-Host "[dry-run] restauraría $resolvedBackup"; break }
        Invoke-ForjaPersistence $RepoRoot @("restore", $resolvedBackup)
    }
    "migrate" {
        if (Get-ForjaPortPid $ApiPort) { throw "Detén la API antes de migrate." }
        if ($DryRun) { Write-Host "[dry-run] ejecutaría migraciones idempotentes"; break }
        Invoke-ForjaPersistence $RepoRoot @("migrate")
    }
    "build" {
        if ($DryRun) {
            Write-Host "[dry-run] uv build backend$(if ([bool]$profileSpec.frontend) { ' + npm ci/build frontend' } else { '' })"
            break
        }
        $uv = Get-Command uv -ErrorAction Stop | Select-Object -ExpandProperty Source -First 1
        Push-Location (Join-Path $RepoRoot "backend")
        try { & $uv build; if ($LASTEXITCODE -ne 0) { throw "uv build falló." } } finally { Pop-Location }
        if ([bool]$profileSpec.frontend) {
            Push-Location (Join-Path $RepoRoot "frontend")
            try {
                & npm.cmd ci
                if ($LASTEXITCODE -ne 0) { throw "npm ci falló." }
                & npm.cmd run build
                if ($LASTEXITCODE -ne 0) { throw "npm run build falló." }
            } finally { Pop-Location }
        }
    }
    "deploy" {
        $services = @($profileSpec.docker_services)
        $command = "docker compose --profile $Profile up -d --build $($services -join ' ')"
        if ($DryRun) { Write-Host "[dry-run] $command"; break }
        if ($Profile -eq "full" -and -not (Get-ForjaPortPid 8188)) {
            throw "deploy full requiere ComfyUI nativo arriba en :8188; usa 'forja.ps1 start -Profile full' primero."
        }
        $docker = Get-Command docker -ErrorAction Stop | Select-Object -ExpandProperty Source -First 1
        & $docker compose --profile $Profile up -d --build @services
        if ($LASTEXITCODE -ne 0) { throw "docker compose falló con exit $LASTEXITCODE." }
    }
    "update" {
        $parameters = @{
            Mode = "update"; Profile = $Profile; Ref = $Ref; InvokedRoot = $RepoAlias
        }
        if ($ComfyUIDir) { $parameters.ComfyUIDir = $ComfyUIDir }
        if ($DryRun) { $parameters.DryRun = $true }
        if ($Json) { $parameters.Json = $true }
        & (Join-Path $RepoRoot "scripts\update.ps1") @parameters
        if (-not $?) { exit 1 }
        exit 0
    }
    "rollback" {
        $parameters = @{ Mode = "rollback"; Profile = $Profile; InvokedRoot = $RepoAlias }
        if ($ComfyUIDir) { $parameters.ComfyUIDir = $ComfyUIDir }
        if ($DryRun) { $parameters.DryRun = $true }
        if ($Json) { $parameters.Json = $true }
        & (Join-Path $RepoRoot "scripts\update.ps1") @parameters
        if (-not $?) { exit 1 }
        exit 0
    }
}
