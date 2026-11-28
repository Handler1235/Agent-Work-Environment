import { createHash, randomUUID } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, realpathSync, statSync, writeFileSync } from 'node:fs';
import { hostname, platform } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const taskRoot = path.join(root, 'tasks');
const taskSchema = 'awe.task/v1';
const deployedTaskSchema = 'awe.task/v2';
const digestPattern = /^[a-f0-9]{64}$/;
const installIdPattern = /^[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}$/;
const idPattern = /^work-[0-9a-f]{32}$/;
const sha = value => createHash('sha256').update(value).digest('hex');
const record = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const text = (value, limit = 4096) => typeof value === 'string' && value.length > 0 && value.length <= limit;

class AWEError extends Error {
  constructor(code, message, details) {
    super(message);
    this.code = code;
    this.details = details;
  }
}

function requireValue(condition, code, message, details) {
  if (!condition) throw new AWEError(code, message, details);
}

function shortJSON(file, bound = false) {
  try {
    requireValue(statSync(file).isFile() && statSync(file).size <= 65536,
      'INPUT_LIMIT', 'Use a JSON file no larger than 64 KiB.');
    const bytes = readFileSync(file);
    requireValue(bytes.length <= 65536, 'INPUT_LIMIT', 'Use a JSON file no larger than 64 KiB.');
    const data = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes));
    return bound ? { data, digest: sha(bytes) } : data;
  } catch (error) {
    if (error instanceof AWEError) throw error;
    if (error.code === 'ENOENT') throw new AWEError('FILE_MISSING', 'The selected file is absent.', { file });
    throw new AWEError('INVALID_INPUT', 'Could not read the selected UTF-8 JSON file.', { file });
  }
}

function inside(parent, child) {
  const relative = path.relative(parent, child);
  return !!relative && relative !== '..' && !relative.startsWith('..' + path.sep) && !path.isAbsolute(relative);
}

function deploymentContext(selected) {
  const env = process.env;
  if (!env.AWE_DEPLOYMENT_ROOT) return null;
  requireValue(!selected, 'BINDING_OVERRIDE_FORBIDDEN', 'A deployed entry uses its selected immutable binding.');
  const installation = env.AWE_DEPLOYMENT_ROOT;
  const version = env.AWE_DEPLOYMENT_VERSION;
  const id = env.AWE_DEPLOYMENT_ID;
  const digest = env.AWE_BINDING_SHA256;
  requireValue(path.isAbsolute(installation) && installIdPattern.test(version ?? '') &&
    installIdPattern.test(id ?? '') && digestPattern.test(digest ?? ''),
  'DEPLOYMENT_INVALID', 'Expected a binding identity from the stable launch entry.');
  const file = path.join(installation, 'bindings', digest + '.json');
  requireValue(env.AWE_BINDING_FILE && samePath(env.AWE_BINDING_FILE, file) &&
    samePath(physicalPath(installation, 'DEPLOYMENT_INVALID'), installation) &&
    samePath(physicalPath(file, 'BINDING_MISSING'), file) &&
    samePath(root, path.join(installation, 'versions', version)) &&
    samePath(physicalPath(root, 'DEPLOYMENT_INVALID'), root),
  'DEPLOYMENT_INVALID', 'The selected release or binding is outside its installed layout.');
  return { root: installation, version, id, digest, file };
}

function physicalPath(value, code) {
  try {
    return realpathSync.native(value);
  } catch {
    throw new AWEError(code, 'The selected path is missing or unreadable.', { path: value });
  }
}

function sourceBinding() {
  const config = path.join(root, 'config');
  const selector = path.join(config, 'bindings.location');
  if (!existsSync(selector)) return path.join(config, 'bindings.local.json');
  const name = readFileSync(selector, 'utf8').trim();
  requireValue(/^[a-zA-Z0-9_.-]+\.json$/.test(name),
    'BINDING_INVALID', 'The source binding selector must name a local JSON file.');
  return path.join(config, name);
}

function readBindings(selected) {
  const deployment = deploymentContext(selected);
  const file = deployment?.file ?? (selected ? path.resolve(selected) : sourceBinding());
  if (selected) requireValue(inside(realpathSync(root), physicalPath(file, 'FILE_MISSING')),
    'OUTSIDE_WORKSPACE', 'A candidate binding override must be in this AWE workspace.');
  const { data, digest } = shortJSON(file, true);
  requireValue(!deployment || deployment.digest === digest,
    'BINDING_IDENTITY_MISMATCH', 'The selected immutable binding bytes changed.', { file });
  if (deployment && data?.toolkit !== undefined && data.toolkit !== null) {
    requireValue(record(data) && text(data.toolkit) && !path.isAbsolute(data.toolkit),
      'BINDING_INVALID', 'The deployed Toolkit must be inside the installation components directory.');
    const expected = path.resolve(deployment.root, data.toolkit);
    requireValue(inside(path.join(deployment.root, 'components'), expected) &&
      samePath(physicalPath(expected, 'DEPENDENCY_MISSING'), expected),
    'BINDING_INVALID', 'The deployed Toolkit resolves outside the installed components.');
    data.toolkit = expected;
  }
  requireValue(record(data) && data.schema === 'awe.bindings/v1' && typeof data.machine === 'string' &&
    Array.isArray(data.categories) && Array.isArray(data.tools),
  'BINDING_INVALID', 'Expected an AWE v1 binding file.');
  const observed = { machine: hostname().toUpperCase(), platform: platform() };
  requireValue(observed.platform === 'win32' && observed.machine === data.machine.toUpperCase(),
    'MACHINE_MISMATCH', 'This deployment binding belongs to a different machine.',
    { expected: data.machine, ...observed });
  return { data, file, digest, observed, deployment };
}

function filePath(binding, locator) {
  if (locator.root === 'awe') return path.join(root, locator.path);
  if (locator.root === 'toolkit') {
    requireValue(binding.toolkit, 'DEPENDENCY_MISSING', 'This binding has no installed Toolkit.');
    return path.join(binding.toolkit, locator.path);
  }
  requireValue(locator.root === 'absolute' && path.isAbsolute(locator.path),
    'BINDING_INVALID', 'Tool location must be absolute or relative to a declared root.');
  return locator.path;
}

function catalog(current) {
  return { schema: 'awe.catalog/v1', machine: current.observed.machine, binding_sha256: current.digest,
    categories: current.data.categories };
}

function toolFor(current, toolId) {
  const tool = current.data.tools.find(item => item.id === toolId);
  requireValue(tool, 'ABILITY_NOT_FOUND', 'Use list to find a registered exact capability ID.', { id: toolId ?? null });
  return tool;
}

function requireBound(tool) {
  requireValue(tool.entry, tool.status ?? 'UNAVAILABLE', tool.limits ?? 'There is no executable binding for this capability.',
    { id: tool.id });
}

function dependencyFiles(current, tool) {
  return [tool.entry, ...(tool.dependencies ?? [])].map(item => ({
    path: filePath(current.data, item), expected_sha256: item.sha256 ?? null
  }));
}

function checkLocalFiles(files, digestFiles = false) {
  return files.map(file => {
    if (!existsSync(file.path) || !statSync(file.path).isFile()) return { ...file, status: 'DEPENDENCY_MISSING' };
    if (!digestFiles || !file.expected_sha256) return { ...file, status: 'PRESENT' };
    const actual_sha256 = sha(readFileSync(file.path));
    return { ...file, actual_sha256, status: actual_sha256 === file.expected_sha256 ? 'MATCH' : 'IDENTITY_MISMATCH' };
  });
}

function taskPaths(workId, storage = taskRoot) {
  const home = path.join(storage, workId);
  return {
    home, context: path.join(home, 'task.json'), work: path.join(home, 'workspace'),
    inputs: path.join(home, 'inputs'), artifacts: path.join(home, 'artifacts'), refs: path.join(home, 'provider-references'),
    windows: path.join(home, 'state', 'windows'), web: path.join(home, 'state', 'web')
  };
}

function samePath(a, b) {
  return path.relative(path.resolve(a), path.resolve(b)) === '';
}

function directoryPath(value, code) {
  requireValue(text(value) && path.isAbsolute(value), code, 'Use an explicit absolute directory path.');
  const physical = physicalPath(value, code);
  requireValue(samePath(value, physical) && statSync(physical).isDirectory(), code,
    'Use an existing physical directory, without a path alias or reparse point.', { path: value });
  return physical;
}

function taskRoots(deployment, business, storage) {
  const businessRoot = directoryPath(business, 'BUSINESS_ROOT_INVALID');
  const stateRoot = directoryPath(storage, 'TASK_STATE_ROOT_INVALID');
  requireValue(!samePath(businessRoot, stateRoot) && !inside(stateRoot, businessRoot) &&
    [businessRoot, stateRoot].every(item => !samePath(item, deployment.root) &&
      !inside(deployment.root, item) && !inside(item, deployment.root)),
  'TASK_ROOTS_OVERLAP', 'Keep business and task storage separate from the installation; task storage may be inside the business root.');
  return { businessRoot, stateRoot };
}

function initializeTask(paths) {
  mkdirSync(paths.home);
  for (const directory of [paths.work, paths.inputs, paths.artifacts, paths.refs, paths.windows, paths.web])
    mkdirSync(directory, { recursive: true });
}

function prepareTask(current, file, flags) {
  const spec = shortJSON(file);
  const deployed = current.deployment;
  const authorization = deployed ? spec?.authorization_ref ?? spec?.authorization : spec?.authorization;
  const inputs = deployed && spec?.input_refs !== undefined ? spec.input_refs :
    spec?.input_paths === undefined ? [] : spec.input_paths;
  requireValue(record(spec) && text(spec.goal, 10000) && text(authorization, 10000) &&
    Array.isArray(inputs) && inputs.length <= 32 && inputs.every(v => text(v) && path.isAbsolute(v)) &&
    (!deployed || (!(spec.input_refs !== undefined && spec.input_paths !== undefined) &&
      !(spec.authorization_ref !== undefined && spec.authorization !== undefined))),
  'INVALID_TASK_SPEC', 'Provide a goal, one authorization reference, and optional absolute input references.');
  const work_id = 'work-' + randomUUID().replaceAll('-', '');
  let task;
  if (deployed) {
    const { businessRoot, stateRoot } = taskRoots(deployed, flags['--business-root'],
      flags['--state-root'] ?? process.env.AWE_TASK_STATE_ROOT);
    const paths = taskPaths(work_id, stateRoot);
    task = { schema: deployedTaskSchema, work_id, machine: current.observed.machine,
      installation_id: deployed.id, installation_version: deployed.version, binding_sha256: current.digest,
      business_project_root: businessRoot, task_state_root: stateRoot,
      goal: spec.goal, authorization_ref: authorization, input_refs: inputs,
      provider_refs: { kind: 'append-only-directory', path: paths.refs }, paths };
  } else {
    requireValue(!flags['--business-root'] && !flags['--state-root'], 'DEPLOYMENT_REQUIRED',
      'Use the stable installed entry to prepare a v2 task with separate roots.');
    const paths = taskPaths(work_id);
    task = { schema: taskSchema, work_id, machine: current.observed.machine, project_root: path.resolve(root),
      goal: spec.goal, authorization, input_paths: inputs, paths };
  }
  task.windows_instance = 'awe-' + work_id.slice(5, 21);
  task.created_at = new Date().toISOString();
  const context = Buffer.from(JSON.stringify(task, null, 2) + '\n', 'utf8');
  requireValue(context.length <= 65536, 'INPUT_LIMIT', 'Reduce the task specification so its full context fits 64 KiB.');
  if (!deployed) {
    if (!existsSync(taskRoot)) mkdirSync(taskRoot);
    requireValue(inside(realpathSync(root), realpathSync(taskRoot)), 'OUTSIDE_WORKSPACE',
      'Task storage must stay within the candidate workspace.');
  }
  initializeTask(task.paths);
  writeFileSync(task.paths.context, context, { flag: 'wx' });
  return task;
}

function loadDeployedTask(current, file, task, business) {
  requireValue(task.schema !== taskSchema, 'LEGACY_TASK_REQUIRES_ORIGINAL_ENTRY',
    'Use the original v1 entry and original workspace layout for a v1 task.');
  const deployed = current.deployment;
  requireValue(task.schema === deployedTaskSchema && idPattern.test(task.work_id ?? '') &&
    task.machine === current.observed.machine && task.installation_id === deployed.id &&
    task.installation_version === deployed.version && task.binding_sha256 === current.digest,
  'TASK_BINDING_MISMATCH', 'The task does not match the selected machine, installation, version and binding.');
  const { businessRoot, stateRoot } = taskRoots(deployed, task.business_project_root, task.task_state_root);
  requireValue(!business || samePath(directoryPath(business, 'BUSINESS_ROOT_INVALID'), businessRoot),
    'BUSINESS_ROOT_MISMATCH', 'The task belongs to a different business root.', { expected: businessRoot });
  const expected = taskPaths(task.work_id, stateRoot);
  requireValue(path.isAbsolute(file) && samePath(file, expected.context) &&
    task.windows_instance === 'awe-' + task.work_id.slice(5, 21) &&
    task.provider_refs?.kind === 'append-only-directory' && typeof task.provider_refs?.path === 'string' &&
    samePath(task.provider_refs.path, expected.refs) &&
    Object.entries(expected).every(([name, value]) => typeof task.paths?.[name] === 'string' &&
      samePath(task.paths[name], value) && samePath(physicalPath(value, 'TASK_LAYOUT_MISMATCH'), value) &&
      (name === 'context' ? statSync(value).isFile() : statSync(value).isDirectory())),
  'TASK_LAYOUT_MISMATCH', 'The task paths are missing, aliased or outside the owned task layout.');
  return task;
}

function loadTask(current, file, business) {
  requireValue(text(file), 'TASK_REQUIRED', 'Use --task with a task.json created by task prepare.');
  const task = shortJSON(file);
  if (current.deployment) {
    requireValue(record(task), 'TASK_BINDING_MISMATCH', 'Expected a v2 task context object.');
    return loadDeployedTask(current, file, task, business);
  }
  requireValue(record(task) && task.schema === taskSchema && idPattern.test(task.work_id ?? '') &&
    task.machine === current.observed.machine && typeof task.project_root === 'string' && samePath(task.project_root, root),
  'TASK_MISMATCH', 'This task does not belong to the current machine and candidate project.');
  const expected = taskPaths(task.work_id);
  requireValue(samePath(realpathSync(file), expected.context) &&
    inside(realpathSync(root), realpathSync(expected.home)) &&
    Object.entries(expected).every(([name, value]) => typeof task.paths?.[name] === 'string' &&
      samePath(task.paths[name], value) && (name === 'context' || name === 'home' ||
        inside(realpathSync(expected.home), realpathSync(value)))) &&
    task.windows_instance === 'awe-' + task.work_id.slice(5, 21),
  'TASK_MISMATCH', 'The task file, paths or instance differ from the owned task layout.');
  return task;
}

function linkTask(task, file) {
  const reference = shortJSON(file);
  requireValue(record(reference) && /^[a-z][a-z0-9.-]{0,47}$/.test(reference.provider ?? '') &&
    record(reference.ids) && Object.keys(reference.ids).length >= 1 && Object.keys(reference.ids).length <= 12 &&
    Object.entries(reference.ids).every(([k, v]) => /^[a-z][a-z0-9_]{0,39}$/.test(k) && text(v, 512)) &&
    (reference.receipt === undefined || text(reference.receipt) && path.isAbsolute(reference.receipt)),
  'INVALID_REFERENCE', 'Provide a provider and original provider IDs as strings, with an optional absolute receipt path.');
  const link = path.join(task.paths.refs, reference.provider + '-' + randomUUID() + '.json');
  writeFileSync(link, JSON.stringify({ provider: reference.provider, ids: reference.ids,
    receipt: reference.receipt ?? null, work_id: task.work_id,
    ...(task.schema === deployedTaskSchema && { installation_id: task.installation_id,
      installation_version: task.installation_version, binding_sha256: task.binding_sha256 }),
    recorded_at: new Date().toISOString() }, null, 2) + '\n', { flag: 'wx', encoding: 'utf8' });
  return { work_id: task.work_id, reference: link };
}

function recipe(current, tool, task) {
  requireBound(tool);
  requireValue(!tool.task || task, 'TASK_REQUIRED', 'This recipe requires an owned task context.');
  const files = checkLocalFiles(dependencyFiles(current, tool));
  requireValue(files.every(item => item.status === 'PRESENT'), 'DEPENDENCY_MISSING',
    'A dependency for the selected capability is missing.', { files });
  const bindings = current.data;
  const value = key => {
    if (key === 'project') return task?.business_project_root ?? path.resolve(root);
    if (key === 'instance') return task.windows_instance;
    return task.paths[key];
  };
  return { id: tool.id, mode: tool.mode, executable: filePath(bindings, tool.entry),
    argv_prefix: (tool.args ?? []).map(arg => record(arg) ?
      arg.task ? value(arg.task) : filePath(bindings, arg) : arg),
    cwd: task?.business_project_root && tool.id === 'project.pcog' ? task.business_project_root :
      task?.paths.work ?? (current.deployment ? process.cwd() : path.resolve(root)),
    environment: Object.fromEntries(Object.entries(tool.env ?? {}).map(([name, key]) => [name, value(key)])),
    ...(tool.module && { module: filePath(bindings, tool.module) }),
    documentation: tool.docs.map(item => filePath(bindings, item)),
    work_id: task?.work_id ?? null, binding_sha256: current.digest,
    ...(current.deployment && { installation_id: current.deployment.id, installation_version: current.deployment.version,
      business_project_root: task?.business_project_root ?? null }),
    ...(tool.status && { observed_status: tool.status }), limits: tool.limits };
}

const help = { commands: ['env', 'list [--projection JSON]', 'show ID', 'resolve ID --task JSON', 'doctor ID',
  'task prepare --from JSON', 'task show --task JSON', 'task link --task JSON --from JSON'],
  deployed: 'Prepare with --business-root DIR --state-root DIR. Resume with --task JSON or stable-entry --state-root DIR --work-id ID.',
  optional: '--bindings JSON for a source-workspace binding override' };

function execute(args) {
  const parts = [];
  const flags = {};
  while (args.length) {
    const item = args.shift();
    if (!item.startsWith('--')) { parts.push(item); continue; }
    if (item === '--help') { parts.push('help'); continue; }
    requireValue(['--task', '--from', '--bindings', '--projection', '--state-root', '--business-root'].includes(item) &&
      !Object.hasOwn(flags, item) && args.length && !args[0].startsWith('--'),
    'INVALID_ARGS', 'Expected one value for a documented option.');
    flags[item] = args.shift();
  }
  const [command = 'help', name, ...rest] = parts;
  requireValue(!rest.length && (!name || ['show','resolve','doctor','task'].includes(command)),
    'INVALID_ARGS', 'Unexpected positional argument.');
  if (command === 'help') return help;
  const supported = { env: [], list: ['--projection'], show: [], resolve: ['--task','--business-root'], doctor: [],
    task: name === 'prepare' ? ['--from','--business-root','--state-root'] :
      name === 'link' ? ['--task','--from','--business-root'] : ['--task','--business-root'] }[command];
  requireValue(supported && Object.keys(flags).every(flag => flag === '--bindings' || supported.includes(flag)),
    'INVALID_ARGS', 'The selected command does not accept these options.');
  const current = readBindings(flags['--bindings']);
  if (flags['--business-root'] && (command !== 'task' || name !== 'prepare')) {
    requireValue(current.deployment && flags['--task'], 'TASK_REQUIRED',
      'Use --business-root as a precondition on a deployed task.');
  }
  if (command === 'env') return { machine: current.observed.machine, project_root: path.resolve(root),
    binding: current.file, binding_sha256: current.digest, categories: current.data.categories,
    documentation: path.join(root, 'AGENT-ENTRY.md'),
    materials: Object.fromEntries(['web_identity','web_performance','web_review_verdict']
      .filter(name => current.data.source_pins?.[name])
      .map(name => [name, filePath(current.data, current.data.source_pins[name])])),
    ...(existsSync(path.join(root, 'usage', 'awe_usage.py')) &&
      { usage_cli: path.join(root, 'usage', 'awe_usage.py') }),
    ...(current.deployment && { installation_root: current.deployment.root,
      installation_id: current.deployment.id, installation_version: current.deployment.version,
      node: process.execPath, task_schema: deployedTaskSchema }),
    adoption: 'NOT_PERFORMED' };
  if (command === 'list') {
    const live = catalog(current);
    if (flags['--projection']) {
      const saved = shortJSON(flags['--projection']);
      requireValue(record(saved) && saved.schema === live.schema && saved.binding_sha256 === live.binding_sha256 &&
        saved.machine === live.machine && JSON.stringify(saved.categories) === JSON.stringify(live.categories),
      'STALE_PROJECTION', 'The selected projection does not reflect the current binding. Run list without --projection.');
    }
    return live;
  }
  if (command === 'task') {
    if (name === 'prepare') {
      requireValue(flags['--from'], 'INVALID_ARGS', 'Use task prepare --from task-spec.json.');
      return prepareTask(current, flags['--from'], flags);
    }
    requireValue(['show','link'].includes(name), 'INVALID_ARGS', 'Choose task prepare, show or link.');
    const task = loadTask(current, flags['--task'], flags['--business-root']);
    if (name === 'show') return task;
    requireValue(flags['--from'], 'INVALID_ARGS', 'Use task link --task context.json --from reference.json.');
    return linkTask(task, flags['--from']);
  }
  const tool = toolFor(current, name);
  if (command === 'show') return { ...tool, documentation: tool.docs.map(item => filePath(current.data, item)),
    entry: tool.entry ? filePath(current.data, tool.entry) : null };
  if (command === 'resolve') return recipe(current, tool, flags['--task'] && loadTask(current, flags['--task'], flags['--business-root']));
  requireBound(tool);
  const files = checkLocalFiles(dependencyFiles(current, tool), true);
  const failure = files.find(file => !['MATCH','PRESENT'].includes(file.status));
  requireValue(!failure, failure?.status, 'A selected dependency could not be verified.', { files });
  return { id: tool.id, checked: 'LOCAL_FILE_IDENTITY', files, launch: 'NOT_PERFORMED' };
}

try {
  process.stdout.write(JSON.stringify({ status: 'OK', data: execute(process.argv.slice(2)) }) + '\n');
} catch (error) {
  process.stdout.write(JSON.stringify({ status: error.code ?? 'LOCAL_ERROR', error: error.message,
    ...(error.details && { details: error.details }) }) + '\n');
  process.exitCode = 2;
}
