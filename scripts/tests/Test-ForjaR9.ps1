<# Standalone R9 acceptance checks; no Pester dependency. #>
[CmdletBinding()]
param(
    [switch]$SkipServiceSmoke,
    [ValidateRange(1, 65535)]
    [int]$ApiPort = 8000,
    [ValidateRange(1, 65535)]
    [int]$FrontendPort = 5173
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..\..") | Select-Object -ExpandProperty Path
$Forja = Join-Path $RepoRoot "scripts\forja.ps1"
$passed = 0
$skipped = 0

function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) { throw "ASSERT: $Message" }
    $script:passed++
}

function Invoke-Forja([string]$Command, [hashtable]$Parameters = @{}) {
    $effective = $Parameters.Clone()
    if (-not $effective.ContainsKey("ApiPort")) { $effective.ApiPort = $ApiPort }
    if (-not $effective.ContainsKey("FrontendPort")) { $effective.FrontendPort = $FrontendPort }
    $output = & $Forja $Command @effective 2>&1
    if (-not $?) {
        throw "forja $Command falló:`n$($output -join [Environment]::NewLine)"
    }
    return @($output)
}

function Convert-OutputJson([object[]]$Output) {
    return ($Output -join [Environment]::NewLine) | ConvertFrom-Json
}

$scriptFiles = @(
    "scripts\forja-common.ps1",
    "scripts\forja.ps1",
    "scripts\doctor.ps1",
    "scripts\install.ps1",
    "scripts\update.ps1"
)
foreach ($relative in $scriptFiles) {
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile(
        (Join-Path $RepoRoot $relative), [ref]$tokens, [ref]$errors
    )
    Assert-True ($errors.Count -eq 0) "$relative tiene errores de parser"
}

$profiles = Get-Content (Join-Path $RepoRoot "config\forja-profiles.json") -Raw -Encoding utf8 |
    ConvertFrom-Json
Assert-True ($profiles.schema -eq "forja-profiles-v1") "schema de perfiles"
Assert-True (($profiles.profiles.PSObject.Properties.Name -join ',') -eq "minimal,creator,full") `
    "los tres perfiles están declarados y ordenados"
Assert-True (@($profiles.profiles.minimal.services).Count -eq 1) "minimal administra sólo API"
Assert-True (@($profiles.profiles.creator.services).Count -eq 2) "creator administra API + UI"
Assert-True (@($profiles.profiles.full.services).Count -eq 3) "full administra ComfyUI + API + UI"

$status = Convert-OutputJson (Invoke-Forja "status" @{ Profile = "creator"; Json = $true })
Assert-True ($status.services.Count -eq 3) "status reporta los tres puertos conocidos"
Assert-True (($status.services | Where-Object service -eq "api").port -eq $ApiPort) `
    "status reporta el puerto API solicitado"
Assert-True (($status.services | Where-Object service -eq "frontend").port -eq $FrontendPort) `
    "status reporta el puerto frontend solicitado"

$isolatedPorts = @{ Profile = "creator"; ApiPort = 18001; FrontendPort = 15174; Json = $true }
$isolatedStatus = Convert-OutputJson (Invoke-Forja "status" $isolatedPorts)
Assert-True (($isolatedStatus.services | Where-Object service -eq "api").port -eq 18001) `
    "status respeta override de puerto API"
Assert-True (($isolatedStatus.services | Where-Object service -eq "frontend").port -eq 15174) `
    "status respeta override de puerto frontend"
$isolatedStartParameters = $isolatedPorts.Clone()
$isolatedStartParameters.DryRun = $true
$isolatedStart = Convert-OutputJson (Invoke-Forja "start" $isolatedStartParameters)
Assert-True (($isolatedStart.services | Where-Object name -eq "api").port -eq 18001) `
    "start propaga override de puerto API"
Assert-True (($isolatedStart.services | Where-Object name -eq "frontend").port -eq 15174) `
    "start propaga override de puerto frontend"

$profileFixture = Join-Path ([System.IO.Path]::GetTempPath()) `
    ("forja-r9-comfy-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path (Join-Path $profileFixture ".venv\Scripts") -Force | Out-Null
New-Item -ItemType File -Path (Join-Path $profileFixture "main.py"), `
    (Join-Path $profileFixture ".venv\Scripts\python.exe") | Out-Null
try {
    foreach ($profile in @("minimal", "creator", "full")) {
        $profileParameters = @{ Profile = $profile }
        if ($profile -eq "full") { $profileParameters.ComfyUIDir = $profileFixture }
        $doctorParameters = $profileParameters.Clone()
        $doctorParameters.Json = $true
        $doctor = Convert-OutputJson (Invoke-Forja "doctor" $doctorParameters)
        Assert-True ($doctor.ok -eq $true) "doctor $profile"

        $installParameters = $profileParameters.Clone()
        $installParameters.DryRun = $true
        $installParameters.NoShortcut = $true
        Invoke-Forja "install" $installParameters | Out-Null
        Assert-True $true "install dry-run $profile"

        $startParameters = $profileParameters.Clone()
        $startParameters.DryRun = $true
        $startParameters.Json = $true
        $start = Convert-OutputJson (Invoke-Forja "start" $startParameters)
        Assert-True ($start.services.Count -eq @($profiles.profiles.$profile.services).Count) `
            "plan de start $profile"

        Invoke-Forja "deploy" @{ Profile = $profile; DryRun = $true } | Out-Null
        Assert-True $true "plan de deploy $profile"
    }
} finally {
    [System.IO.Directory]::Delete($profileFixture, $true)
}

Invoke-Forja "build" @{ Profile = "creator"; DryRun = $true } | Out-Null
Assert-True $true "build reproducible dry-run"

$compose = Get-Content (Join-Path $RepoRoot "docker-compose.yml") -Raw -Encoding utf8
Assert-True ($compose -match 'profiles: \["minimal", "creator", "full"\]') `
    "Compose declara perfiles R9"
Assert-True ($compose -match '\./data:/app/data:rw') "datos Docker son persistentes y escribibles"
Assert-True ($compose -match '127\.0\.0\.1:8000:8000') "API Docker ligada a loopback"
Assert-True ($compose -match '127\.0\.0\.1:5173:80') "frontend Docker ligado a loopback"
Assert-True ($compose -match 'FORJA_TRUSTED_PROXIES=frontend') `
    "API reconoce sólo al proxy local configurado"
Assert-True ($compose -match 'gpu-experimental') "GPU no verificada queda explícitamente experimental"
$dockerfile = Get-Content (Join-Path $RepoRoot "backend\Dockerfile") -Raw -Encoding utf8
Assert-True ($dockerfile -match 'uv sync --frozen') "imagen backend respeta uv.lock"

$tempBase = [System.IO.Path]::GetTempPath()
$tempRoot = Join-Path $tempBase ("forja-r9-tests-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $tempRoot | Out-Null
$oldEnvironment = @{
    FORJA_DB_PATH = $env:FORJA_DB_PATH
    FORJA_ARTIFACTS_DIR = $env:FORJA_ARTIFACTS_DIR
    FORJA_WORKSPACES_DIR = $env:FORJA_WORKSPACES_DIR
    FORJA_RUNTIME_DIR = $env:FORJA_RUNTIME_DIR
}

try {
    $env:FORJA_DB_PATH = Join-Path $tempRoot "forja.sqlite3"
    $env:FORJA_ARTIFACTS_DIR = Join-Path $tempRoot "artifacts"
    $env:FORJA_WORKSPACES_DIR = Join-Path $tempRoot "workspaces"
    $env:FORJA_RUNTIME_DIR = Join-Path $tempRoot "runtime"
    New-Item -ItemType Directory -Path $env:FORJA_ARTIFACTS_DIR,$env:FORJA_WORKSPACES_DIR,$env:FORJA_RUNTIME_DIR | Out-Null

    $migration = Convert-OutputJson (Invoke-Forja "migrate")
    Assert-True ($migration.quick_check -eq "ok") "migrate aislado"
    $backup = Convert-OutputJson (Invoke-Forja "backup")
    Assert-True (Test-Path -LiteralPath $backup.backup) "backup aislado verificable"
    Invoke-Forja "restore" @{ BackupPath = $backup.backup; DryRun = $true } | Out-Null
    Assert-True $true "restore dry-run"
    $restore = Convert-OutputJson (Invoke-Forja "restore" @{ BackupPath = $backup.backup })
    Assert-True ($restore.restored -eq $backup.backup) "restore aislado"
    Assert-True (Test-Path -LiteralPath $restore.safety_backup) "restore conserva safety backup"

    $dirty = @(& git -C $RepoRoot status --porcelain)
    if ($dirty.Count -eq 0) {
        $head = (& git -C $RepoRoot rev-parse HEAD).Trim()
        $activeBranchOutput = @(& git -C $RepoRoot branch --show-current)
        $activeBranch = if ($activeBranchOutput.Count -gt 0) {
            ([string]$activeBranchOutput[0]).Trim()
        } else {
            ""
        }
        $temporaryBranch = $null
        if (-not $activeBranch) {
            $temporaryBranch = "r9-acceptance-" + [guid]::NewGuid().ToString("N")
            & git -C $RepoRoot switch --quiet -c $temporaryBranch $head
            if ($LASTEXITCODE -ne 0) { throw "no se pudo crear rama temporal para update dry-run" }
        }
        try {
            $updatePlan = Convert-OutputJson (Invoke-Forja "update" @{
                Profile = "creator"; Ref = "HEAD"; DryRun = $true; Json = $true
            })
            Assert-True ($updatePlan.previous_commit -eq $updatePlan.target_commit) `
                "update dry-run resuelve commits sin mutar"

            $updateState = [pscustomobject]@{
                schema = "forja-update-v1"
                status = "applied"
                profile = "creator"
                previous_commit = $head
                target_commit = $head
                backup = $backup.backup
                comfyui_dir = $null
            }
            $updateState | ConvertTo-Json -Depth 5 |
                Set-Content -LiteralPath (Join-Path $env:FORJA_RUNTIME_DIR "update-state.json") -Encoding utf8
            $rollbackPlan = Convert-OutputJson (Invoke-Forja "rollback" @{
                Profile = "creator"; DryRun = $true; Json = $true
            })
            Assert-True ($rollbackPlan.restore_commit -eq $head) "rollback dry-run usa manifiesto"
        } finally {
            if ($temporaryBranch) {
                & git -C $RepoRoot switch --quiet --detach $head
                if ($LASTEXITCODE -ne 0) { throw "no se pudo restaurar HEAD detached de aceptación" }
                & git -C $RepoRoot branch -D $temporaryBranch | Out-Null
                if ($LASTEXITCODE -ne 0) { throw "no se pudo borrar rama temporal de aceptación" }
            }
        }

        $archivePath = Join-Path $tempRoot "clean-install.zip"
        $cleanRoot = Join-Path $tempRoot "clean-install"
        & git -C $RepoRoot archive --format=zip -o $archivePath HEAD
        if ($LASTEXITCODE -ne 0) { throw "git archive falló para clean install" }
        Expand-Archive -LiteralPath $archivePath -DestinationPath $cleanRoot
        & (Join-Path $cleanRoot "scripts\forja.ps1") install `
            -Profile creator -Dev -NoShortcut
        if (-not $?) { throw "clean install creator falló" }
        $cleanDoctor = & (Join-Path $cleanRoot "scripts\forja.ps1") doctor `
            -Profile creator -Json | ConvertFrom-Json
        Assert-True ($cleanDoctor.ok -eq $true) "instalación limpia creator queda operable"
        Assert-True (Test-Path -LiteralPath (Join-Path $cleanRoot "frontend\dist\index.html")) `
            "instalación limpia produce build frontend"
    } else {
        Write-Host "SKIP update/rollback/clean-install: worktree local con cambios" -ForegroundColor Yellow
        $skipped += 4
    }

    if (-not $SkipServiceSmoke -and -not (Get-NetTCPConnection -LocalPort $ApiPort,$FrontendPort -State Listen -ErrorAction SilentlyContinue)) {
        Invoke-Forja "start" @{ Profile = "creator" } | Out-Host
        $health = Invoke-RestMethod "http://127.0.0.1:$ApiPort/api/v1/health"
        $frontend = Invoke-WebRequest "http://127.0.0.1:$FrontendPort" -UseBasicParsing
        $running = Convert-OutputJson (Invoke-Forja "status" @{ Profile = "creator"; Json = $true })
        Assert-True ($health.status -eq "ok") "API supervisada responde"
        Assert-True ($frontend.StatusCode -eq 200) "frontend supervisado responde"
        Assert-True (@($running.services | Where-Object managed).Count -eq 2) `
            "status reconoce exactamente API + UI administradas"
        Invoke-Forja "stop" | Out-Host
        Start-Sleep -Milliseconds 500
        Assert-True (-not (Get-NetTCPConnection -LocalPort $ApiPort,$FrontendPort -State Listen -ErrorAction SilentlyContinue)) `
            "stop libera sólo los servicios administrados"

        $externalPort = 20000..20099 | Where-Object {
            $_ -ne $ApiPort -and $_ -ne $FrontendPort -and
            -not (Get-NetTCPConnection -LocalPort $_ -State Listen -ErrorAction SilentlyContinue)
        } | Select-Object -First 1
        if (-not $externalPort) { throw "no hay puerto aislado para la prueba de ownership" }
        $externalLog = Join-Path $tempRoot "external-http.log"
        $externalPortArgument = $externalPort.ToString()
        $external = Start-Process -FilePath (Join-Path $RepoRoot "backend\.venv\Scripts\python.exe") `
            -ArgumentList "-m", "http.server", $externalPortArgument, "--bind", "127.0.0.1" `
            -WorkingDirectory $tempRoot -WindowStyle Hidden `
            -RedirectStandardOutput $externalLog -RedirectStandardError "$externalLog.err" -PassThru
        $deadline = (Get-Date).AddSeconds(10)
        do {
            Start-Sleep -Milliseconds 200
            $externalOwner = (Get-NetTCPConnection -LocalPort $externalPort -State Listen -ErrorAction SilentlyContinue |
                Select-Object -First 1).OwningProcess
        } until ($externalOwner -or $external.HasExited -or (Get-Date) -gt $deadline)
        if (-not $externalOwner) { throw "servidor externo de prueba no abrió :$externalPort" }
        [pscustomobject]@{
            schema = "forja-processes-v1"
            profile = "minimal"
            root = $RepoRoot
            services = @([pscustomobject]@{
                name = "api"; port = $externalPort; owner_pid = $externalOwner
                started_pid = $external.Id; command_token = ""; started_at = [datetime]::UtcNow.ToString("o")
            })
        } | ConvertTo-Json -Depth 6 |
            Set-Content -LiteralPath (Join-Path $env:FORJA_RUNTIME_DIR "processes.json") -Encoding utf8
        Invoke-Forja "stop" | Out-Host
        $ownerAfterRefusal = (Get-NetTCPConnection -LocalPort $externalPort -State Listen -ErrorAction SilentlyContinue |
            Select-Object -First 1).OwningProcess
        Assert-True ($ownerAfterRefusal -eq $externalOwner) "stop rechaza un manifiesto adulterado"
        $externalProcess = Get-CimInstance Win32_Process -Filter "ProcessId = $externalOwner"
        if ($externalProcess -and ([string]$externalProcess.CommandLine).Contains("http.server")) {
            Stop-Process -Id $externalOwner -Force
        }
        if ($external.Id -ne $externalOwner) { Stop-Process -Id $external.Id -Force -ErrorAction SilentlyContinue }
    } else {
        Write-Host "SKIP service smoke: puertos ocupados o -SkipServiceSmoke" -ForegroundColor Yellow
        $skipped += 5
    }
} finally {
    foreach ($name in $oldEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($name, $oldEnvironment[$name], "Process")
    }
    $resolvedTemp = [System.IO.Path]::GetFullPath($tempRoot)
    $resolvedBase = [System.IO.Path]::GetFullPath($tempBase).TrimEnd('\') + '\'
    if ($resolvedTemp.StartsWith($resolvedBase, [StringComparison]::OrdinalIgnoreCase) -and
        [System.IO.Path]::GetFileName($resolvedTemp).StartsWith("forja-r9-tests-")) {
        [System.IO.Directory]::Delete($resolvedTemp, $true)
    }
}

Write-Host "R9 acceptance: $passed checks passed; $skipped skipped." -ForegroundColor Green
exit 0
