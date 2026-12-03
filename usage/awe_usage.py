"""Collect and report versioned local usage observations from explicitly supplied evidence."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from uuid import uuid4


SCHEMA = "awe.usage/v1"
TASK_NOTE_SCHEMA = "awe.usage-task/v1"
TASK_USAGE = ("used", "not-used", "unknown")
TASK_VERIFICATION = ("verified", "failed", "unknown")
MAX_INPUT = 128 * 1024 * 1024
SHA = re.compile(r"[a-f0-9]{64}")
PROJECT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}")
VERSION = re.compile(r"[a-z][a-z0-9-]{2,79}")
WORK = re.compile(r"work-[a-f0-9]{16,64}")
PROVIDERS = {"awe", "codex", "web", "windows", "file"}
PHASES = {"discovered", "resolved", "execution", "effect", "verification", "reference", "turn", "session", "gap", "feedback"}
ORIGINS = {"live", "historical", "synthetic"}
EXECUTION = {"SUCCEEDED", "FAILED", "CANCELED", "NOT_EXECUTED", "PENDING", "UNKNOWN"}
EFFECT = {"CONFIRMED", "NOT_SENT", "NOT_OBSERVED", "UNKNOWN",
          "POSTCONDITION_OBSERVED", "FILE_SELECTION_OBSERVED", "FILE_PERSISTED"}
VERIFICATION = {"VERIFIED", "FAILED", "UNKNOWN"}
COVERAGE = {"native_event", "native_receipt", "receipt_without_native_id", "reference_only",
            "explicit_observation", "source_partial", "source_unavailable", "feedback"}
OPERATIONS = {
    "awe": {"list", "resolve", "reference", "feedback", "coverage", "other"},
    "codex": {"command", "turn", "session", "reference", "other"},
    "web": {"open", "inspect", "query", "snapshot", "click", "fill", "select", "scroll", "press",
            "exec", "transfer", "status", "cancel", "close", "shutdown", "batch", "wait",
            "eval", "evaluate", "navigate", "save", "update", "other", "reference"},
    "windows": {"windows", "inspect", "act", "capture", "status", "cancel", "close", "shutdown",
                "batch", "reference", "other"},
    "file": {"identity", "copy", "bytes", "text", "json", "csv", "zip", "members", "parse", "reference", "other"},
}
ERRORS = {"BLOCKED_RUNTIME_PROVISIONING", "NONZERO_EXIT", "INVALID_ARGS", "TIMEOUT", "TIMED_OUT",
          "DEADLINE_EXCEEDED", "CANCELED", "CANCELLED", "BROWSER_START_FAILED", "BACKGROUND_LIMIT_DETECTED",
          "NOT_SENT", "NOT_ENTERED", "RECEIPT_NOT_FOUND", "RECEIPT_UNREADABLE", "RESULT_LIMIT",
          "ABILITY_NOT_FOUND", "STALE_SCOPE", "WINDOW_NOT_FOUND", "ACTION_FAILED", "BROKER_UNAVAILABLE",
          "TASK_INSTALLATION_MISMATCH", "SOURCE_UNREADABLE", "SOURCE_PARTIAL", "OTHER_PROVIDER_STATUS"}
TIMING = {"cli_wall", "broker_execution"}
TOKEN_KEYS = ("input_tokens", "cached_input_tokens", "cache_write_input_tokens", "output_tokens",
              "reasoning_output_tokens")
FEEDBACK = ("gap", "redundant_exploration", "alternative", "reuse", "skill", "docs", "interface",
            "performance", "recovery")
REF_PROVIDER = {"windows.rc6": "windows", "web.node": "web", "web.native": "web", "codex": "codex",
                "dispatch.codex": "codex", "local-codex-cli": "codex", "files.exact": "file", "files.records": "file"}
SENSITIVE_NOTE = re.compile(
    r"(?i)(?:https?://|[a-z]:[\\/]|\\\\|sk-[a-z0-9_-]{8,}|gh[pousr]_[a-z0-9_]{8,}|"
    r"github_pat_|[\w.-]+@[\w.-]+\.[a-z]{2,}|"
    r"\b(?:api[_ -]?key|cookie|authorization|bearer|password|passwd|secret|token)\b\s*[:=])"
)


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def timestamp(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            return None
        return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    except (ValueError, OverflowError):
        return None


def time_filter(value):
    normalized = timestamp(value)
    if normalized is None and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        normalized = timestamp(value + "T00:00:00Z")
    if normalized is None:
        raise argparse.ArgumentTypeError("use YYYY-MM-DD or a timestamp with a timezone")
    return normalized


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode()


def opaque(value):
    return sha(value.encode()) if isinstance(value, str) and 0 < len(value) <= 500_000 else None


def require(condition):
    if not condition:
        raise ValueError("unexpected evidence shape")


def mapping(value):
    return value if isinstance(value, dict) else {}


def int_value(value):
    return value if type(value) is int and 0 <= value <= 2**53 - 1 else None


def duration(value):
    if type(value) not in (int, float) or not 0 <= value <= 10**12 or not math.isfinite(value):
        return None
    return float(value)


def load_json(raw):
    def unique(fields):
        result = {}
        for key, value in fields:
            if key in result:
                raise ValueError("duplicate field")
            result[key] = value
        return result

    value = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    require(isinstance(value, dict))
    return value


def no_alias(path):
    if path.is_symlink():
        raise ValueError("alias path")
    if path.exists() and getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("reparse path")


def require_dir(path, create=False):
    no_alias(path)
    if create:
        path.mkdir(exist_ok=True)
        no_alias(path)
    require(path.is_dir())
    return path


def read_input(path):
    no_alias(path)
    require(path.is_file())
    with path.open("rb") as stream:
        raw = stream.read(MAX_INPUT + 1)
    require(len(raw) <= MAX_INPUT)
    return raw


def checked_label(value, pattern):
    require(isinstance(value, str) and pattern.fullmatch(value))
    return value


def digest_is_valid(value):
    return isinstance(value, str) and SHA.fullmatch(value) is not None


def scope_for(args):
    work = None
    version = args.version
    binding = args.binding
    installation = None
    task_path = args.task
    if task_path:
        task = load_json(read_input(task_path))
        require(task.get("schema") == "awe.task/v2" and task_path.name == "task.json")
        work = checked_label(task.get("work_id"), WORK)
        require(task_path.parent.name == work)
        state_path = Path(task.get("task_state_root", ""))
        require(state_path.is_absolute() and task_path.resolve().parent.parent == state_path.resolve())
        require(version is None or version == task.get("installation_version"))
        require(binding is None or binding == task.get("binding_sha256"))
        version = checked_label(task.get("installation_version"), VERSION)
        binding = checked_label(task.get("binding_sha256"), SHA)
        installation = opaque(task.get("installation_id"))
        require(installation is not None)
    return {"project_ref": args.project, "work_id": work, "installation_version": version,
            "binding_sha256": binding, "installation_ref": installation, "origin": args.origin}


def source_reference(layout, path, line=None):
    location = str(path.resolve(strict=False))
    ref = {"layout": layout, "file_ref": opaque(os.path.normcase(location))}
    if line is not None:
        ref["record"] = line
    return ref


def event(scope, provider, phase, operation, source, raw, *, request=None, session=None, thread=None,
          marker=None, observed=None, execution="UNKNOWN", effect="UNKNOWN", verification="UNKNOWN",
          called=None, ms=None, timing_scope=None, output_bytes=None, tokens=None, error=None,
          coverage="native_receipt", recovery=None, operation_ref=None, feedback=None):
    source_digest = sha(raw)
    request_ref = opaque(request)
    session_ref = opaque(session)
    thread_ref = opaque(thread)
    call = sha(encode([scope["project_ref"], scope["work_id"], scope["installation_version"],
                       scope["binding_sha256"], scope["installation_ref"], provider, thread_ref, session_ref,
                       request_ref or marker or source_digest]))
    event_id = sha(encode([call, phase, source_digest]))
    selected_operation = operation if operation in OPERATIONS[provider] else "other"
    return {
        "schema": SCHEMA, "event_id": event_id, "call_ref": call, "phase": phase,
        "observed_at": timestamp(observed), "recorded_at": stamp(), **scope,
        "provider": provider, "capability_id": f"{provider}.{selected_operation}", "operation": selected_operation,
        "original_request_id": request_ref, "session_ref": session_ref, "thread_ref": thread_ref,
        "source_event_ref": source, "source_digest": source_digest,
        "execution_status": execution, "effect_status": effect, "verification_status": verification,
        "observed_tool_call": called, "duration_ms": duration(ms),
        "timing_scope": timing_scope if timing_scope in TIMING else None, "output_bytes": int_value(output_bytes),
        "token_usage": tokens, "error_code": error, "recovery_ref": opaque(recovery),
        "coverage": coverage, "operation_ref": operation_ref, "feedback": feedback,
    }


def source_gap(scope, provider, source, raw, error):
    return event(scope, provider, "gap", "other", source, raw, marker=(
        f"{source['file_ref']}:{source.get('record', 'source')}"
    ), error=error, coverage="source_partial" if error == "SOURCE_PARTIAL" else "source_unavailable")



def native_status(value):
    require(isinstance(value, str) and 0 < len(value) <= 80)
    if value in ("OK", "PASS", "SUCCESS", "PARTIAL"):
        return "SUCCEEDED", None
    if value in ("CANCELED", "CANCELLED"):
        return "CANCELED", value
    if value in ("NOT_SENT", "NOT_ENTERED", "NOT_EXECUTED"):
        return "NOT_EXECUTED", value if value in ERRORS else None
    if value in ("QUEUED", "IN_PROGRESS", "PENDING", "RUNNING"):
        return "PENDING", None
    if value == "UNKNOWN":
        return "UNKNOWN", None
    return "FAILED", value if value in ERRORS else "OTHER_PROVIDER_STATUS"


def native_effect(details):
    operation = mapping(details.get("operation"))
    dispatch = details.get("dispatch")
    if dispatch in ("NOT_SENT", "NOT_ENTERED"):
        return "NOT_SENT"
    value = details.get("effect", operation.get("effect"))
    return value if isinstance(value, str) and value in EFFECT else "UNKNOWN"


def update_from_envelope(scope, provider, obj, source, raw, session=None, duration_ms=None, output=None):
    wrapper = obj if "id" in obj and "phase" in obj else {}
    result = wrapper.get("result")
    if wrapper and result is None:
        identifier, op, snapshot = wrapper.get("id"), wrapper.get("op"), wrapper.get("phase")
        require(provider == "web" and opaque(identifier) is not None and isinstance(op, str) and
                isinstance(snapshot, str) and snapshot != "TERMINAL")
        return event(scope, provider, "execution", op, source, raw, request=identifier,
                     session=session, observed=wrapper.get("updated_at"), execution="PENDING", called=True)
    response = result if wrapper else obj
    require(isinstance(response, dict))
    identifier = response.get("request_id")
    op = response.get("op")
    require(opaque(identifier) is not None and isinstance(op, str))
    if wrapper:
        require(wrapper.get("id") == identifier and wrapper.get("op") == op)
    status, error = native_status(response.get("status"))
    timing = mapping(response.get("timing"))
    duration_kind = "cli_wall" if duration_ms is not None else "broker_execution"
    return event(scope, provider, "execution", op, source, raw, request=identifier,
                 session=session, observed=wrapper.get("updated_at", response.get("observed_at")),
                 execution=status, effect=native_effect(mapping(response.get("data"))),
                 called=True, ms=duration_ms if duration_ms is not None else timing.get("execution_ms"),
                 timing_scope=duration_kind, output_bytes=output, error=error)


def windows_event(scope, obj, source, raw, session):
    request = mapping(obj.get("request"))
    response = mapping(obj.get("response"))
    require(opaque(request.get("request_id")) is not None and request.get("request_id") == response.get("request_id"))
    require(obj.get("command") == response.get("op"))
    return update_from_envelope(scope, "windows", response, source, raw,
                                session if session is not None else obj.get("instance"),
                                obj.get("cli_ms"), obj.get("stdout_bytes"))


def file_event(scope, obj, source, raw, session):
    require(isinstance(obj.get("command"), str) and isinstance(obj.get("source"), dict))
    status, error = native_status(obj.get("status"))
    return event(scope, "file", "execution", obj["command"], source, raw,
                 request=obj.get("request_id"), session=session, execution=status,
                 called=True, error=error, coverage="receipt_without_native_id")


def token_usage(usage):
    valid = {key: int_value(mapping(usage).get(key)) for key in TOKEN_KEYS}
    return valid if any(value is not None for value in valid.values()) else None


def codex_events(scope, raw, path, session):
    thread = None
    turn_number = 0
    for number, line in enumerate(raw.splitlines(keepends=True), 1):
        if not line.strip():
            continue
        source = source_reference("codex.jsonl", path, number)
        try:
            row = load_json(line)
            kind = row.get("type")
            if kind == "thread.started":
                thread = row.get("thread_id")
                require(opaque(thread) is not None)
                turn_number = 0
                continue
            if kind == "turn.started":
                turn_number += 1
            if kind in ("turn.started", "turn.completed", "turn.failed", "turn.cancelled"):
                require(opaque(thread) is not None and turn_number > 0)
                statuses = {"turn.started": "PENDING", "turn.completed": "SUCCEEDED",
                            "turn.failed": "FAILED", "turn.cancelled": "CANCELED"}
                yield event(scope, "codex", "turn", "turn", source, line, thread=thread,
                            session=session, request=f"turn:{turn_number}", observed=row.get("timestamp"),
                            execution=statuses[kind], tokens=token_usage(row.get("usage")),
                            coverage="native_event")
                continue
            item = mapping(row.get("item"))
            if kind not in ("item.started", "item.completed") or item.get("type") != "command_execution":
                continue
            require(opaque(thread) is not None and opaque(item.get("id")) is not None)
            output = item.get("aggregated_output")
            code = item.get("exit_code")
            status, error, called = "PENDING", None, None
            if kind == "item.completed":
                if item.get("status") in ("cancelled", "canceled"):
                    status = "CANCELED"
                elif code == -1 and isinstance(output, str) and output.startswith("Failed to create unified exec process:"):
                    status, called = "NOT_EXECUTED", False
                    error = ("BLOCKED_RUNTIME_PROVISIONING"
                             if "app runtime provisioning service is unavailable; refusing helper fallback" in output
                             else "OTHER_PROVIDER_STATUS")
                elif int_value(code) is not None:
                    status, error, called = ("SUCCEEDED", None, True) if code == 0 else ("FAILED", "NONZERO_EXIT", True)
                else:
                    status = "UNKNOWN"
            yield event(scope, "codex", "execution", "command", source, line, request=item["id"],
                        session=session, thread=thread, observed=row.get("timestamp"),
                        execution=status, called=called, output_bytes=(
                            len(output.encode()) if isinstance(output, str) and kind == "item.completed" else None
                        ), error=error, coverage="native_event", operation_ref=opaque(item.get("command")))
        except (UnicodeError, ValueError, TypeError, KeyError, RecursionError):
            yield source_gap(scope, "codex", source, line, "SOURCE_PARTIAL")


def codex_run(scope, obj, source, raw, session):
    threads = obj.get("threads", obj.get("thread_ids"))
    require(isinstance(threads, list) and len(threads) == 1 and opaque(threads[0]) is not None)
    terminal = obj.get("terminal", obj.get("model_completed"))
    require(isinstance(terminal, bool))
    seconds = duration(obj.get("wall_seconds"))
    measured = duration(obj.get("duration_ms")) if seconds is None else duration(seconds * 1000)
    require(measured is not None)
    code = obj.get("exit_code")
    status = ("SUCCEEDED" if code == 0 else "FAILED") if terminal and int_value(code) is not None else "UNKNOWN"
    return event(scope, "codex", "session", "session", source, raw, thread=threads[0], session=session,
                 request="provider-run", observed=obj.get("observed_at", obj.get("observed_utc")),
                 execution=status, ms=measured, timing_scope="cli_wall")


def explicit_observation(scope, obj, source, raw, session):
    require(obj.get("schema") == "awe.usage-observation/v1")
    provider = obj.get("provider")
    phase = obj.get("phase")
    require(isinstance(provider, str) and provider in PROVIDERS and phase in (
        "discovered", "resolved", "effect", "verification"
    ))
    op = obj.get("operation", "other")
    require(isinstance(op, str) and op in OPERATIONS[provider])
    require(phase not in ("effect", "verification") or opaque(obj.get("original_request_id")) is not None)
    effect = obj.get("effect_status", "UNKNOWN")
    verified = obj.get("verification_status", "UNKNOWN")
    require(effect in EFFECT and verified in VERIFICATION)
    require(phase == "effect" or effect == "UNKNOWN")
    require(phase == "verification" or verified == "UNKNOWN")
    return event(scope, provider, phase, op, source, raw, request=obj.get("original_request_id"),
                 session=session, thread=obj.get("thread_id"), observed=obj.get("observed_at"),
                 effect=effect, verification=verified, coverage="explicit_observation",
                 recovery=obj.get("recovery_ref"))


def task_reference(scope, obj, source, raw, session):
    require(obj.get("work_id") == scope["work_id"] and isinstance(obj.get("provider"), str))
    require(obj["provider"] in REF_PROVIDER)
    provider = REF_PROVIDER[obj["provider"]]
    require(obj.get("installation_version", scope["installation_version"]) == scope["installation_version"])
    require(obj.get("binding_sha256", scope["binding_sha256"]) == scope["binding_sha256"])
    if "installation_id" in obj:
        require(opaque(obj["installation_id"]) == scope["installation_ref"])
    ids = mapping(obj.get("ids"))
    return event(scope, provider, "reference", "reference", source, raw, request=ids.get("request_id"),
                 thread=ids.get("thread_id"), session=session or ids.get("session_id"),
                 observed=obj.get("recorded_at"), coverage="reference_only",
                 recovery=obj.get("receipt"))


def parse_file(scope, kind, path, session):
    provider = {"codex": "codex", "codex_run": "codex", "web": "web", "windows": "windows",
                "windows_receipt": "windows", "file": "file", "observation": "awe", "reference": "awe"}[kind]
    ref = source_reference(kind, path)
    try:
        raw = read_input(path)
    except (OSError, ValueError):
        yield source_gap(scope, provider, ref, b"", "SOURCE_UNREADABLE")
        return
    if kind == "codex":
        found = False
        for entry in codex_events(scope, raw, path, session):
            found = True
            yield entry
        if not found:
            yield source_gap(scope, provider, ref, raw, "SOURCE_PARTIAL")
        return
    if kind == "windows":
        if not raw.strip():
            yield source_gap(scope, provider, ref, raw, "SOURCE_PARTIAL")
        for number, line in enumerate(raw.splitlines(keepends=True), 1):
            if not line.strip():
                continue
            ref = source_reference(kind, path, number)
            try:
                yield windows_event(scope, load_json(line), ref, line, session)
            except (UnicodeError, ValueError, TypeError, KeyError, RecursionError):
                yield source_gap(scope, provider, ref, line, "SOURCE_PARTIAL")
        return
    try:
        obj = load_json(raw)
        if kind in ("web", "windows_receipt"):
            yield update_from_envelope(scope, provider, obj, ref, raw, session)
        elif kind == "codex_run":
            yield codex_run(scope, obj, ref, raw, session)
        elif kind == "file":
            yield file_event(scope, obj, ref, raw, session)
        elif kind == "observation":
            yield explicit_observation(scope, obj, ref, raw, session)
        else:
            yield task_reference(scope, obj, ref, raw, session)
    except (UnicodeError, ValueError, TypeError, KeyError, RecursionError):
        yield source_gap(scope, provider, ref, raw, "SOURCE_PARTIAL")



def write_once(directory, entry):
    destination = directory / (entry["event_id"] + ".json")
    no_alias(destination)
    temporary = directory / (".write-" + uuid4().hex + ".tmp")
    try:
        with temporary.open("xb") as file:
            file.write(encode(entry))
            file.flush()
            os.fsync(file.fileno())
        try:
            if os.name == "nt":
                # Native Windows rename does not replace an existing destination.
                os.rename(temporary, destination)
            else:
                os.link(temporary, destination)
            return True
        except FileExistsError:
            persisted = load_json(read_input(destination))
            require(persisted.get("event_id") == entry["event_id"] and
                    persisted.get("source_digest") == entry["source_digest"] and
                    persisted.get("call_ref") == entry["call_ref"])
            return False
    finally:
        temporary.unlink(missing_ok=True)


def storage(args, create, entries="events"):
    # Inspect every ancestor, including junctions. Use only a caller-selected filesystem root.
    root = Path(os.path.abspath(args.state_root))
    for path in (*reversed(root.parents), root):
        no_alias(path)
    require(root.is_dir())
    folder = root / "usage"
    directory = folder / entries
    if create or folder.exists():
        require_dir(folder, create)
    if create or directory.exists():
        require_dir(directory, create)
    return directory


def task_note_content(project, origin, task_ref, phase, usage="unknown", verification="unknown", evidence=None):
    return {"schema": TASK_NOTE_SCHEMA, "project_ref": project, "origin": origin,
            "call_ref": task_ref, "phase": phase, "usage": usage, "verification": verification,
            "evidence_sha256": evidence}


def task_note(project, origin, task_ref, phase, usage="unknown", verification="unknown", evidence=None):
    content = task_note_content(project, origin, task_ref, phase, usage, verification, evidence)
    digest = sha(encode(content))
    return {**content, "event_id": digest, "source_digest": digest, "recorded_at": stamp()}


def read_task_note(path):
    row = load_json(read_input(path))
    require(row.get("schema") == TASK_NOTE_SCHEMA and row.get("origin") in ORIGINS and
            row.get("phase") in ("intake", "closeout") and row.get("usage") in TASK_USAGE and
            row.get("verification") in TASK_VERIFICATION and digest_is_valid(row.get("call_ref")) and
            timestamp(row.get("recorded_at")) is not None)
    checked_label(row.get("project_ref"), PROJECT)
    evidence = row.get("evidence_sha256")
    require(evidence is None or digest_is_valid(evidence))
    if row["phase"] == "intake":
        require(row["usage"] == row["verification"] == "unknown" and evidence is None)
    elif row["usage"] != "unknown" or row["verification"] != "unknown":
        require(evidence is not None)
    expected = sha(encode(task_note_content(row["project_ref"], row["origin"], row["call_ref"], row["phase"],
                                            row["usage"], row["verification"], evidence)))
    require(path.stem == row.get("event_id") == row.get("source_digest") == expected)
    return row


def record_task(args):
    require(0 < len(args.id) <= 500 and args.id.strip() == args.id and
            all(ord(character) >= 32 for character in args.id))
    task_ref = sha(encode([args.project, args.origin, args.id]))
    intake = task_note(args.project, args.origin, task_ref, "intake")
    directory = storage(args, create=args.command == "task-start", entries="tasks")
    if args.command == "task-start":
        entry = intake
    else:
        # Resolve the registered identity before accepting a closeout, including a retry.
        read_task_note(directory / (intake["event_id"] + ".json"))
        require(args.evidence is not None or args.usage == args.verification == "unknown")
        evidence = sha(read_input(args.evidence)) if args.evidence is not None else None
        entry = task_note(args.project, args.origin, task_ref, "closeout",
                          args.usage, args.verification, evidence)
    return {"status": "OK", "task_ref": task_ref, "event_id": entry["event_id"],
            "inserted": write_once(directory, entry)}


def review_value(closeouts, field):
    known = {entry[field] for entry in closeouts} - {"unknown"}
    return next(iter(known)) if len(known) == 1 else "unknown", len(known) > 1


def task_report(args):
    require(args.start is None or args.end is None or args.start < args.end)
    directory = storage(args, create=False, entries="tasks")
    intakes = {}
    closeouts = defaultdict(list)
    corrupt = 0
    for path in sorted(directory.glob("*.json")):
        try:
            row = read_task_note(path)
        except (OSError, UnicodeError, ValueError, TypeError, KeyError, RecursionError):
            corrupt += 1
            continue
        if row["origin"] != args.origin or args.project is not None and row["project_ref"] != args.project:
            continue
        key = row["project_ref"], row["call_ref"]
        if row["phase"] == "intake":
            intakes[key] = row
        else:
            closeouts[key].append(row)
    unmatched = sum(len(rows) for key, rows in closeouts.items() if key not in intakes)
    tasks = []
    for key, intake in sorted(intakes.items(), key=lambda item: (item[1]["recorded_at"], item[0])):
        when = timestamp(intake["recorded_at"])
        if (args.start is not None and when < args.start) or (args.end is not None and when >= args.end):
            continue
        notes = closeouts[key]
        usage, usage_conflict = review_value(notes, "usage")
        verification, verification_conflict = review_value(notes, "verification")
        tasks.append({"task_ref": intake["call_ref"], "project_ref": intake["project_ref"], "registered_at": when,
                      "usage": usage, "verification": verification,
                      "conflicting_use_evidence": usage_conflict, "conflicting_verification": verification_conflict,
                      "closeouts": [{"event_id": row["event_id"], "usage": row["usage"],
                                     "verification": row["verification"], "evidence_sha256": row["evidence_sha256"]}
                                    for row in notes]})
    counts = Counter(row["usage"] for row in tasks)
    outcomes = Counter(row["verification"] for row in tasks if row["usage"] == "used")
    total = len(tasks)
    measured = total > 0 and not (corrupt or unmatched)
    return {"schema": "awe.usage-task-report/v1", "status": "PARTIAL" if corrupt or unmatched else "OK",
            "scope": "registered_tasks_only", "origin": args.origin, "total": total,
            "used": counts["used"], "not_used": counts["not-used"], "unknown": counts["unknown"],
            "adoption": {"lower": counts["used"] / total if measured else None,
                         "upper": (counts["used"] + counts["unknown"]) / total if measured else None,
                         "determinate_coverage": (counts["used"] + counts["not-used"]) / total if measured else None},
            "used_task_verification": {key: outcomes[key] for key in TASK_VERIFICATION},
            "corrupt_records": corrupt, "unmatched_closeouts": unmatched, "tasks": tasks}


def task_markdown(result):
    adoption = result["adoption"]
    def pct(key):
        return "UNKNOWN" if adoption[key] is None else f"{adoption[key]:.1%}"

    return "\n".join(["# AWE task adoption", "",
                      f"Registered {result['total']} | Used {result['used']} | "
                      f"Not used {result['not_used']} | Unknown {result['unknown']}", "",
                      f"Adoption {pct('lower')} to {pct('upper')}. "
                      f"Determinate coverage {pct('determinate_coverage')}. "
                      "Scope is the registered cohort.", "",
                      f"Corrupt records {result['corrupt_records']}, unmatched closeouts "
                      f"{result['unmatched_closeouts']}.", "",
                      "| Task reference | Project | Usage | Verification |",
                      "| --- | --- | --- | --- |",
                      *[f"| {row['task_ref']} | {row['project_ref']} | {row['usage']} | {row['verification']} |"
                        for row in result["tasks"]], ""])


def collect(args):
    scope = scope_for(args)
    directory = storage(args, create=True)
    sources = [("codex", args.codex_events), ("codex_run", args.codex_run), ("web", args.web_receipt),
               ("windows", args.windows_events), ("windows_receipt", args.windows_receipt),
               ("file", args.file_receipt), ("observation", args.observation)]
    if args.task:
        references = args.task.parent / "provider-references"
        if references.exists():
            require_dir(references)
            sources.append(("reference", sorted(references.glob("*.json"))))
    counts = Counter({"inserted": 0, "duplicates": 0, "gaps": 0, "sources": 0})
    for kind, files in sources:
        for path in files:
            counts["sources"] += 1
            for entry in parse_file(scope, kind, path, args.session):
                counts["inserted" if write_once(directory, entry) else "duplicates"] += 1
                counts["gaps"] += entry["phase"] == "gap"
    return {"status": "PARTIAL" if counts["gaps"] or not counts["sources"] else "OK",
            "coverage": "explicit_sources_only", **counts}


def feedback(args):
    text = args.note
    if (not text.strip() or len(text.encode()) > 512 or any(ord(c) < 32 for c in text) or
            SENSITIVE_NOTE.search(text)):
        raise ValueError("feedback must be one brief line without credentials, links, or private paths")
    scope = scope_for(args)
    directory = storage(args, create=True)
    data = {"category": args.category, "note": text}
    entry = event(scope, "awe", "feedback", "feedback", {"layout": "feedback"},
                  encode(data), coverage="feedback", feedback=data)
    return {"status": "OK", "event_id": entry["event_id"], "inserted": write_once(directory, entry)}


def matches(entry, args):
    for field, selected in (("project_ref", args.project), ("provider", args.provider),
                            ("capability_id", args.capability),
                            ("installation_version", args.version), ("error_code", args.error),
                            ("origin", args.origin)):
        if selected is not None and entry.get(field) != selected:
            return False
    when = timestamp(entry.get("observed_at")) or timestamp(entry.get("recorded_at"))
    return (args.start is None or when is not None and when >= args.start) and (
        args.end is None or when is not None and when < args.end)


def events_for(args):
    directory = storage(args, create=False)
    rows = []
    corrupt = 0
    if not directory.exists():
        return rows, corrupt
    for path in sorted(directory.glob("*.json")):
        try:
            entry = load_json(read_input(path))
            require(SHA.fullmatch(path.stem) is not None and entry.get("event_id") == path.stem and
                    entry.get("schema") == SCHEMA and entry.get("provider") in PROVIDERS and
                    entry.get("phase") in PHASES and entry.get("origin") in ORIGINS and
                    entry.get("execution_status") in EXECUTION and entry.get("effect_status") in EFFECT and
                    entry.get("verification_status") in VERIFICATION and entry.get("coverage") in COVERAGE and
                    entry.get("operation") in OPERATIONS[entry["provider"]] and
                    entry.get("error_code") in (ERRORS | {None}) and digest_is_valid(entry.get("call_ref")) and
                    timestamp(entry.get("recorded_at")) is not None)
            checked_label(entry.get("project_ref"), PROJECT)
            if matches(entry, args):
                rows.append(entry)
        except (OSError, UnicodeError, ValueError, TypeError, KeyError, RecursionError):
            corrupt += 1
    return rows, corrupt


def newest(row):
    # Prefer a terminal observation over a pending snapshot even when it was imported first.
    terminal = row["execution_status"] not in ("PENDING", "UNKNOWN")
    return terminal, row.get("observed_at") or "", row["recorded_at"], row["event_id"]


def distribution(samples):
    if not samples:
        return {"samples": 0, "p50": None, "p95": None}
    samples.sort()
    return {"samples": len(samples), "p50": samples[math.ceil(.50 * len(samples)) - 1],
            "p95": samples[math.ceil(.95 * len(samples)) - 1]}


def summarize(rows, corrupt, private):
    phase_counts = Counter(row["phase"] for row in rows)
    unique = {}
    for row in rows:
        if row["phase"] not in ("execution", "turn", "session"):
            continue
        key = row["origin"], row["phase"], row["call_ref"]
        if key not in unique or newest(row) > newest(unique[key]):
            unique[key] = row
    executions = [row for row in unique.values() if row["phase"] == "execution"]
    turns = [row for row in unique.values() if row["phase"] == "turn"]
    sessions = [row for row in unique.values() if row["phase"] == "session"]
    tools = Counter((row["origin"], row["provider"], row["operation"]) for row in executions
                    if row.get("observed_tool_call") is True)
    measurements = defaultdict(list)
    for row in executions:
        ms = duration(row.get("duration_ms"))
        if ms is not None and row.get("timing_scope") in TIMING:
            measurements[(row["origin"], row["provider"], row["timing_scope"])].append(ms)
    token_totals = {}
    for origin in sorted(ORIGINS):
        used = [row for row in turns if row["origin"] == origin]
        for field in TOKEN_KEYS:
            values = [int_value(mapping(row.get("token_usage")).get(field)) for row in used]
            known = [value for value in values if value is not None]
            if used:
                token_totals.setdefault(origin, {})[field] = {
                    "observed_total": sum(known) if known else None, "turns_with_data": len(known),
                    "turns_observed": len(used)}
    outputs = [int_value(row.get("output_bytes")) for row in executions]
    result = {
        "schema": "awe.usage-report/v1", "observations": len(rows),
        "provenance_counts": dict(sorted(Counter(row["origin"] for row in rows).items())),
        "phase_counts": dict(sorted(phase_counts.items())),
        "coverage": {"mode": "explicit_sources_only", "gaps": phase_counts["gap"], "corrupt_records": corrupt,
                     "observations_by_source_kind": dict(sorted(Counter(row["coverage"] for row in rows).items())),
                     "codex_identity": "thread_item_or_turn_ordinal_and_optional_explicit_session"},
        "unique_execution_records": len(executions), "unique_turns": len(turns),
        "observed_tool_calls": [dict(origin=origin, provider=provider, operation=op, count=count)
                                for (origin, provider, op), count in sorted(tools.items())],
        "execution_status_by_origin": {
            origin: dict(sorted(Counter(row["execution_status"] for row in executions if row["origin"] == origin).items()))
            for origin in sorted({row["origin"] for row in executions})
        },
        "errors": dict(sorted(Counter(row["error_code"] for row in executions if row.get("error_code")).items())),
        "observation_status": {
            "effect": dict(sorted(Counter(row["effect_status"] for row in rows if row["phase"] in ("execution", "effect")).items())),
            "verification": dict(sorted(Counter(row["verification_status"] for row in rows if row["phase"] == "verification").items())),
        },
        "duration_ms": [dict(origin=origin, provider=provider, scope=scope, **distribution(values))
                        for (origin, provider, scope), values in sorted(measurements.items())],
        "session_wall_ms": {
            origin: distribution([ms for row in sessions if row["origin"] == origin
                                  and (ms := duration(row.get("duration_ms"))) is not None])
            for origin in sorted({row["origin"] for row in sessions})
        },
        "output_bytes": distribution([value for value in outputs if value is not None]),
        "token_usage": token_totals,
        "feedback_categories": dict(sorted(Counter(
            item["category"] for row in rows if row["phase"] == "feedback" and
            (item := mapping(row.get("feedback"))).get("category") in FEEDBACK).items())),
    }
    if private:
        by_version = defaultdict(list)
        for row in executions:
            ms = duration(row.get("duration_ms"))
            label = row.get("installation_version")
            if ms is not None and row.get("timing_scope") in TIMING and isinstance(label, str) and VERSION.fullmatch(label):
                by_version[(row["origin"], row["provider"], row["timing_scope"], label)].append(ms)
        result["duration_ms_by_version"] = [
            dict(origin=origin, provider=provider, scope=scope, version=version, **distribution(values))
            for (origin, provider, scope, version), values in sorted(by_version.items())
        ]
        repeated = defaultdict(list)
        for row in executions:
            if row.get("operation_ref") and digest_is_valid(row["operation_ref"]) and row.get("observed_tool_call") is True:
                repeated[(row["project_ref"], row["origin"], row["operation_ref"])].append(row)
        result["repeated_observations"] = [
            {"project_ref": project, "origin": origin, "operation_ref": fingerprint, "count": len(items),
             "event_ids": [row["event_id"] for row in items[:25]]}
            for (project, origin, fingerprint), items in sorted(repeated.items()) if len(items) > 1
        ]
        result["feedback"] = [row for row in rows if row["phase"] == "feedback"]
    return result



def markdown(result):
    out = ["# AWE usage", "",
           f"Observations {result['observations']}, unique execution records {result['unique_execution_records']}, "
           f"unique turns {result['unique_turns']}.",
           "Coverage uses explicitly supplied sources. Evidence can be incomplete across providers.", "",
           f"Coverage gaps {result['coverage']['gaps']}, corrupted local records {result['coverage']['corrupt_records']}.",
           "", "## Observed tool calls", "", "| Origin | Provider | Operation | Calls |",
           "| --- | --- | --- | ---: |"]
    for row in result["observed_tool_calls"]:
        out.append(f"| {row['origin']} | {row['provider']} | {row['operation']} | {row['count']} |")
    out.extend(["", "## Report details", "", "~~~json",
                json.dumps({key: value for key, value in result.items() if key != "observed_tool_calls"},
                           indent=2, ensure_ascii=False), "~~~", ""])
    return "\n".join(out)


def label_type(pattern, label):
    def checked(value):
        if not pattern.fullmatch(value):
            raise argparse.ArgumentTypeError(f"invalid {label}")
        return value
    return checked


def commands():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-root", required=True, type=Path, help="Existing directory for local usage files.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("collect", "feedback"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--project", required=True, type=label_type(PROJECT, "project"))
        cmd.add_argument("--origin", choices=sorted(ORIGINS), default="live")
        cmd.add_argument("--task", type=Path)
        cmd.add_argument("--version", type=label_type(VERSION, "version"))
        cmd.add_argument("--binding", type=label_type(SHA, "binding SHA-256"))
        if name == "collect":
            for flag in ("codex-events", "codex-run", "web-receipt", "windows-events",
                         "windows-receipt", "file-receipt", "observation"):
                cmd.add_argument("--" + flag, action="append", type=Path, default=[])
            cmd.add_argument("--session", help="Optional correlation ID. Only a hash is stored.")
        else:
            cmd.add_argument("--category", choices=FEEDBACK, required=True)
            cmd.add_argument("--note", required=True)
    for name in ("report", "export"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--project", type=label_type(PROJECT, "project"))
        cmd.add_argument("--origin", choices=sorted(ORIGINS))
        cmd.add_argument("--provider", choices=sorted(PROVIDERS))
        cmd.add_argument("--capability", choices=sorted(f"{provider}.{op}" for provider, ops in OPERATIONS.items() for op in ops))
        cmd.add_argument("--version", type=label_type(VERSION, "version"))
        cmd.add_argument("--error", choices=sorted(ERRORS))
        cmd.add_argument("--from", dest="start", type=time_filter, help="Inclusive time bound.")
        cmd.add_argument("--to", dest="end", type=time_filter, help="Exclusive time bound.")
        cmd.add_argument("--format", choices=("json", "markdown"), default="json")
        cmd.add_argument("--output", type=Path, help="New file for the report. Defaults to stdout.")
        if name == "report":
            cmd.add_argument("--events", action="store_true", help="Include the local observation history.")
    for name in ("task-start", "task-close"):
        cmd = sub.add_parser(name, help="Register a task at intake." if name == "task-start"
                             else "Append an evidence-based closeout.")
        cmd.add_argument("--project", required=True, type=label_type(PROJECT, "project"))
        cmd.add_argument("--id", required=True, help="Stable task ID from the handoff. It is hashed in storage.")
        cmd.add_argument("--origin", choices=sorted(ORIGINS), default="live")
        if name == "task-close":
            cmd.add_argument("--usage", choices=TASK_USAGE, default="unknown")
            cmd.add_argument("--verification", choices=TASK_VERIFICATION, default="unknown")
            cmd.add_argument("--evidence", type=Path, help="Original evidence for the reviewed closeout. Only its hash is saved.")
    cmd = sub.add_parser("task-report", help="Report adoption in an explicitly registered cohort.")
    cmd.add_argument("--project", type=label_type(PROJECT, "project"))
    cmd.add_argument("--origin", choices=sorted(ORIGINS), default="live")
    cmd.add_argument("--from", dest="start", type=time_filter, help="Inclusive intake time.")
    cmd.add_argument("--to", dest="end", type=time_filter, help="Exclusive intake time.")
    cmd.add_argument("--format", choices=("json", "markdown"), default="json")
    cmd.add_argument("--output", type=Path, help="New output file. Defaults to stdout.")
    return parser


def main():
    args = commands().parse_args()
    try:
        if args.command in ("collect", "feedback"):
            result = collect(args) if args.command == "collect" else feedback(args)
            sys.stdout.buffer.write(encode(result))
            return 0
        if args.command in ("task-start", "task-close"):
            sys.stdout.buffer.write(encode(record_task(args)))
            return 0
        if args.command == "task-report":
            result = task_report(args)
            body = encode(result) if args.format == "json" else task_markdown(result).encode()
        else:
            require(args.start is None or args.end is None or args.start < args.end)
            rows, corrupt = events_for(args)
            private = args.command == "report"
            result = summarize(rows, corrupt, private)
            if private and args.events:
                result["events"] = rows
            body = encode(result) if args.format == "json" else markdown(result).encode()
        if args.output:
            no_alias(args.output)
            with args.output.open("xb") as file:
                file.write(body)
        else:
            sys.stdout.buffer.write(body)
        return 0
    except (OSError, UnicodeError, ValueError, TypeError, KeyError, RecursionError):
        # The source may contain private values, including in exception messages.
        sys.stdout.buffer.write(encode({"status": "USAGE_ERROR",
                                        "reason": "invalid evidence, scope, or local storage unavailable"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
