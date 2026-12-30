[CmdletBinding(SupportsShouldProcess = $true, ConfirmImpact = 'High')]
param(
    [string]$ConfigPath = (Join-Path $PSScriptRoot '..\config\comfy-workspaces\forja.json')
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'ForjaComfy.Common.ps1')
$statusScript = Join-Path $PSScriptRoot 'Get-ForjaComfyWorkspaceStatus.ps1'
$status = & $statusScript -ConfigPath $ConfigPath | ConvertFrom-Json
if ($status.status -ne 'running_owned' -or -not $status.owned) {
    throw "No se detendra ningun proceso: estado $($status.status), propiedad no demostrada."
}
$config = Get-Content -Raw -LiteralPath ([IO.Path]::GetFullPath($ConfigPath)) | ConvertFrom-Json
$config = Resolve-ForgeWorkspaceConfig $config
$workspace = [IO.Path]::GetFullPath([string]$config.workspace_root)
$lifecycleLock = Enter-ForjaFileLock -Path (Join-Path $workspace 'manifests\comfy-lifecycle.lock')
try {
if ($PSCmdlet.ShouldProcess("PID $($status.pid)", "Detener ComfyUI del workspace $($config.id)")) {
    $revalidated = & $statusScript -ConfigPath $ConfigPath | ConvertFrom-Json
    if (-not (Test-ForjaProcessIdentity -Before $status -After $revalidated)) {
        throw 'La identidad del proceso cambio despues de la confirmacion; stop cancelado.'
    }
    Stop-Process -Id ([int]$status.pid) -ErrorAction Stop
    [void](Wait-ForProcessExitCompat -Id ([int]$status.pid) -TimeoutSeconds 15)
    $remaining = Get-CimInstance Win32_Process -Filter "ProcessId = $([int]$status.pid)" -ErrorAction SilentlyContinue
    $listeners = @(Get-NetTCPConnection -LocalPort ([int]$config.launch.port) -State Listen -ErrorAction SilentlyContinue)
    $verified = -not $remaining -and $listeners.Count -eq 0
    $record = [ordered]@{
        schema_version = 1
        workspace_id = [string]$config.id
        pid = [int]$status.pid
        launch_nonce = [string]$status.launch_nonce
        process_started_at = [string]$status.process_started_at
        stopped_at = (Get-Date).ToString('o')
        stop_verified = [bool]$verified
    }
    [void](Write-AtomicJsonNoBom -Path (Join-Path $workspace 'manifests\latest-stop.json') -Value $record)
    if (-not $verified) { throw 'Stop no verificado: proceso o listener todavia presente.' }
    $record | ConvertTo-Json
}
} finally {
    Exit-ForjaFileLock -Handle $lifecycleLock
}
