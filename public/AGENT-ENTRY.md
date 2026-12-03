# AWE task and provider entry

The stable launcher reports the selected version and immutable binding. Prepare a task with `task prepare --business-root DIR --from SPEC.json`. The project root is explicit. The local spec requires a goal and authorization_ref, and may contain input_refs.

Use `resolve TOOL --task TASK.json` to get the executable and argument prefix. Run that Provider directly with its own arguments and returned working directory and environment. Keep the Provider's original receipt and request ID. Use `task link --task TASK.json --from REF.json` to associate an existing receipt. Resolve describes a call; it does not execute a Provider.

Resume an existing task by its explicit task file or by `--state-root DIR --work-id ID`. The task selects its original version, including after a default switch or withdrawal.

The built-in file Provider performs explicit local reads and writes. It never replaces an existing output. Optional Providers use binaries that the operator separately installs and pins. Their event and failure semantics come from those Providers.

Use the `usage_cli` returned by `env` for local usage evidence. Run the selected script with Python 3.11+ and `--help`.

For task adoption reporting, use the local usage CLI's task-start, task-close and task-report commands with the existing handoff ID.
