# Engineering closeout recipes

Use these in projects with an existing AWE installation. Keep the project instructions short and open the matching recipe when the task calls for it. After each real run, log the stage that consumed time or failed, then check whether the same recipe helps on a different business object.

## Evidence artifact and registration

Given an input file and an owned output path, use the original file provider or a create-only write to produce the artifact. Read it back and verify the requested fields and original input hash. Only then call the project's existing registration tool. Treat the artifact check and registration receipt as distinct evidence.

On a retry, verify any existing artifact first. If its contents match the expected result, retain its bytes and continue from the missing registration step. If the registration outcome is unknown, query the original receipt before retrying. Preserve a mismatched artifact for review. Reuse the same rules when the host reports a transient error after writing a file.

~~~powershell
# Copy already prepared bytes to an authorized new path.
$reply = (& $Awe resolve files.exact --task $TaskContext) | ConvertFrom-Json
if ($reply.status -ne 'OK' -or $reply.data.mode -ne 'exec') { throw 'Missing file-provider recipe' }
$recipe = $reply.data
$argsForCopy = @($recipe.argv_prefix) + @('copy', $PreparedArtifact, '--output', $NewArtifact)
$expected = (Get-FileHash -LiteralPath $PreparedArtifact).Hash
if (!(Test-Path -LiteralPath $NewArtifact -PathType Leaf)) {
    Push-Location -LiteralPath $recipe.cwd
    try {
        & $recipe.executable @argsForCopy
        if ($LASTEXITCODE -ne 0) { throw 'Read back the copy outcome before retrying' }
    } finally {
        Pop-Location
    }
}
if ((Get-FileHash -LiteralPath $NewArtifact).Hash -ne $expected) { throw 'Artifact requires review' }
~~~

Keep the real registration command in the project's own scoped instructions. A registration record is metadata. A successful business write has its own verification.

## Read the three-column ledger

For a project with a verified `files.records` provider, read the CSV header before exploring other files. The fixed parser's contract is exactly `record_id,label,amount` in order, with UTF-8 input without a byte order mark. Select another route or record a mismatch when the header differs. Resolve the pinned recipe and invoke the provider with the source and a new output path.

~~~powershell
if ((Get-Content -LiteralPath $Csv -Encoding utf8 -TotalCount 1) -cne 'record_id,label,amount') {
    throw 'Three-column ledger contract does not match'
}
$reply = (& $Awe resolve files.records --task $TaskContext) | ConvertFrom-Json
if ($reply.status -ne 'OK' -or $reply.data.mode -ne 'exec') { throw 'Missing records-provider recipe' }
$recipe = $reply.data
$argv = @($recipe.argv_prefix) + @($Csv, $NewOutput)
Push-Location -LiteralPath $recipe.cwd
try {
    & $recipe.executable @argv
    if ($LASTEXITCODE -ne 0) { throw 'Records provider failed' }
} finally {
    Pop-Location
}
~~~

Compare the parsed result to the source. Check order, leading zeros, raw decimal strings, Unicode, embedded CRLF, and the exact total. Use the provider documentation for other schema choices.

## Verify reuse

At task closeout, record the native receipt and independent result with the existing usage CLI. Link the feedback note to the relevant task and tool version. On a separate object, compare business correctness, stage failures, calls and output bytes against the earlier route. A successful trial supports its verified scope. Results with mixed costs or verification gaps stay open for another comparison.
