Set-StrictMode -Version Latest

function Get-Sha256Text {
    param([Parameter(Mandatory)][string]$Text)
    $bytes = [Text.Encoding]::UTF8.GetBytes($Text)
    $hash = [Security.Cryptography.SHA256]::Create().ComputeHash($bytes)
    return ([BitConverter]::ToString($hash) -replace '-', '').ToLowerInvariant()
}

function Enter-ForjaFileLock {
    param([Parameter(Mandatory)][string]$Path,[int]$TimeoutMilliseconds=15000)
    $deadline = [DateTime]::UtcNow.AddMilliseconds($TimeoutMilliseconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        try {
            return [IO.File]::Open($Path,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
        } catch [IO.IOException] {
            Start-Sleep -Milliseconds 25
        }
    }
    throw "timed out acquiring lock: $Path"
}

function Exit-ForjaFileLock {
    param([object]$Handle)
    if ($null -ne $Handle) { $Handle.Dispose() }
}

function Write-AtomicJsonNoBomUnlocked {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][object]$Value,
        [object]$ExpectedRevision = $null
    )
    $currentRevision = -1
    if (Test-Path -LiteralPath $Path -PathType Leaf) {
        $current = Get-Content -Raw -LiteralPath $Path | ConvertFrom-Json
        if ($current.PSObject.Properties.Name -contains 'revision') {
            $currentRevision = [int]$current.revision
        } else {
            $currentRevision = 0
        }
    }
    if ($null -ne $ExpectedRevision -and $currentRevision -ne [int]$ExpectedRevision) {
        throw "record revision conflict: expected $([int]$ExpectedRevision), found $currentRevision"
    }
    $nextRevision = $currentRevision + 1
    if ($Value -is [Collections.IDictionary]) {
        $Value['revision'] = $nextRevision
    } else {
        $Value | Add-Member -NotePropertyName revision -NotePropertyValue $nextRevision -Force
    }
    $json = $Value | ConvertTo-Json -Depth 20
    $parent = Split-Path -Parent $Path
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
        throw "record parent does not exist: $parent"
    }
    $temporary = Join-Path $parent ('.' + [IO.Path]::GetFileName($Path) + '.' + [guid]::NewGuid().ToString('N') + '.tmp')
    try {
        [IO.File]::WriteAllText($temporary, $json + [Environment]::NewLine, (New-Object Text.UTF8Encoding($false)))
        Get-Content -Raw -LiteralPath $temporary | ConvertFrom-Json | Out-Null
        if (Test-Path -LiteralPath $Path -PathType Leaf) {
            $backup = $Path + '.replace-backup.' + [guid]::NewGuid().ToString('N')
            try {
                [IO.File]::Replace($temporary, $Path, $backup)
            } finally {
                if (Test-Path -LiteralPath $backup -PathType Leaf) {
                    Remove-Item -LiteralPath $backup -Force
                }
            }
        } else {
            [IO.File]::Move($temporary, $Path)
        }
    } finally {
        if (Test-Path -LiteralPath $temporary -PathType Leaf) {
            Remove-Item -LiteralPath $temporary -Force
        }
    }
    return $nextRevision
}

function Write-AtomicJsonNoBom {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][object]$Value,
        [object]$ExpectedRevision = $null
    )
    $lock = Enter-ForjaFileLock -Path ($Path + '.write.lock')
    try {
        return Write-AtomicJsonNoBomUnlocked -Path $Path -Value $Value -ExpectedRevision $ExpectedRevision
    } finally {
        Exit-ForjaFileLock -Handle $lock
    }
}

function Wait-ForProcessExitCompat {
    param([Parameter(Mandatory)][int]$Id,[int]$TimeoutSeconds=15)
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    while ([DateTime]::UtcNow -lt $deadline) {
        if (-not (Get-Process -Id $Id -ErrorAction SilentlyContinue)) { return $true }
        Start-Sleep -Milliseconds 100
    }
    return (-not (Get-Process -Id $Id -ErrorAction SilentlyContinue))
}

function Test-LoopbackAddress {
    param([Parameter(Mandatory)][string]$Address)
    return $Address -in @('127.0.0.1', '::1')
}

function Test-ForjaProcessIdentity {
    param(
        [Parameter(Mandatory)][object]$Before,
        [Parameter(Mandatory)][object]$After
    )
    return [bool](
        $After.status -eq 'running_owned' -and
        $After.owned -and
        [int]$After.pid -eq [int]$Before.pid -and
        [string]$After.launch_nonce -eq [string]$Before.launch_nonce -and
        [string]$After.process_started_at -eq [string]$Before.process_started_at
    )
}

function Assert-ExtraModelPathsConfined {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$ModelsRoot
    )
    $allowed = @('base_path','checkpoints','loras','vae','controlnet','clip','unet','embeddings','configs')
    $root = [IO.Path]::GetFullPath($ModelsRoot).TrimEnd('\')
    $entries = @{}
    $topLevel = $null
    foreach ($line in Get-Content -LiteralPath $Path) {
        if (-not $line.Trim() -or $line.TrimStart().StartsWith('#')) { continue }
        if ($line -match '[!&*\t]') { throw 'extra model YAML contains unsupported syntax' }
        if ($line -match '^([A-Za-z0-9_-]+):\s*$') {
            if ($null -ne $topLevel) { throw 'extra model YAML must contain exactly one top-level workspace' }
            $topLevel = $Matches[1]
            continue
        }
        if ($line -notmatch '^\s+([A-Za-z0-9_]+):\s*(.*?)\s*$') {
            throw 'extra model YAML contains unsupported structure'
        }
        $key = $Matches[1]
        $value = $Matches[2].Trim(' ', [char]39, [char]34)
        if ($key -notin $allowed) { throw "extra model category is not allowed: $key" }
        if (-not $value) { throw "extra model path is empty: $key" }
        if ($entries.ContainsKey($key)) { throw "extra model category is duplicated: $key" }
        $entries[$key] = $value
    }
    if ($null -eq $topLevel) { throw 'extra model top-level workspace is missing' }
    if (-not $entries.ContainsKey('base_path')) { throw 'extra model base_path is missing' }
    $base = [IO.Path]::GetFullPath($entries.base_path).TrimEnd('\')
    if (-not $base.Equals($root, [StringComparison]::OrdinalIgnoreCase)) {
        throw 'extra model base_path does not match shared_models_root'
    }
    foreach ($key in $entries.Keys | Where-Object { $_ -ne 'base_path' }) {
        $value = $entries[$key]
        if ([IO.Path]::IsPathRooted($value)) { throw "extra model path must be relative: $key" }
        $resolved = [IO.Path]::GetFullPath((Join-Path $base $value)).TrimEnd('\')
        if (-not ($resolved.Equals($root, [StringComparison]::OrdinalIgnoreCase) -or $resolved.StartsWith($root + '\', [StringComparison]::OrdinalIgnoreCase))) {
            throw "extra model path escapes shared root: $key"
        }
    }
    return $entries
}

function Resolve-ForgeWorkspaceConfig($Config) {
    foreach ($field in 'comfyui_root','workspace_root','shared_models_root','style_catalog') {
        if ([string]$Config.$field -match '^\$\{(FORJA_[A-Z_]+)\}$') {
            $name = $Matches[1]
            $value = [Environment]::GetEnvironmentVariable($name)
            if ([string]::IsNullOrWhiteSpace($value) -or ![IO.Path]::IsPathRooted($value)) {
                throw "Set $name to an absolute path."
            }
            $Config.$field = $value
        }
    }
    return $Config
}
