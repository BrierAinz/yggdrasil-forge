Set-StrictMode -Version Latest

function Resolve-ForjaPhysicalRoot([string]$Path) {
    $item = Get-Item -LiteralPath $Path -Force
    if ($item.LinkType -in @("Junction", "SymbolicLink") -and $item.Target) {
        $target = @($item.Target)[0]
        if (-not [System.IO.Path]::IsPathRooted($target)) {
            $target = Join-Path (Split-Path -Parent $item.FullName) $target
        }
        return [System.IO.Path]::GetFullPath($target)
    }
    return [System.IO.Path]::GetFullPath($item.FullName)
}

function Normalize-ForjaPath([string]$Path) {
    return [System.IO.Path]::GetFullPath($Path).TrimEnd('\').ToLowerInvariant()
}

function Get-ForjaProfile([string]$RepoRoot, [string]$Name) {
    $profilePath = Join-Path $RepoRoot "config\forja-profiles.json"
    if (-not (Test-Path -LiteralPath $profilePath)) {
        throw "No se encontró la configuración de perfiles: $profilePath"
    }
    $config = Get-Content -LiteralPath $profilePath -Raw -Encoding utf8 | ConvertFrom-Json
    $property = $config.profiles.PSObject.Properties[$Name]
    if (-not $property) {
        throw "Perfil desconocido '$Name'. Usa minimal, creator o full."
    }
    return $property.Value
}

function Resolve-ForjaComfyUIDir(
    [string]$RepoRoot,
    [string]$Requested = ""
) {
    $candidates = [System.Collections.Generic.List[string]]::new()
    if ($Requested) { $candidates.Add($Requested) }
    if ($env:FORJA_COMFYUI_DIR) { $candidates.Add($env:FORJA_COMFYUI_DIR) }

    $runtimeConfig = Join-Path $RepoRoot "data\config\runtime.json"
    if (Test-Path -LiteralPath $runtimeConfig) {
        try {
            $runtime = Get-Content -LiteralPath $runtimeConfig -Raw -Encoding utf8 | ConvertFrom-Json
            if ($runtime.comfyui_dir) { $candidates.Add([string]$runtime.comfyui_dir) }
        } catch {
            # doctor informará el archivo inválido; el descubrimiento continúa.
        }
    }

    $candidates.Add((Join-Path $RepoRoot "ComfyUI"))
    $candidates.Add((Join-Path (Split-Path -Parent $RepoRoot) "40_Vendor\ComfyUI"))
    $candidates.Add((Join-Path (Split-Path -Parent (Split-Path -Parent $RepoRoot)) "40_Vendor\ComfyUI"))

    foreach ($candidate in $candidates) {
        try {
            $full = [System.IO.Path]::GetFullPath($candidate)
            if ((Test-Path -LiteralPath (Join-Path $full "main.py")) -and
                (Test-Path -LiteralPath (Join-Path $full ".venv\Scripts\python.exe"))) {
                return $full
            }
        } catch {
            continue
        }
    }
    if ($Requested) { return [System.IO.Path]::GetFullPath($Requested) }
    return ""
}

function Get-ForjaPortPid([int]$Port) {
    $connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($connection) { return [int]$connection.OwningProcess }
    return $null
}

function Get-ForjaRuntimeDir([string]$RepoRoot) {
    if ($env:FORJA_RUNTIME_DIR) {
        return [System.IO.Path]::GetFullPath($env:FORJA_RUNTIME_DIR)
    }
    return Join-Path $RepoRoot "data\runtime"
}

function Write-ForjaJsonAtomic([string]$Path, [object]$Value) {
    $directory = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $directory)) {
        New-Item -ItemType Directory -Path $directory | Out-Null
    }
    $temporary = "$Path.$([guid]::NewGuid().ToString('N')).tmp"
    $Value | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $temporary -Encoding utf8
    Move-Item -LiteralPath $temporary -Destination $Path -Force
}

function Invoke-ForjaPersistence(
    [string]$RepoRoot,
    [string[]]$Arguments
) {
    $python = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
    if (-not (Test-Path -LiteralPath $python)) {
        throw "Falta backend\.venv. Ejecuta: .\scripts\forja.ps1 install"
    }
    & $python -m app.persistence.cli @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "La operación de persistencia falló con exit $LASTEXITCODE."
    }
}

function Test-ForjaCommandOwnsProcess(
    [int]$ProcessId,
    [string[]]$AllowedRoots
) {
    $process = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId" -ErrorAction SilentlyContinue
    if (-not $process) { return $false }
    $command = ([string]$process.CommandLine).ToLowerInvariant()
    foreach ($root in $AllowedRoots) {
        if ($root -and $command.Contains((Normalize-ForjaPath $root))) { return $true }
    }
    return $false
}
