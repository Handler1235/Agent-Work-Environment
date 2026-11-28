# Register optional Providers

AWE ships the file Provider and a local usage collector. Optional Windows, Web, project-navigation, and command Providers are separately installed tools. Acquire the exact Provider and all of its dependencies from authorized sources.

1. Copy `providers.example.json` to a local file outside the source release.
2. Keep only the Providers that you have installed. Replace each example path with the absolute path of the correct local file and each all-zero digest with its SHA-256.
3. Pass `--providers <local-file>` to `deploy/portable.py ... install` or `stage`. For a later release, an omitted `--providers` inherits the active registration. An explicit empty list removes optional Providers from the new binding while older tasks retain their original binding.
4. Use `doctor TOOL` to compare the Provider dependencies with their pins. Use `resolve TOOL --task TASK.json` for the exact invocation recipe.

~~~powershell
(Get-FileHash -Algorithm SHA256 -LiteralPath $knownProviderPath).Hash.ToLowerInvariant()
~~~

A registration is `{"schema":"awe.providers/v1","providers":[...]}`. Each item declares its ID, name, mode, absolute pinned entry, and whether it uses task scope. `args` is an argument vector. A path locator in that vector has the same fields as `entry`. `{"task":"web"}` substitutes this task's Web state path, while `instance` selects the task-specific Windows instance. `env` similarly maps variable names to task fields. `dependencies` is a list of pinned files. Optional `docs` are local pinned documents. A `node-module` Provider also declares its pinned module, and the calling agent handles the module's documented contract.

Use the Provider's actual installation and variant. The examples describe the two WUIL CLI shapes tested on one Windows workstation using independently installed runtimes. They do not install those Providers. Non-WUIL tools require their own supplied recipe and verification. For a separately installed Codex CLI, use the executable and flags that your host permits. The MXC-backed command tests do not certify a full Chromium workflow under MXC.

AWE launches its bound Node executable for discovery and task operations. Portable activation checks the local Node, Python and external Provider byte pins. Portable bootstrap rechecks the bound Node executable. A resolved Provider invocation remains direct. Keep the original executables at their original local paths for old tasks and rollbacks. In-place edits require rechecking identity and staging a new binding, with the original version still available to old tasks.
