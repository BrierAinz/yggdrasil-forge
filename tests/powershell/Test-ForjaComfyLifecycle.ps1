[CmdletBinding()]
param()

$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $repo 'scripts\ForjaComfy.Common.ps1')

$temp = Join-Path ([IO.Path]::GetTempPath()) ('forja-comfy-tests-' + [guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $temp | Out-Null
try {
    $recordPath = Join-Path $temp 'record.json'
    $record = [ordered]@{ schema_version=1; state='starting'; launch_nonce='nonce'; pid=$null }
    $revision = Write-AtomicJsonNoBom -Path $recordPath -Value $record
    $bytes = [IO.File]::ReadAllBytes($recordPath)
    if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
        throw 'record contains UTF-8 BOM'
    }
    if ($revision -ne 0) { throw 'initial revision mismatch' }
    $record.state = 'ready'
    $revision = Write-AtomicJsonNoBom -Path $recordPath -Value $record -ExpectedRevision 0
    if ($revision -ne 1) { throw 'second revision mismatch' }
    try {
        [void](Write-AtomicJsonNoBom -Path $recordPath -Value $record -ExpectedRevision 0)
        throw 'stale writer was accepted'
    } catch {
        if ([string]$_ -notmatch 'revision conflict') { throw }
    }
    $common = Join-Path $repo 'scripts\ForjaComfy.Common.ps1'
    $jobs = @(
        Start-Job -ScriptBlock { param($helper,$path,$value) . $helper; try { [void](Write-AtomicJsonNoBom -Path $path -Value $value -ExpectedRevision 1); 'won' } catch { 'blocked' } } -ArgumentList $common,$recordPath,([ordered]@{state='writer-a'})
        Start-Job -ScriptBlock { param($helper,$path,$value) . $helper; try { [void](Write-AtomicJsonNoBom -Path $path -Value $value -ExpectedRevision 1); 'won' } catch { 'blocked' } } -ArgumentList $common,$recordPath,([ordered]@{state='writer-b'})
    )
    try {
        $jobs | Wait-Job | Out-Null
        $outcomes = @($jobs | Receive-Job)
    } finally {
        $jobs | Remove-Job -Force -ErrorAction SilentlyContinue
    }
    if (@($outcomes | Where-Object { $_ -eq 'won' }).Count -ne 1 -or @($outcomes | Where-Object { $_ -eq 'blocked' }).Count -ne 1) {
        throw 'Concurrent record CAS did not select exactly one writer.'
    }
    if (-not (Wait-ForProcessExitCompat -Id 2147483647 -TimeoutSeconds 0)) { throw 'Missing process was not recognized as exited.' }
    if (Wait-ForProcessExitCompat -Id $PID -TimeoutSeconds 0) { throw 'Running process was falsely reported exited.' }

    $models = Join-Path $temp 'models'
    New-Item -ItemType Directory -Path $models | Out-Null
    $validYaml = Join-Path $temp 'valid.yaml'
    @"
forja:
  base_path: $models
  checkpoints: checkpoints
  loras: loras
"@ | Set-Content -LiteralPath $validYaml -Encoding Ascii
    $parsed = Assert-ExtraModelPathsConfined -Path $validYaml -ModelsRoot $models
    if ($parsed.Count -ne 3) { throw 'valid model mapping was not parsed' }

    $hostileYaml = Join-Path $temp 'hostile.yaml'
    @"
forja:
  base_path: $models
  checkpoints: ..\outside
"@ | Set-Content -LiteralPath $hostileYaml -Encoding Ascii
    try {
        [void](Assert-ExtraModelPathsConfined -Path $hostileYaml -ModelsRoot $models)
        throw 'model path escape was accepted'
    } catch {
        if ([string]$_ -notmatch 'escapes shared root') { throw }
    }
    $unknownTop = Join-Path $temp 'unknown-top.yaml'
    "evil: C:\outside" | Set-Content -LiteralPath $unknownTop -Encoding Ascii
    try {
        [void](Assert-ExtraModelPathsConfined -Path $unknownTop -ModelsRoot $models)
        throw 'Inline top-level mapping was ignored.'
    } catch {
        if ([string]$_ -notmatch 'unsupported structure') { throw }
    }
    $duplicateYaml = Join-Path $temp 'duplicate.yaml'
    @"
forja:
  base_path: $models
  checkpoints: checkpoints
  checkpoints: other
"@ | Set-Content -LiteralPath $duplicateYaml -Encoding Ascii
    try {
        [void](Assert-ExtraModelPathsConfined -Path $duplicateYaml -ModelsRoot $models)
        throw 'Duplicate model category was accepted.'
    } catch {
        if ([string]$_ -notmatch 'duplicated') { throw }
    }

    $before = [pscustomobject]@{ status='running_owned'; owned=$true; pid=100; launch_nonce='a'; process_started_at='2026-01-01T00:00:00Z' }
    $same = [pscustomobject]@{ status='running_owned'; owned=$true; pid=100; launch_nonce='a'; process_started_at='2026-01-01T00:00:00Z' }
    $reused = [pscustomobject]@{ status='running_owned'; owned=$true; pid=100; launch_nonce='b'; process_started_at='2026-01-01T00:01:00Z' }
    if (-not (Test-ForjaProcessIdentity -Before $before -After $same)) { throw 'same process identity rejected' }
    if (Test-ForjaProcessIdentity -Before $before -After $reused) { throw 'PID reuse accepted' }
    if (-not (Test-LoopbackAddress '127.0.0.1') -or -not (Test-LoopbackAddress '::1')) { throw 'loopback rejected' }
    if (Test-LoopbackAddress '0.0.0.0') { throw 'wildcard listener accepted' }

    $comfy = Join-Path $temp 'comfy'
    $workspace = Join-Path $temp 'workspace'
    $catalogPath = Join-Path $temp 'catalog.json'
    $modelsRoot = Join-Path $temp 'shared-models'
    foreach ($directory in @(
        $comfy,
        (Join-Path $comfy '.venv\Scripts'),
        $workspace,
        $modelsRoot,
        (Join-Path $workspace 'config'),
        (Join-Path $workspace 'input'),
        (Join-Path $workspace 'output'),
        (Join-Path $workspace 'user'),
        (Join-Path $workspace 'workflows'),
        (Join-Path $workspace 'presets'),
        (Join-Path $workspace 'manifests'),
        (Join-Path $workspace 'logs')
    )) { New-Item -ItemType Directory -Path $directory -Force | Out-Null }
    Set-Content -LiteralPath (Join-Path $comfy 'main.py') -Value '# fake' -Encoding Ascii
    Set-Content -LiteralPath (Join-Path $comfy '.venv\Scripts\python.exe') -Value 'fake' -Encoding Ascii
    @"
forja:
  base_path: $modelsRoot
  checkpoints: checkpoints
"@ | Set-Content -LiteralPath (Join-Path $workspace 'config\extra_model_paths.yaml') -Encoding Ascii
    [ordered]@{ schema_version=1; id='fixture'; generation_authorized=$false; publication_authorized=$false } |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $workspace 'workspace.json') -Encoding Ascii
    $catalog = [ordered]@{
        catalog_revision='fixture-r1'
        presets=@([ordered]@{ id='fixture'; aliases=@('fixture-alias'); status='active'; evidence_grade='test'; visual_traits=@('clean') })
    }
    $catalog | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $catalogPath -Encoding Ascii
    $records = @([ordered]@{ id='fixture'; aliases=@('fixture-alias'); status='active'; evidence_grade='test'; visual_traits=@('clean'); avoid_as_style=@(); restriction=$null; local_adapter=$null })
    $snapshot = [ordered]@{
        schema_version=1
        source_catalog=$catalogPath
        source_catalog_sha256=(Get-FileHash -LiteralPath $catalogPath -Algorithm SHA256).Hash.ToLowerInvariant()
        catalog_revision='fixture-r1'
        generated_at=[DateTime]::UtcNow.ToString('o')
        adapter_binding='unverified'
        presets=$records
        presets_digest_sha256=(Get-Sha256Text -Text ($records | ConvertTo-Json -Depth 10 -Compress))
    }
    [IO.File]::WriteAllText(
        (Join-Path $workspace 'presets\image-style-presets.json'),
        ($snapshot | ConvertTo-Json -Depth 10),
        (New-Object Text.UTF8Encoding($false))
    )
    $configPath = Join-Path $temp 'forja.json'
    [ordered]@{
        schema_version=1; id='fixture'; comfyui_root=$comfy; workspace_root=$workspace
        shared_models_root=$modelsRoot; style_catalog=$catalogPath; endpoint='http://127.0.0.1:18188/'
        launch=[ordered]@{ listen='127.0.0.1'; port=18188 }
    } | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $configPath -Encoding Ascii
    & (Join-Path $repo 'scripts\Sync-ForjaStylePresets.ps1') -WorkspaceConfig $configPath | Out-Null
    $syncedSnapshot = Get-Content -Raw -LiteralPath (Join-Path $workspace 'presets\image-style-presets.json') | ConvertFrom-Json
    if (-not $syncedSnapshot.source_catalog_sha256 -or -not $syncedSnapshot.presets_digest_sha256) {
        throw 'style snapshot hashes were not persisted'
    }

    $global:ForjaTestListenerCalls = 0
    $global:ForjaTestInjectRecordRace = $false
    function Get-NetTCPConnection {
        param($LocalPort, $State, $ErrorAction)
        $global:ForjaTestListenerCalls += 1
        if ($global:ForjaTestListenerCalls -gt 1) {
            return [pscustomobject]@{ LocalAddress='127.0.0.1'; OwningProcess=4242 }
        }
    }
    function Start-Process {
        param($FilePath,$ArgumentList,$WorkingDirectory,$WindowStyle,$RedirectStandardOutput,$RedirectStandardError,[switch]$PassThru)
        $fake = [pscustomobject]@{ Id=4242; StartTime=(Get-Date); HasExited=$false; ExitCode=0 }
        $fake | Add-Member -MemberType ScriptMethod -Name Refresh -Value { }
        if ($global:ForjaTestInjectRecordRace) {
            $recordRacePath = Join-Path $workspace 'manifests\latest-launch.json'
            $recordRace = Get-Content -Raw -LiteralPath $recordRacePath | ConvertFrom-Json
            $recordRace.revision = 99
            [IO.File]::WriteAllText($recordRacePath, ($recordRace | ConvertTo-Json), (New-Object Text.UTF8Encoding($false)))
        }
        return $fake
    }
    function Stop-Process { param($Id,[switch]$Force,$ErrorAction) $global:ForjaTestStoppedOwnedChild = $true }
    function Wait-Process { param($Id,$Timeout,$ErrorAction) }
    function Invoke-WebRequest {
        param($Uri,[switch]$UseBasicParsing,$TimeoutSec)
        return [pscustomobject]@{ StatusCode=200 }
    }
    . (Join-Path $repo 'scripts\Start-ForjaComfyWorkspace.ps1') -ConfigPath $configPath -Launch | Out-Null
    $launchRecordResult = Get-Content -Raw -LiteralPath (Join-Path $workspace 'manifests\latest-launch.json') | ConvertFrom-Json
    if ($launchRecordResult.state -ne 'ready' -or $launchRecordResult.pid -ne 4242 -or -not $launchRecordResult.launch_nonce) {
        throw 'mocked launch did not reach owned readiness'
    }

    $global:ForjaTestListenerCalls = 0
    $global:ForjaTestInjectRecordRace = $true
    $global:ForjaTestStoppedOwnedChild = $false
    try {
        & (Join-Path $repo 'scripts\Start-ForjaComfyWorkspace.ps1') -ConfigPath $configPath -Launch | Out-Null
        throw 'record race did not fail launch'
    } catch {
        if ([string]$_ -notmatch 'revision conflict') { throw }
    }
    if (-not $global:ForjaTestStoppedOwnedChild) { throw 'spawned child was orphaned after record failure' }

    'FORJA_COMFY_LIFECYCLE_PASS utf8=true cas=true concurrent=true paths=true pid_reuse=true ps5_wait=true loopback=true readiness=true'
} finally {
    Remove-Item -LiteralPath $temp -Recurse -Force
}
