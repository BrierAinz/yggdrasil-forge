[CmdletBinding()]
param(
    [string]$WorkspaceConfig = (Join-Path $PSScriptRoot '..\config\comfy-workspaces\forja.json')
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
. (Join-Path $PSScriptRoot 'ForjaComfy.Common.ps1')

$configPath = [System.IO.Path]::GetFullPath($WorkspaceConfig)
$config = Get-Content -Raw -LiteralPath $configPath | ConvertFrom-Json
$config = Resolve-ForgeWorkspaceConfig $config
$catalogPath = [System.IO.Path]::GetFullPath([string]$config.style_catalog)
$workspaceRoot = [System.IO.Path]::GetFullPath([string]$config.workspace_root)
$destination = Join-Path $workspaceRoot 'presets\image-style-presets.json'

if (-not (Test-Path -LiteralPath $catalogPath -PathType Leaf)) {
    throw "Catalogo de estilos no encontrado: $catalogPath"
}
if (-not (Test-Path -LiteralPath (Split-Path -Parent $destination) -PathType Container)) {
    throw "Directorio de presets no encontrado: $(Split-Path -Parent $destination)"
}

$catalog = Get-Content -Raw -LiteralPath $catalogPath | ConvertFrom-Json
$seenIds = @{}
$seenAliases = @{}
$records = foreach ($preset in $catalog.presets | Where-Object { $_.status -ne 'blocked' }) {
    $id = [string]$preset.id
    if ([string]::IsNullOrWhiteSpace($id) -or $seenIds.ContainsKey($id.ToLowerInvariant())) {
        throw "ID de preset ausente o duplicado: $id"
    }
    $seenIds[$id.ToLowerInvariant()] = $true
    foreach ($alias in @($preset.aliases)) {
        $aliasKey = ([string]$alias).ToLowerInvariant()
        if ([string]::IsNullOrWhiteSpace($aliasKey) -or $seenAliases.ContainsKey($aliasKey)) {
            throw "Alias de preset ausente o duplicado: $alias"
        }
        $seenAliases[$aliasKey] = $id
    }
    $avoid = [System.Collections.ArrayList]::new()
    if ($preset.PSObject.Properties.Name -contains 'avoid_as_style') {
        foreach ($item in @($preset.avoid_as_style)) {
            [void]$avoid.Add([string]$item)
        }
    }
    [ordered]@{
        id = $id
        aliases = @($preset.aliases)
        status = [string]$preset.status
        evidence_grade = [string]$preset.evidence_grade
        visual_traits = @($preset.visual_traits)
        avoid_as_style = $avoid
        restriction = if ($preset.PSObject.Properties.Name -contains 'restriction') {
            [string]$preset.restriction
        } else {
            $null
        }
        local_adapter = $null
    }
}

$snapshot = [ordered]@{
    schema_version = 1
    source_catalog = $catalogPath
    source_catalog_sha256 = (Get-FileHash -LiteralPath $catalogPath -Algorithm SHA256).Hash.ToLowerInvariant()
    catalog_revision = [string]$catalog.catalog_revision
    generated_at = (Get-Date).ToString('o')
    adapter_binding = 'unverified'
    presets = @($records)
}
$snapshot.presets_digest_sha256 = Get-Sha256Text -Text (@($records) | ConvertTo-Json -Depth 10 -Compress)

[void](Write-AtomicJsonNoBom -Path $destination -Value $snapshot)
[ordered]@{
    status = 'synced'
    destination = $destination
    catalog_revision = [string]$catalog.catalog_revision
    presets = @($records).Count
} | ConvertTo-Json
