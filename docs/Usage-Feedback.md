# AWE usage and feedback

Run the local collector after a task, when reconciling a missing result, or to import an identified older run. Keep invoking each provider through its own CLI or API. A usage operation reads the supplied evidence and writes a local report or observation. It has no provider execution, retry, or network operation.

## Commands

Use Python 3.11 or later and an existing writable state directory. The directory may be the AWE state root or an authorized workspace directory when a restricted host only allows writes inside that workspace. An explicitly named task file may belong to another readable state directory. Its original directory layout, recorded version and binding identify the work.

~~~powershell
python -B usage/awe_usage.py --state-root $state collect --project engineering --task $task --codex-events $events --web-receipt $receipt
python -B usage/awe_usage.py --state-root $state report --project engineering --origin live --provider web --format markdown
python -B usage/awe_usage.py --state-root $state feedback --project engineering --category docs --note 'Add the resolved receipt recovery example.'
python -B usage/awe_usage.py --state-root $state export --project engineering --format json --output usage-feedback.json
~~~

The state directory receives one immutable JSON file per observation under `usage/events/`. The report reads the selected local journal. `--from` and `--to` bound an interval using the original observation timestamp when available and the collection timestamp otherwise. Dates mean UTC midnight. Other filters select project, origin, provider, capability, version and error. `report --events` includes the local observation history. `export` returns aggregate data with fixed labels. Reports written with `--output` create a new file.

Use `--origin historical` for prior acceptance or earlier work and `--origin synthetic` for fixtures. `live` is the default for current work. With no task, pass `--version` and `--binding` when they are known, and select an optional `--session` to retain a stable run identity. Reuse the same session label when importing the same run. Use distinct labels for separate source runs of the same Codex thread or for different unbound Web sessions. Native Codex streams identify items by thread and item ID and turns by ordinal within the stream. A session label makes the run boundary explicit when a thread is reused.

## Registered task adoption

Use the task ID assigned at handoff before choosing the tool route. Register all tasks in the selected cohort, including tasks handled by other tools. Use the same project, ID and origin for closeout. Closeouts record a reviewed determination with an explicit source file. Supply the evidence for an actual call to a provider for `used`, or the completed alternative route with confirmed non-use for `not-used`. Discovery, a resolved recipe and a failed evidence import leave usage uncertain. A provider receipt and the independently verified business result can support different determinations.

~~~powershell
python -B usage/awe_usage.py --state-root $state task-start --project engineering --id $taskId
python -B usage/awe_usage.py --state-root $state task-close --project engineering --id $taskId --usage used --verification verified --evidence $reviewReceipt
python -B usage/awe_usage.py --state-root $state task-report --project engineering --format markdown
~~~

The task ledger is local under `usage/tasks/`. It saves the scoped task reference and source digest, and preserves late and conflicting observations. Repeat handoff and identical closeout records are idempotent. Verify a missing receipt by using the original provider reference. Once evidence is available, append another closeout. Keep the ordinary `collect` operation for detailed command, receipt and cost data from the same task.

`task-report` defaults to the live origin and filters the intake time with `--from` and `--to` in UTC. The report includes closeouts available at report time. Given U used, N confirmed non-use, and X unknown among T registered tasks, it reports an adoption interval from U/T to (U+X)/T and determinate coverage of (U+N)/T. Conflicting determinations stay unknown. Empty or damaged cohorts have unknown ratios. The figures describe the registered cohort. Aggregate `export` continues to cover the original journal observations. See the [project recipes](USE01-Recipes.md) for two first-use experiments.

## Evidence and coverage

| Input | Native source | What the collector measures |
| --- | --- | --- |
| `--task` | An AWE v2 task and JSON references directly in its provider reference directory | Work, version, binding and named source links. The links appear as references and stay separate from execution counts. |
| `--codex-events` | Original noninteractive Codex JSONL | Native command lifecycle, terminal exit outcome, UTF-8 size of measured aggregated output, and actual token usage from terminal turn records. Each command is a Codex shell envelope. Separate provider measurements may describe a call inside it. |
| `--codex-run` | Host wrapper receipt with one thread, terminal state, exit code and wall time | End-to-end CLI wall time as a session metric. Use the session label of the paired original JSONL when one is supplied. |
| `--web-receipt` | A Web CLI response or Broker record with `id`, `phase`, and `result` | Original request, native status, reported dispatch/effect, and reported Broker execution time. The size of the receipt file is excluded from tool output metrics. |
| `--windows-events` | Scoped Windows JSONL records with `request`, `response`, `command` and `instance` | Identity-matched command receipts plus explicit `cli_ms` and `stdout_bytes` when captured. |
| `--windows-receipt` | Single Windows response with `request_id`, `op` and `status` | Native result and reported action effect. Use a consistent explicit session label to pair receipt and runner records. |
| `--file-receipt` | File command response with `status`, `command` and `source` | Measured provider operation. A repeated identical receipt without a native request ID is indistinguishable within the same scope. |
| `--observation` | Explicit `awe.usage-observation/v1` JSON | Evidence of discovery, resolution, effect, or independent verification supplied by the collector. Keep the original verification result separately. |

Supply only the source files belonging to the selected work. Each flag can be repeated. A missing, unreadable, or partially formed source adds a coverage gap. Preserve the earlier source result after a failure and import any later receipt with the same scope and session. Usage has no automatic scan of sessions, linked source files, or unrelated projects.

An explicit observation has a provider from `awe`, `codex`, `web`, `windows`, or `file`, a `phase` from `discovered`, `resolved`, `effect`, or `verification`, and a known `operation`. Effect and verification require `original_request_id`. Use actual source evidence to assign the relevant status. Keep independent verification separate from a provider's returned result. Example of an explicit observation after independent comparison

~~~json
{
  "schema": "awe.usage-observation/v1",
  "provider": "web",
  "phase": "verification",
  "operation": "exec",
  "original_request_id": "request-from-the-original-response",
  "verification_status": "VERIFIED"
}
~~~

## Event contract

An `awe.usage/v1` observation includes the event identity, a correlation hash, supplied origin, timestamps, scope, provider and operation, source layout and hash, execution/effect/verification statuses, available measurements and coverage label. Request, thread, session, installation, command and source path references are hashed. The source digest covers the exact supplied JSON document or JSONL record. `observed_at` is null when native evidence has no timestamp. `recorded_at` is the first local collection time.

Within a scope, re-importing the same native phase and original digest reuses its event identity even if the source is copied to another path. A changed digest can add a later observation. The report counts one execution per visible correlation and prefers a terminal observation over a pending snapshot. The observation history retains both. Projects, work, versions, bindings and explicit native session boundaries define distinct scopes.

Execution status, effect status and independent verification remain separate. `NOT_EXECUTED` identifies a known command provisioning refusal or an explicitly reported pre-dispatch failure. Some provider errors describe a command that did run. `observed_tool_call` describes the provider-level activity evidenced by the source. `effect_status` retains explicit provider statuses such as `POSTCONDITION_OBSERVED` and `FILE_PERSISTED`. Missing metrics remain null.

Measurements retain their collection scope. CLI wall time and Broker execution time have separate distributions. Codex turn totals retain input, cached input, cache writes, output and reasoning tokens individually. The values come from observed turns, with a sample count for each field. Counts provide no unit price or cost estimate. Repeated command fingerprints and version distributions help a reviewer find supporting observations.

Collection errors have a separate exit status. Re-run the collector against the original source when recovering usage data. The original operation stays in its provider's recovery flow.

## Local feedback

Submit short task-related notes about gaps, repeated exploration, alternatives, reuse, documentation, interfaces, skills, performance or recovery. Use a single line without secrets, links or private paths. The journal contains the explicit local note. Export includes feedback category counts and aggregate usage, excludes notes, project labels, paths, IDs, hashes, commands, prompts and business results. Review the export file before choosing to share it.

## Verification

Run `python -B tests/usage_contract.py` from the source tree. These tests use synthetic source records. Use a separate journal and historical origin when verifying against bounded original receipts from prior acceptance.
