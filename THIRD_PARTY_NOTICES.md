# Supply and licensing boundaries

This release contains the original AWE source, documentation, and synthetic tests under the MIT license. The release archive contains no vendor binaries, browser distributions, private bindings, service software, or historical runtime receipts.

| Component | Role | Distribution |
| --- | --- | --- |
| Python 3.11+ | Installer, file operations and journal | Install separately under the [Python Software Foundation License](https://docs.python.org/3/license.html). |
| Node.js 24 LTS | Local task and capability engine | Install separately from [Node.js](https://nodejs.org/). The [Node.js license file](https://github.com/nodejs/node/blob/main/LICENSE) contains additional dependency notices. |
| PowerShell 7 | Windows task entry | Install separately from [PowerShell](https://github.com/PowerShell/PowerShell). |
| Windows UI, Web, Codex and navigation providers | Optional user-supplied installations | Check the provider's terms and version before use or redistribution. AWE supplies a binding interface. |
| GitHub Actions | CI only | The workflow references actions/checkout, actions/setup-python and actions/setup-node by exact commit. No Action implementation is packaged. |

Existing Windows and Web integration work used specific Windows UIA and browser providers. WinAppCli and Windows Computer Use Pro, Playwright Core, Readability, Turndown, Domino, and the related .NET, Rust and browser runtime components remain outside this release. The AWE license applies to the files distributed here. If a separate provider is later redistributed, its source, binaries, dependencies and notices must be reviewed for that package.
