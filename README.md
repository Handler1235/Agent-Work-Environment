# Agent Work Environment

AWE gives a Windows engineering workspace short, explicit recipes for local files, task state and optional tools. An agent chooses the action. The original provider executes it directly and keeps its native request and outcome. Use the local journal to collect evidence after a task or when reconciling a failure.

[简体中文](README.zh-CN.md) · [Project entry](public/AGENT-ENTRY.md) · [Usage journal](docs/Usage-Feedback.md) · [Licenses and external components](THIRD_PARTY_NOTICES.md)

## Quick start

Use Windows, Python 3.11 or newer, Node.js 24 LTS, and PowerShell 7. Install these from their official sources. This source archive does not bundle them. You can use local exact-byte file operations with no optional providers.

In a PowerShell 7 session at the extracted source directory, choose two distinct, absent directories. The parent directories must exist. This example uses a separate installation in the current account's local application data.

~~~powershell
$install = Join-Path $env:LOCALAPPDATA 'AWE-example'
$state = Join-Path $env:LOCALAPPDATA 'AWE-example-tasks'
$node = (Get-Command node.exe).Source
$python = (Get-Command python.exe).Source
python -B deploy/portable.py --root $install install --state-root $state --node $node --python $python
$awe = Join-Path $install 'awe.ps1'
& $awe env
& $awe list
~~~

Create a UTF-8 task spec with a goal and an authorization reference. A task binds the current version, installation, business directory and state root. Use the context path printed by prepare to resume it.

~~~powershell
$project = (Get-Location).Path
$spec = Join-Path $project 'request.json'
'{"goal":"Check a local file","authorization_ref":"Owned engineering fixture"}' |
  Set-Content -LiteralPath $spec -Encoding utf8NoBOM
$task = ((& $awe task prepare --from $spec --business-root $project) | ConvertFrom-Json).data
& $awe task show --task $task.paths.context
$recipe = ((& $awe resolve files.exact --task $task.paths.context) | ConvertFrom-Json).data
~~~

Call the recipe directly. Use its executable, argv prefix, environment and working directory. For the bundled file provider, append the operation and its own arguments. For example, copy a known source to a new artifact path.

~~~powershell
$argv = @($recipe.argv_prefix) + @('copy', $sourcePath, '--output', $destinationPath)
Push-Location -LiteralPath $recipe.cwd
try { & $recipe.executable @argv } finally { Pop-Location }
~~~

A recipe describes a capability. Its existence does not establish a provider call or an effect. When an outcome is unknown, use the original provider ID and an independent readback before considering another action.

## Engineering workspace discovery

Put a short project-level Skill under the workspace's own .agents/skills directory, using the [example](public/skill/SKILL.md). In the project's instructions, record the absolute path of that workspace's chosen AWE installation entry. Enable project-level discovery only in workspaces you explicitly onboard.

## Version maintenance and recovery

Run the installer from the candidate source you intend to use. The status command reports the installation ID, current pointer digest and selected version manifest digest. Commands that change the default require the current digest you observed.

~~~powershell
python -B deploy/portable.py --root $install status --verify
python -B deploy/portable.py --root $install stage --installation-id $id --version next-version
python -B deploy/portable.py --root $install switch --installation-id $id --version next-version --expected-sha256 $currentSha --release-sha256 $targetSha
~~~

Use disable to withdraw the default and rollback to select a retained version. After withdrawal, the expected current digest for rollback is ABSENT. Keep versions and bindings referenced by active tasks or unresolved effects. Resume with the original task context even when the default points to another release.

## Usage feedback

Use the versioned Python usage CLI and an explicit existing state root. On task closeout, supply only the native receipts or JSONL files you want collected. The journal records evidence and metrics separately from independent verification. Its reports may have partial coverage. The aggregate export is local and can be reviewed for a voluntary report. See the [journal contract and options](docs/Usage-Feedback.md).

~~~powershell
$selection = ((& $awe env) | ConvertFrom-Json).data
$journal = $selection.usage_cli
python -B $journal --state-root $state report --format markdown
python -B $journal --state-root $state export --format json
~~~

## Optional providers and verified boundaries

Use the [Provider guide](public/PROVIDERS.md) and [manifest example](public/providers.example.json) to register locally installed providers. Use the provider's own release, private configuration, documentation and license. Explicit local paths and pinned hashes identify the installation. Windows UIA and native Web workflows have been tested with specific privately installed providers on the same Windows host. These providers are separate from the basic public source smoke test.

A subset of local Codex file and materials tasks has been validated using an explicitly selected MXC backend. The tested nested default Registered Core path and new Chromium/Web under MXC remain outside the verified scope. Native Web outside that context has its own verified workflow. See [Windows sandbox documentation](https://learn.chatgpt.com/docs/windows/windows-sandbox) for your host. Choose a supported runner without loosening its managed restrictions.

## Build and test

From the public source tree run python -B tests/public_smoke.py on Windows. It needs Node.js, Python and PowerShell. The smoke test isolates installation, state and business paths, and exercises native JSONL collection, deduplication and aggregate export without a model session. The release assets contain the same source plus a checksum manifest. See [contributing](CONTRIBUTING.md) and [changelog](CHANGELOG.md).
