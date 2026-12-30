[CmdletBinding()]
param(
    [string]$ConfigPath = (Join-Path $PSScriptRoot '..\config\comfy-workspaces\forja.json')
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'ForjaComfy.Common.ps1')
$config = Get-Content -Raw -LiteralPath ([IO.Path]::GetFullPath($ConfigPath)) | ConvertFrom-Json
$config = Resolve-ForgeWorkspaceConfig $config
$workspace = [IO.Path]::GetFullPath([string]$config.workspace_root)
$recordPath = Join-Path $workspace 'manifests\latest-launch.json'
if (-not (Test-Path -LiteralPath $recordPath -PathType Leaf)) {
    [ordered]@{ status = 'not_started'; workspace_id = [string]$config.id; owned = $false } | ConvertTo-Json
    exit 0
}
$record = Get-Content -Raw -LiteralPath $recordPath | ConvertFrom-Json
$recordFields = @($record.PSObject.Properties.Name)
if (-not ($recordFields -contains 'workspace_id') -or -not ($recordFields -contains 'pid') -or -not ($recordFields -contains 'launch_nonce') -or [string]$record.state -ne 'ready' -or [string]$record.workspace_id -ne [string]$config.id -or [int]$record.pid -lt 1) {
    [ordered]@{ status = 'invalid_record'; workspace_id = [string]$config.id; owned = $false } | ConvertTo-Json
    exit 0
}
$pidValue = [int]$record.pid
$process = Get-CimInstance Win32_Process -Filter "ProcessId = $pidValue" -ErrorAction SilentlyContinue
if (-not $process) {
    [ordered]@{ status = 'stale_record'; workspace_id = [string]$config.id; pid = $pidValue; owned = $false } | ConvertTo-Json
    exit 0
}
$expectedPython = [IO.Path]::GetFullPath((Join-Path ([string]$config.comfyui_root) '.venv\Scripts\python.exe'))
$expectedMain = [IO.Path]::GetFullPath((Join-Path ([string]$config.comfyui_root) 'main.py'))
$commandLine = [string]$process.CommandLine
$executableMatch = [string]$process.ExecutablePath -and ([IO.Path]::GetFullPath([string]$process.ExecutablePath)).Equals($expectedPython, [StringComparison]::OrdinalIgnoreCase)
$commandMatch = $commandLine.IndexOf($expectedMain, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and $commandLine.IndexOf($workspace, [StringComparison]::OrdinalIgnoreCase) -ge 0
$creation = if ($process.CreationDate -is [datetime]) {
    [datetime]$process.CreationDate
} else {
    [Management.ManagementDateTimeConverter]::ToDateTime([string]$process.CreationDate)
}
$recordedCreation = if ($record.PSObject.Properties.Name -contains 'process_started_at') { [datetimeoffset]::Parse([string]$record.process_started_at).LocalDateTime } else { $null }
$creationMatch = $recordedCreation -and [math]::Abs(($creation - $recordedCreation).TotalSeconds) -le 5
$listeners = @(Get-NetTCPConnection -LocalPort ([int]$config.launch.port) -State Listen -ErrorAction SilentlyContinue)
$portMatch = $listeners.Count -gt 0 -and @($listeners | Where-Object {
    $_.OwningProcess -ne $pidValue -or -not (Test-LoopbackAddress -Address ([string]$_.LocalAddress))
}).Count -eq 0
$owned = [bool]($executableMatch -and $commandMatch -and $creationMatch -and $portMatch)
[ordered]@{
    status = if ($owned) { 'running_owned' } else { 'running_unverified' }
    workspace_id = [string]$config.id
    pid = $pidValue
    launch_nonce = [string]$record.launch_nonce
    process_started_at = [string]$record.process_started_at
    revision = [int]$record.revision
    owned = $owned
    executable_match = [bool]$executableMatch
    command_match = [bool]$commandMatch
    creation_match = [bool]$creationMatch
    port_match = [bool]$portMatch
} | ConvertTo-Json
