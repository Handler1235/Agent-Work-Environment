"""Install and maintain an AWE release with local Windows runtime executables."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
from uuid import uuid4

import release

SOURCE = Path(__file__).resolve().parent.parent
PORTABLE = "awe-portable"
INSTALLATION_ID = r"awe-[a-f0-9]{32}"
TASK_KEYS = {"project", "instance", "home", "work", "inputs", "artifacts", "refs", "windows", "web"}
PROVIDER_KEYS = {"id", "name", "mode", "task", "entry", "dependencies", "args", "env", "docs", "limits", "module"}


def directory(argument):
    path = Path(argument)
    release.require(path.is_absolute(), "INVALID_ROOT", "Use an absolute local directory path.")
    release.plain(path)
    path = path.resolve()
    release.require(path.parent != path and path.parent.is_dir(), "INVALID_ROOT",
                    "The parent of the selected root must already exist.")
    return path


def overlaps(first, second):
    return first.is_relative_to(second) or second.is_relative_to(first)


def observed(root, *, installation_id=None):
    data = release.read_deployment(root, installation_id=installation_id)
    release.require(data["host_installation"] == PORTABLE and re.fullmatch(INSTALLATION_ID, data["installation_id"]),
                    "DEPLOYMENT_INVALID", "This entry maintains only portable installations.")
    state = directory(data["task_state_root"])
    release.require(state.is_dir() and not overlaps(root, state),
                    "INVALID_TASK_ROOT", "The bound task state root is missing or overlaps this installation.")
    return data


def local_runtime(argument, kind):
    file = Path(argument)
    release.require(file.is_absolute() and file.is_file() and file.suffix.lower() == ".exe",
                    "RUNTIME_IDENTITY_MISMATCH", f"Supply the absolute file path of the local {kind} executable.")
    release.plain(file)
    file = file.resolve(strict=True)
    version = subprocess.run([str(file), "--version"], capture_output=True, check=False, timeout=15,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    pattern, minimum = ((r"v(\d+)\.(\d+)\.\d+.*", (18, 0)) if kind == "Node"
                        else (r"Python (\d+)\.(\d+)\.\d+.*", (3, 11)))
    output = version.stdout.decode("utf-8", errors="replace").strip()
    found = re.fullmatch(pattern, output)
    release.require(version.returncode == 0 and found and tuple(map(int, found.groups())) >= minimum,
                    "RUNTIME_VERSION_UNSUPPORTED", f"Expected {kind} {minimum[0]}.{minimum[1]}+.")
    return {"path": str(file), "sha256": release.hash_file(file), "version": output}


def provider_locator(value):
    release.require(isinstance(value, dict) and set(value) <= {"root", "path", "sha256"},
                    "PROVIDER_BINDING_INVALID", "Expected a Provider path locator.")
    path = value.get("path")
    release.require(value.get("root") == "absolute" and isinstance(path, str) and Path(path).is_absolute() and
                    re.fullmatch(release.SHA, value.get("sha256", "")),
                    "PROVIDER_BINDING_INVALID", "A local Provider needs an absolute path and SHA-256.")
    return value


def additional_providers(path):
    if path is None:
        return []
    raw, _ = release.read_object(Path(path).resolve())
    tools = raw.get("providers")
    release.require(raw.get("schema") == "awe.providers/v1" and isinstance(tools, list) and len(tools) <= 24,
                    "PROVIDER_BINDING_INVALID", "Expected an awe.providers/v1 file with at most 24 entries.")
    seen = {"files.exact"}
    for tool in tools:
        release.require(isinstance(tool, dict) and set(tool) <= PROVIDER_KEYS,
                        "PROVIDER_BINDING_INVALID", "Unexpected Provider field.")
        tool_id = tool.get("id")
        release.require(isinstance(tool_id, str) and re.fullmatch(r"[a-z][a-z0-9.-]{1,47}", tool_id) and tool_id not in seen,
                        "PROVIDER_BINDING_INVALID", "Provider IDs must be unique and canonical.")
        seen.add(tool_id)
        release.require(isinstance(tool.get("name"), str) and tool["name"] and
                        tool.get("mode") in {"exec", "windows-wrapper", "node-module"} and
                        isinstance(tool.get("task", False), bool),
                        "PROVIDER_BINDING_INVALID", "Expected a named Provider with a supported execution mode.")
        provider_locator(tool.get("entry"))
        if tool.get("mode") == "node-module":
            provider_locator(tool.get("module"))
        elif "module" in tool:
            raise release.DeploymentError("PROVIDER_BINDING_INVALID", "Only node-module accepts a module locator.")
        for key in ("dependencies", "docs"):
            items = tool.get(key, [])
            release.require(isinstance(items, list) and len(items) <= 24,
                            "PROVIDER_BINDING_INVALID", f"Expected a bounded list for {key}.")
            for item in items:
                provider_locator(item)
        args = tool.get("args", [])
        release.require(isinstance(args, list) and len(args) <= 48,
                        "PROVIDER_BINDING_INVALID", "Expected a bounded argv list.")
        for arg in args:
            if isinstance(arg, str):
                continue
            if isinstance(arg, dict) and set(arg) == {"task"}:
                release.require(tool.get("task") and arg["task"] in TASK_KEYS, "PROVIDER_BINDING_INVALID",
                                "Task argument replacement requires a declared task and a known key.")
            else:
                provider_locator(arg)
        env = tool.get("env", {})
        release.require(isinstance(env, dict) and len(env) <= 16 and
                        all(re.fullmatch(r"[A-Z][A-Z0-9_]{1,63}", k) and v in TASK_KEYS and tool.get("task")
                            for k, v in env.items()),
                        "PROVIDER_BINDING_INVALID", "Task environment bindings must name known task keys.")
        tool.setdefault("docs", [])
        tool.setdefault("limits", "")
        release.require(isinstance(tool["limits"], str), "PROVIDER_BINDING_INVALID", "Provider limits must be text.")
    return tools


def binding(runtime, metadata, optional):
    python = {"root": "absolute", **runtime["python"]}
    files = {"id": "files.exact", "name": "Exact file operations", "mode": "exec",
             "entry": python,
             "args": ["-I", "-S", "-B", "-X", "utf8", {"root": "awe", "path": "files/awe_files.py"}],
             "dependencies": [{"root": "awe", "path": "files/awe_files.py"}],
             "docs": [{"root": "awe", "path": "AGENT-ENTRY.md"}],
             "limits": "Explicit local file paths. Scoped operations support the provider's own input and output flags."}
    tools = [files, *optional]
    categories = [{"id": "files", "entries": [files["id"]], "scope": "Local standard-library file provider."}]
    if optional:
        categories.append({"id": "local-providers", "entries": [tool["id"] for tool in optional],
                           "scope": "Explicit user-installed providers; verify the individual provider contracts."})
    return {"schema": "awe.bindings/v1", "machine": metadata["machine"],
            "installation": PORTABLE, "runtime": runtime, "categories": categories, "tools": tools}


def read_active(root, metadata):
    pointer = root / "current.json"
    try:
        current, raw = release.read_object(pointer)
    except FileNotFoundError:
        return None, None
    release.require(current.get("schema") == "awe.current/v1" and
                    current.get("installation_id") == metadata["installation_id"] and
                    current.get("machine") == metadata["machine"] and
                    re.fullmatch(release.SHA, current.get("binding_sha256", "")) and
                    re.fullmatch(release.SHA, current.get("release_sha256", "")) and
                    re.fullmatch(release.VERSION, current.get("version", "")),
                    "CURRENT_POINTER_INVALID", "The pointer is not bound to this installation.")
    return current, release.digest(raw)


def status(root, verify=False, version=None):
    result = {"root": str(root), "deployment_state": "ABSENT", "current": None, "current_sha256": "ABSENT"}
    if not root.exists():
        return result
    metadata = observed(root)
    result.update(installation_id=metadata["installation_id"], task_state_root=metadata["task_state_root"],
                  deployment_state="INSTALLED_WITHOUT_DEFAULT")
    current, current_sha = read_active(root, metadata)
    if version is not None:
        selected, digest = release.validate_release(root, metadata, version)
        result["selected_release"] = {"version": version, "release_sha256": digest,
                                      "binding_sha256": selected["binding_sha256"]}
    if current is not None:
        if verify:
            manifest, digest = release.validate_release(root, metadata, current["version"])
        else:
            manifest, data = release.read_object(root / "versions" / current["version"] / "manifest.json")
            digest = release.digest(data)
        release.require(digest == current["release_sha256"] and manifest.get("binding_sha256") == current["binding_sha256"],
                        "CURRENT_POINTER_INVALID", "The active pointer differs from the staged release.")
        result.update(deployment_state="ACTIVE", current=current, current_sha256=current_sha,
                      full_release_verified=verify)
    return result


def closure():
    paths = ["src/awe.mjs", "files/awe_files.py", "usage/awe_usage.py"]
    files = {}
    for name in paths:
        path = SOURCE / name
        release.plain(path)
        files[name] = path.read_bytes()
    # Additional source modules for the usage CLI live in the same versioned directory.
    for path in sorted((SOURCE / "usage").glob("*.py")):
        release.plain(path)
        files[path.relative_to(SOURCE).as_posix()] = path.read_bytes()
    files["AGENT-ENTRY.md"] = (SOURCE / "public" / "AGENT-ENTRY.md").read_bytes()
    return files


def write_staged(root, metadata, bound, version):
    release.validate_runtimes(bound)
    for folder in ("versions", "bindings"):
        area = root / folder
        release.plain(area)
        area.mkdir(exist_ok=True)
    return release.write_release(root, metadata, bound, closure(), (SOURCE / "deploy/awe.ps1").read_bytes(),
                                 (SOURCE / "public/bootstrap-entry.md").read_bytes(), version)


def install(args, root):
    state = directory(args.state_root)
    release.require(not overlaps(root, state) and not state.exists() and not root.exists() and
                    not SOURCE.is_relative_to(state) and not SOURCE.is_relative_to(root),
                    "INSTALL_PREIMAGE_MISMATCH", "Choose distinct absent install and state roots outside the source root itself.")
    runtime = {"node": local_runtime(args.node, "Node"), "python": local_runtime(args.python or sys.executable, "Python")}
    metadata = {"schema": "awe.deployment/v1", "installation_id": "awe-" + uuid4().hex,
                "machine": socket.gethostname().upper(), "host_installation": PORTABLE, "task_state_root": str(state)}
    bound = binding(runtime, metadata, additional_providers(args.providers))
    # The existing writer contract locks this target's first placement without changing any pointer.
    lock = root.parent / (".awe-install-" + sha256(str(root).lower().encode()).hexdigest()[:24] + ".lock")
    try:
        release.write_new(lock, f"{os.getpid()}\n".encode("ascii"))
    except FileExistsError:
        raise release.DeploymentError("DEPLOYMENT_BUSY", "Inspect the initial-placement writer lock.")
    try:
        release.plain(root)
        release.plain(state)
        release.require(not root.exists() and not state.exists(), "INSTALL_PREIMAGE_MISMATCH",
                        "An installation or task state root appeared before first placement.")
        with release.scratch(root.parent, root.parent) as temporary:
            release.write_new(temporary / "deployment.json", release.encode(metadata))
            selected = write_staged(temporary, metadata, bound, args.version)
            # Use the marker and the validated inventory before placement. The state directory
            # has not yet been created; the same switch implementation verifies the release.
            activate = argparse.Namespace(version=selected["version"], expected_sha256="ABSENT")
            release.switch(activate, temporary, installation_id=metadata["installation_id"],
                           release_sha256=selected["release_sha256"])
            release.plain(state)
            state.mkdir()
            try:
                release.plain(root)
                temporary.rename(root)
            except OSError:
                # Remove only the empty leaf created by this invocation, without touching either root's parents.
                release.plain(state)
                if not any(state.iterdir()):
                    state.rmdir()
                raise
    finally:
        lock.unlink()
    return status(root, verify=True)


def stage(args, root):
    metadata = observed(root, installation_id=args.installation_id)
    with release.writer(root):
        metadata = observed(root, installation_id=args.installation_id)
        current, _ = read_active(root, metadata)
        old = {}
        if current is not None:
            file = root / "bindings" / (current["binding_sha256"] + ".json")
            old, raw = release.read_object(file)
            release.require(release.digest(raw) == current["binding_sha256"],
                            "BINDING_IDENTITY_MISMATCH", "The current binding bytes changed.")
        previous = old.get("runtime", {})
        runtime = {
            "node": (local_runtime(args.node, "Node") if args.node else previous.get("node")),
            "python": (local_runtime(args.python, "Python") if args.python else previous.get("python"))
        }
        release.require(all(runtime.values()), "RUNTIME_IDENTITY_MISMATCH",
                        "Supply both local runtime paths when no active version supplies them.")
        optional = (additional_providers(args.providers) if args.providers is not None
                    else [tool for tool in old.get("tools", []) if tool["id"] != "files.exact"])
        return write_staged(root, metadata, binding(runtime, metadata, optional), args.version)


def sha_form(value):
    if not re.fullmatch(release.SHA, value.lower()):
        raise argparse.ArgumentTypeError("expected a SHA-256")
    return value.lower()


def current_form(value):
    return value if value == "ABSENT" else sha_form(value)


def identity_form(value):
    if not re.fullmatch(INSTALLATION_ID, value):
        raise argparse.ArgumentTypeError("use installation_id returned by status")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Absolute user-selected installation directory.")
    sub = parser.add_subparsers(dest="command", required=True)
    inspect = sub.add_parser("status")
    inspect.add_argument("--verify", action="store_true")
    inspect.add_argument("--version")
    first = sub.add_parser("install")
    first.add_argument("--state-root", required=True)
    first.add_argument("--node", required=True)
    first.add_argument("--python")
    first.add_argument("--providers")
    first.add_argument("--version")
    prepare = sub.add_parser("stage")
    prepare.add_argument("--installation-id", type=identity_form, required=True)
    prepare.add_argument("--node")
    prepare.add_argument("--python")
    prepare.add_argument("--providers")
    prepare.add_argument("--version")
    for operation in ("switch", "rollback", "disable"):
        writer = sub.add_parser(operation)
        writer.add_argument("--installation-id", type=identity_form, required=True)
        writer.add_argument("--expected-sha256", type=current_form, required=True)
        if operation != "disable":
            writer.add_argument("--version", required=True)
            writer.add_argument("--release-sha256", type=sha_form, required=True)
    args = parser.parse_args()
    try:
        release.require(os.name == "nt", "MACHINE_MISMATCH", "This installer targets Windows.")
        root = directory(args.root)
        if args.command == "status":
            data = status(root, args.verify, args.version)
        elif args.command == "install":
            data = install(args, root)
        elif args.command == "stage":
            data = stage(args, root)
        elif args.command == "disable":
            data = release.disable(args, root, installation_id=args.installation_id, open_selected=observed)
        else:
            data = release.switch(args, root, installation_id=args.installation_id,
                                  release_sha256=args.release_sha256, open_selected=observed)
        result = {"status": "OK", "data": data}
    except release.DeploymentError as error:
        code, message = error.args
        result = {"status": code, "error": message}
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        result = {"status": "MAINTENANCE_ERROR", "error": str(error)}
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return 0 if result["status"] == "OK" else 2


if __name__ == "__main__":
    raise SystemExit(main())
