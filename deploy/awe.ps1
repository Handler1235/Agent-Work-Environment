# Resolve an immutable AWE release and invoke its local launcher.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$entryArgs = [System.Collections.Generic.List[string]]::new()
foreach ($arg in $args) { $entryArgs.Add([string]$arg) }
$install = [IO.Path]::GetFullPath($PSScriptRoot)
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$versionPattern = '^[a-z][a-z0-9-]{2,79}\z'
$shaPattern = '^[0-9a-f]{64}\z'

function Assert-PlainPath([string]$Path) {
    $cursor = [IO.Path]::GetFullPath($Path)
    while ($cursor) {
        if ([IO.File]::GetAttributes($cursor) -band [IO.FileAttributes]::ReparsePoint) {
            throw 'PATH_REPARSE_POINT: Expected a regular directory or file.'
        }
        $next = [IO.Path]::GetDirectoryName($cursor)
        if (-not $next -or $next -eq $cursor) { break }
        $cursor = $next
    }
}

function Read-Bytes([string]$Path) {
    Assert-PlainPath $Path
    $stream = [IO.File]::Open($Path, 'Open', 'Read', 'Read, Delete')
    try {
        $buffer = [byte[]]::new(65537)
        $count = 0
        while ($count -lt $buffer.Length) {
            $read = $stream.Read($buffer, $count, $buffer.Length - $count)
            if (-not $read) { break }
            $count += $read
        }
        if ($count -gt 65536) { throw 'DEPLOYMENT_METADATA_LIMIT: Expected a file no larger than 64 KiB.' }
        $result = [byte[]]::new($count)
        [Array]::Copy($buffer, $result, $count)
        return ,$result
    } finally { $stream.Dispose() }
}

function Get-Digest([byte[]]$Bytes) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    try { return [BitConverter]::ToString($algorithm.ComputeHash($Bytes)).Replace('-', '').ToLowerInvariant() }
    finally { $algorithm.Dispose() }
}

function Read-Object([byte[]]$Bytes) {
    $value = ConvertFrom-Json -InputObject $utf8.GetString($Bytes)
    if ($value -isnot [pscustomobject]) { throw 'DEPLOYMENT_INVALID: Expected a UTF-8 JSON object.' }
    return $value
}

function Find-Option([string]$Name) {
    $result = $null
    for ($index = 0; $index -lt $entryArgs.Count; ++$index) {
        $part = $entryArgs[$index]
        if (-not $part.StartsWith('--') -or $part -ceq '--help') { continue }
        if ($part -ceq $Name) {
            if ($null -ne $result -or $index + 1 -ge $entryArgs.Count -or $entryArgs[$index + 1].StartsWith('--')) {
                throw "INVALID_ARGS: Expected exactly one value for $Name."
            }
            $result = [pscustomobject]@{ Index = $index; Value = $entryArgs[$index + 1] }
        }
        $index++
    }
    return $result
}

try {
    if ((Find-Option '--bindings')) {
        throw 'INVALID_ARGS: A deployed binding is read from the immutable release. Use the original entry for v1 overrides.'
    }
    $task = Find-Option '--task'
    $state = Find-Option '--state-root'
    $work = Find-Option '--work-id'
    if ($work) {
        if ($task -or -not $state -or $work.Value -cnotmatch '^work-[0-9a-f]{32}\z' -or
            $state.Value -notmatch '^(?:[A-Za-z]:[\\/]|\\\\[^\\]+\\[^\\]+\\)') {
            throw 'INVALID_ARGS: Use --state-root ABSOLUTE --work-id work-ID or --task FILE.'
        }
        $taskFile = Join-Path (Join-Path $state.Value $work.Value) 'task.json'
        if ($state.Index -gt $work.Index) { $entryArgs.RemoveRange($state.Index, 2); $entryArgs.RemoveRange($work.Index, 2) }
        else { $entryArgs.RemoveRange($work.Index, 2); $entryArgs.RemoveRange($state.Index, 2) }
        $entryArgs.Add('--task')
        $entryArgs.Add([IO.Path]::GetFullPath($taskFile))
    } elseif ($task) {
        if ($state) { throw 'INVALID_ARGS: Use one task locator.' }
        $taskFile = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($task.Value)
        $entryArgs[$task.Index + 1] = $taskFile
    } else { $taskFile = $null }

    $deployment = Read-Object (Read-Bytes (Join-Path $install 'deployment.json'))
    if ($deployment.schema -cne 'awe.deployment/v1' -or
        $deployment.host_installation -isnot [string] -or -not $deployment.host_installation -or
        $deployment.installation_id -cnotmatch '^[a-z][a-z0-9-]{1,31}-[0-9a-f]{32}\z') {
        throw 'DEPLOYMENT_INVALID: Expected a staged AWE deployment.'
    }
    if ($deployment.machine -ine [Environment]::MachineName) {
        throw 'MACHINE_MISMATCH: This installation belongs to another Windows host.'
    }

    $currentReleaseSha = $null
    if ($taskFile) {
        if (-not [IO.File]::Exists($taskFile)) { throw 'TASK_FILE_MISSING: The specified task file is absent.' }
        $taskData = Read-Object (Read-Bytes $taskFile)
        if ($taskData.schema -ceq 'awe.task/v1') {
            throw 'LEGACY_TASK_REQUIRES_ORIGINAL_ENTRY: Use the original v1 entry and task layout.'
        }
        if ($taskData.schema -cne 'awe.task/v2' -or $taskData.installation_id -cne $deployment.installation_id -or
            $taskData.machine -ine $deployment.machine -or $taskData.work_id -cnotmatch '^work-[0-9a-f]{32}\z') {
            throw 'TASK_INSTALLATION_MISMATCH: The selected task does not belong to this deployment.'
        }
        $version = $taskData.installation_version
        $bindingSha = $taskData.binding_sha256
    } else {
        $pointer = Join-Path $install 'current.json'
        try { $currentRaw = Read-Bytes $pointer }
        catch {
            if (-not [IO.File]::Exists($pointer)) {
                throw 'CURRENT_NOT_SET: Stage and activate a version first.'
            }
            throw
        }
        $current = Read-Object $currentRaw
        if ($current.schema -cne 'awe.current/v1' -or $current.installation_id -cne $deployment.installation_id -or
            $current.machine -ine $deployment.machine -or $current.release_sha256 -cnotmatch $shaPattern) {
            throw 'CURRENT_INVALID: Current does not identify a staged release.'
        }
        $version = $current.version
        $bindingSha = $current.binding_sha256
        $currentReleaseSha = $current.release_sha256
    }
    if ($version -isnot [string] -or $bindingSha -isnot [string] -or
        $version -cnotmatch $versionPattern -or $bindingSha -cnotmatch $shaPattern) {
        throw 'BINDING_IDENTITY_MISMATCH: Invalid release ID or immutable binding digest.'
    }
    $release = Join-Path $install ('versions/' + $version)
    $manifestPath = Join-Path $release 'manifest.json'
    if (-not [IO.File]::Exists($manifestPath)) { throw 'RELEASE_MISSING: The selected original release is missing.' }
    $manifestRaw = Read-Bytes $manifestPath
    if ($currentReleaseSha -and (Get-Digest $manifestRaw) -cne $currentReleaseSha) {
        throw 'RELEASE_IDENTITY_MISMATCH: Current release manifest differs from its digest.'
    }
    $manifest = Read-Object $manifestRaw
    if ($manifest.schema -cne 'awe.release/v1' -or $manifest.version -cne $version -or
        $manifest.machine -ine $deployment.machine -or $manifest.installation_id -cne $deployment.installation_id -or
        $manifest.binding_sha256 -cne $bindingSha) {
        throw 'BINDING_IDENTITY_MISMATCH: The selected binding differs from its release manifest.'
    }
    $bindingPath = Join-Path $install ('bindings/' + $bindingSha + '.json')
    if (-not [IO.File]::Exists($bindingPath)) { throw 'BINDING_MISSING: The selected original binding is missing.' }
    $bindingRaw = Read-Bytes $bindingPath
    if ((Get-Digest $bindingRaw) -cne $bindingSha) {
        throw 'BINDING_IDENTITY_MISMATCH: The immutable binding differs from its digest.'
    }
    $binding = Read-Object $bindingRaw
    if ($binding.schema -cne 'awe.bindings/v1' -or $binding.machine -ine $deployment.machine -or
        $binding.installation -cne $deployment.host_installation -or $binding.toolkit -cne $manifest.toolkit) {
        throw 'BINDING_IDENTITY_MISMATCH: The selected binding disagrees with the staged installation.'
    }

    $entry = Join-Path $release 'src/awe.mjs'
    if ($binding.toolkit) {
        if ($binding.toolkit -cnotmatch '^components/wuil-[0-9a-f]{24}\z') {
            throw 'BINDING_IDENTITY_MISMATCH: The Toolkit path differs from its expected layout.'
        }
        $node = Join-Path (Join-Path $install $binding.toolkit) 'components/web/runtime/node.exe'
    } else {
        $node = $binding.runtime.node.path
        if ($node -isnot [string] -or -not [IO.Path]::IsPathFullyQualified($node) -or
            $binding.runtime.node.sha256 -cnotmatch $shaPattern) {
            throw 'BINDING_IDENTITY_MISMATCH: Expected a bound local Node executable.'
        }
    }
    if (-not [IO.File]::Exists($entry) -or -not [IO.File]::Exists($node)) {
        throw 'DEPENDENCY_MISSING: The selected release entry or its staged Node is missing.'
    }
    if ((Get-Digest (Read-Bytes $entry)) -cne $manifest.files.'src/awe.mjs') {
        throw 'RELEASE_IDENTITY_MISMATCH: The selected AWE entry differs from its release manifest.'
    }
    Assert-PlainPath $node
    if (-not $binding.toolkit -and
        (Get-FileHash -Algorithm SHA256 -LiteralPath $node).Hash.ToLowerInvariant() -cne $binding.runtime.node.sha256) {
        throw 'RUNTIME_IDENTITY_MISMATCH: Bound local Node bytes changed. Restore the original runtime or stage a new release.'
    }
    # Toolkit bytes are verified when staged/activated. The fixed Toolkit launch
    # checks only bounded binding/source bytes and locates the staged Node binary.
    $overrides = @{
        AWE_DEPLOYMENT_ROOT = $install
        AWE_DEPLOYMENT_ID = $deployment.installation_id
        AWE_DEPLOYMENT_VERSION = $version
        AWE_BINDING_FILE = $bindingPath
        AWE_BINDING_SHA256 = $bindingSha
        AWE_TASK_STATE_ROOT = $deployment.task_state_root
    }
    $previous = @{}
    foreach ($key in $overrides.Keys) { $previous[$key] = [Environment]::GetEnvironmentVariable($key, 'Process') }
    try {
        foreach ($key in $overrides.Keys) {
            [Environment]::SetEnvironmentVariable($key, $overrides[$key], 'Process')
        }
        $forward = $entryArgs.ToArray()
        & $node $entry @forward
        $code = $LASTEXITCODE
    } finally {
        foreach ($key in $previous.Keys) {
            [Environment]::SetEnvironmentVariable($key, $previous[$key], 'Process')
        }
    }
    exit $code
} catch {
    $message = $_.Exception.Message
    $errorCode = 'BOOTSTRAP_ERROR'
    if ($message -cmatch '^([A-Z][A-Z0-9_]+): (.+)') {
        $errorCode = $Matches[1]
        $message = $Matches[2]
    }
    [pscustomobject]@{ status = $errorCode; error = $message } | ConvertTo-Json -Compress
    exit 2
}
