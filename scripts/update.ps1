<#
Actualización transaccional R9. Sólo se invoca mediante scripts\forja.ps1.

La actualización exige un worktree limpio, avance fast-forward, servicios
detenidos y backup SQLite previo. Si install/migrate/doctor falla, revierte el
commit y restaura la base automáticamente. `rollback` repite ese camino de
forma explícita usando el último manifiesto aplicado.
#>
[CmdletBinding()]
param(
    [ValidateSet("update", "rollback")]
    [string]$Mode,
    [ValidateSet("minimal", "creator", "full")]
    [string]$Profile = "creator",
    [string]$Ref = "origin/main",
    [string]$ComfyUIDir = "",
    [string]$InvokedRoot = "",
    [switch]$DryRun,
    [switch]$Json
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "forja-common.ps1")

$RepoAlias = if ($InvokedRoot) { $InvokedRoot } else { Split-Path -Parent $PSScriptRoot }
$RepoRoot = Resolve-ForjaPhysicalRoot $RepoAlias
$statePath = Join-Path (Get-ForjaRuntimeDir $RepoRoot) "update-state.json"
$installScript = Join-Path $RepoRoot "scripts\install.ps1"
$doctorScript = Join-Path $RepoRoot "scripts\doctor.ps1"

function Invoke-Git([string[]]$Arguments) {
    $output = & git -C $RepoRoot @Arguments 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw "git $($Arguments -join ' ') falló: $($output -join [Environment]::NewLine)"
    }
    return @($output)
}

function Assert-Offline {
    $active = @()
    foreach ($port in @(8000, 5173)) {
        $owner = Get-ForjaPortPid $port
        if ($owner) { $active += "${port}:pid=$owner" }
    }
    if ($active.Count -gt 0) {
        throw "Detén API/frontend antes de actualizar: $($active -join ', ')"
    }
}

function Assert-CleanWorktree {
    $changes = @(Invoke-Git @("status", "--porcelain"))
    if ($changes.Count -gt 0) {
        throw "Update/rollback requiere un worktree limpio; hay $($changes.Count) cambio(s)."
    }
}

function Invoke-InstallAndDoctor([string]$SelectedProfile) {
    $installParameters = @{ Profile = $SelectedProfile; NoShortcut = $true }
    if ($ComfyUIDir) { $installParameters.ComfyUIDir = $ComfyUIDir }
    & $installScript @installParameters
    if ($LASTEXITCODE -ne 0) { throw "install falló con exit $LASTEXITCODE" }

    Invoke-ForjaPersistence $RepoRoot @("migrate") | Out-Host

    $doctorParameters = @{ Profile = $SelectedProfile }
    if ($ComfyUIDir) { $doctorParameters.ComfyUIDir = $ComfyUIDir }
    & $doctorScript @doctorParameters
    if ($LASTEXITCODE -ne 0) { throw "doctor falló con exit $LASTEXITCODE" }
}

function Restore-Transaction([object]$State) {
    Write-Host "Revirtiendo código a $($State.previous_commit)..." -ForegroundColor Yellow
    Invoke-Git @("reset", "--hard", [string]$State.previous_commit) | Out-Host

    $installParameters = @{ Profile = [string]$State.profile; NoShortcut = $true }
    if ($State.comfyui_dir) { $installParameters.ComfyUIDir = [string]$State.comfyui_dir }
    & $installScript @installParameters
    if ($LASTEXITCODE -ne 0) { throw "El código volvió, pero reinstalar dependencias falló." }

    if ($State.backup -and (Test-Path -LiteralPath ([string]$State.backup))) {
        Invoke-ForjaPersistence $RepoRoot @("restore", [string]$State.backup) | Out-Host
    }
}

Assert-Offline
Assert-CleanWorktree

if ($Mode -eq "update") {
    $branchOutput = @(Invoke-Git @("branch", "--show-current"))
    $branch = if ($branchOutput.Count -gt 0) {
        ([string]$branchOutput[0]).Trim()
    } else {
        ""
    }
    if (-not $branch) { throw "Update requiere una rama activa, no HEAD detached." }
    $current = (Invoke-Git @("rev-parse", "HEAD") | Select-Object -First 1).Trim()
    $target = (Invoke-Git @("rev-parse", "--verify", "$Ref^{commit}") | Select-Object -First 1).Trim()
    & git -C $RepoRoot merge-base --is-ancestor $current $target
    if ($LASTEXITCODE -ne 0) {
        throw "$Ref no es un avance fast-forward desde $current. No se reescribe historia."
    }

    $plan = [pscustomobject]@{
        mode = "update"
        profile = $Profile
        branch = $branch
        previous_commit = $current
        target_ref = $Ref
        target_commit = $target
        dry_run = [bool]$DryRun
    }
    if ($DryRun -or $current -eq $target) {
        if ($Json) { $plan | ConvertTo-Json -Depth 5 } else { $plan | Format-List | Out-Host }
        exit 0
    }

    $database = if ($env:FORJA_DB_PATH) {
        [System.IO.Path]::GetFullPath($env:FORJA_DB_PATH)
    } else {
        Join-Path $RepoRoot "data\forja.sqlite3"
    }
    $backup = $null
    if (Test-Path -LiteralPath $database) {
        $backupOutput = Invoke-ForjaPersistence $RepoRoot @("backup")
        $backupResult = ($backupOutput -join [Environment]::NewLine) | ConvertFrom-Json
        $backup = [string]$backupResult.backup
    }

    $state = [pscustomobject]@{
        schema = "forja-update-v1"
        status = "prepared"
        profile = $Profile
        branch = $branch
        previous_commit = $current
        target_ref = $Ref
        target_commit = $target
        backup = $backup
        comfyui_dir = if ($ComfyUIDir) { Resolve-ForjaComfyUIDir $RepoRoot $ComfyUIDir } else { $null }
        prepared_at = [datetime]::UtcNow.ToString("o")
    }
    Write-ForjaJsonAtomic $statePath $state

    try {
        Invoke-Git @("merge", "--ff-only", $target) | Out-Host
        Invoke-InstallAndDoctor $Profile
        $state.status = "applied"
        $state | Add-Member -NotePropertyName applied_at -NotePropertyValue ([datetime]::UtcNow.ToString("o"))
        Write-ForjaJsonAtomic $statePath $state
    } catch {
        $failure = $_.Exception.Message
        Restore-Transaction $state
        $state.status = "failed_rolled_back"
        $state | Add-Member -NotePropertyName failure -NotePropertyValue $failure
        Write-ForjaJsonAtomic $statePath $state
        throw "La actualización falló y fue revertida: $failure"
    }

    if ($Json) { $state | ConvertTo-Json -Depth 5 } else { Write-Host "Update aplicado: $target" -ForegroundColor Green }
    exit 0
}

if (-not (Test-Path -LiteralPath $statePath)) {
    throw "No existe un update aplicado que pueda revertirse: $statePath"
}
$rollbackState = Get-Content -LiteralPath $statePath -Raw -Encoding utf8 | ConvertFrom-Json
if ($rollbackState.status -ne "applied") {
    throw "El último estado es '$($rollbackState.status)', no 'applied'."
}
$head = (Invoke-Git @("rev-parse", "HEAD") | Select-Object -First 1).Trim()
if ($head -ne [string]$rollbackState.target_commit) {
    throw "HEAD cambió desde el update ($head); rollback no sobrescribirá trabajo posterior."
}

$rollbackPlan = [pscustomobject]@{
    mode = "rollback"
    current_commit = $head
    restore_commit = [string]$rollbackState.previous_commit
    backup = $rollbackState.backup
    profile = [string]$rollbackState.profile
    dry_run = [bool]$DryRun
}
if ($DryRun) {
    if ($Json) { $rollbackPlan | ConvertTo-Json -Depth 5 } else { $rollbackPlan | Format-List | Out-Host }
    exit 0
}

Restore-Transaction $rollbackState
$rollbackState.status = "rolled_back"
$rollbackState | Add-Member -NotePropertyName rolled_back_at -NotePropertyValue ([datetime]::UtcNow.ToString("o"))
Write-ForjaJsonAtomic $statePath $rollbackState
if ($Json) { $rollbackState | ConvertTo-Json -Depth 5 } else { Write-Host "Rollback completado." -ForegroundColor Green }
