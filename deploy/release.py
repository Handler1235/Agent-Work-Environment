"""Shared immutable release inventory, verification and pointer operations."""
from contextlib import contextmanager
from hashlib import file_digest, sha256
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import socket
import stat
from uuid import uuid4

VERSION = r"[a-z][a-z0-9-]{2,79}"
SHA = r"[0-9a-f]{64}"


class DeploymentError(Exception):
    pass


def require(condition, code, explanation):
    if not condition:
        raise DeploymentError(code, explanation)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")


def digest(data):
    return sha256(data).hexdigest()


def hash_file(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def plain(path):
    # lstat detects a junction without following it.
    for item in (*reversed(path.parents), path):
        try:
            attributes = item.lstat().st_file_attributes
        except FileNotFoundError:
            continue
        require(not attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                "PATH_REPARSE_POINT", f"Reparse point in deployment path: {item}")


def read_object(path):
    plain(path)
    with path.open("rb") as stream:
        raw = stream.read(65537)
    require(len(raw) <= 65536, "DEPLOYMENT_METADATA_LIMIT", f"Metadata exceeds 64 KiB: {path}")
    value = json.loads(raw.decode("utf-8"))
    require(isinstance(value, dict), "DEPLOYMENT_INVALID", f"Expected a JSON object: {path}")
    return value, raw


def write_new(path, data):
    plain(path)
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def read_deployment(root, *, installation_id=None):
    metadata, _ = read_object(root / "deployment.json")
    identity = metadata.get("installation_id")
    require(metadata.get("schema") == "awe.deployment/v1" and
            metadata.get("machine") == socket.gethostname().upper() and
            isinstance(identity, str) and re.fullmatch(r"[a-z][a-z0-9-]{1,31}-[a-f0-9]{32}", identity) and
            isinstance(metadata.get("host_installation"), str) and metadata["host_installation"],
            "DEPLOYMENT_INVALID", "Expected the deployment identity of the local Windows host.")
    require(installation_id is None or identity == installation_id,
            "INSTALLATION_ID_MISMATCH", "The actual installation identity differs from the expected value.")
    return metadata


def validate_runtimes(binding):
    for runtime in ("node", "python"):
        spec = binding["runtime"][runtime]
        path = Path(spec["path"])
        require(path.is_absolute() and spec.get("sha256") and re.fullmatch(SHA, spec["sha256"]),
                "RUNTIME_IDENTITY_MISMATCH", f"The local {runtime} path and SHA-256 must be explicit.")
        plain(path)
        require(path.is_file() and hash_file(path) == spec["sha256"],
                "RUNTIME_IDENTITY_MISMATCH", f"The local {runtime} executable differs from the bound bytes.")
    for tool in binding["tools"]:
        locators = [tool.get("entry"), *tool.get("dependencies", ()), *tool.get("docs", ()), tool.get("module")]
        locators.extend(arg for arg in tool.get("args", ()) if isinstance(arg, dict) and "root" in arg)
        for locator in locators:
            if locator is None or locator.get("root") != "absolute":
                continue
            target = Path(locator["path"])
            pin = locator.get("sha256", "")
            require(target.is_absolute() and re.fullmatch(SHA, pin),
                    "PROVIDER_IDENTITY_MISMATCH", "An external provider must have a local path and SHA-256.")
            plain(target)
            require(target.is_file() and hash_file(target) == pin,
                    "PROVIDER_IDENTITY_MISMATCH", f"Local provider bytes changed: {tool['id']}")


@contextmanager
def writer(root):
    lock = root / ".write.lock"
    try:
        write_new(lock, f"{os.getpid()}\n".encode())
    except FileExistsError:
        raise DeploymentError("DEPLOYMENT_BUSY", "Inspect the existing deployment writer lock.")
    try:
        yield
    finally:
        lock.unlink()


@contextmanager
def scratch(root, parent):
    target = parent / (".stage-" + uuid4().hex)
    target.mkdir()
    try:
        yield target
    finally:
        if target.exists():
            plain(target)
            resolved = target.resolve()
            require(resolved.is_relative_to(root.resolve()) and resolved != root.resolve(),
                    "UNSAFE_INSTALL_ROOT", "The temporary stage escaped the deployment root.")
            shutil.rmtree(resolved)


def ensure_inventory(root, inventory, extra, code):
    names = {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
    require(names == set(inventory) | {extra}, code, "The staged inventory differs from the manifest.")
    for name, expected in inventory.items():
        local = root / PurePosixPath(name)
        plain(local)
        require(hash_file(local) == expected, code, f"Staged file differs: {name}")


def safe_member(name):
    path = PurePosixPath(name)
    return (path.as_posix() == name and not path.is_absolute() and bool(path.parts) and
            all(piece not in {".", ".."} and not re.search(r'[:\\<>\"|?*]|[. ]$', piece) and
                not Path(piece).is_reserved() for piece in path.parts))


def validate_release(root, metadata, version):
    require(re.fullmatch(VERSION, version), "INVALID_VERSION", "Use a bounded lowercase release ID.")
    release = root / "versions" / version
    manifest, raw = read_object(release / "manifest.json")
    digest_of_binding = manifest["binding_sha256"]
    require(manifest["schema"] == "awe.release/v1" and manifest["version"] == version and
            manifest["machine"] == metadata["machine"] and manifest["installation_id"] == metadata["installation_id"] and
            re.fullmatch(SHA, digest_of_binding), "RELEASE_IDENTITY_MISMATCH", "Invalid staged release identity.")
    binding, bound = read_object(root / "bindings" / (digest_of_binding + ".json"))
    require(digest(bound) == digest_of_binding and binding["schema"] == "awe.bindings/v1" and
            binding["machine"] == metadata["machine"] and binding["installation"] == metadata["host_installation"] and
            binding.get("toolkit") == manifest.get("toolkit"),
            "BINDING_IDENTITY_MISMATCH", "The staged binding differs from the release.")
    for name, field in (("awe.ps1", "launcher_sha256"), ("AGENT-ENTRY.md", "entry_sha256")):
        file = root / name
        plain(file)
        require(hash_file(file) == manifest[field], "BOOTSTRAP_IDENTITY_MISMATCH",
                f"Stable deployment file differs: {name}")
    files = manifest["files"]
    require(all(map(safe_member, files)) and digest(encode(files)) == manifest["source_closure_sha256"],
            "RELEASE_IDENTITY_MISMATCH", "The staged source inventory changed.")
    ensure_inventory(release, files, "manifest.json", "RELEASE_IDENTITY_MISMATCH")
    if binding.get("toolkit") is None:
        validate_runtimes(binding)
    else:
        require(re.fullmatch(r"components/wuil-[0-9a-f]{24}", binding["toolkit"]),
                "BINDING_IDENTITY_MISMATCH", "Unexpected Toolkit path.")
        toolkit = root / binding["toolkit"]
        plain(toolkit / "TOOLKIT.json")
        toolkit_manifest = (toolkit / "TOOLKIT.json").read_bytes()
        require(digest(toolkit_manifest) == manifest["toolkit_manifest_sha256"] ==
                binding["source_pins"]["toolkit_manifest"]["sha256"],
                "TOOLKIT_IDENTITY_MISMATCH", "The staged Toolkit manifest differs from the deployment pin.")
        toolkit_files = json.loads(toolkit_manifest)["files"]
        ensure_inventory(toolkit, {name: row["sha256"] for name, row in toolkit_files.items()},
                         "TOOLKIT.json", "TOOLKIT_IDENTITY_MISMATCH")
    return manifest, digest(raw)


def same_or_new(path, data, code):
    plain(path)
    if path.exists():
        require(path.read_bytes() == data, code, "Existing bytes differ. Preserve this release and choose another.")
    else:
        write_new(path, data)


def write_release(root, metadata, binding, files, launcher, entry, version=None, toolkit_sha=None):
    """Commit an immutable release from its declared source inventory."""
    binding_data = encode(binding)
    binding_sha = digest(binding_data)
    same_or_new(root / "bindings" / (binding_sha + ".json"), binding_data, "BINDING_IDENTITY_MISMATCH")
    inventory = {name: digest(data) for name, data in files.items()}
    closure_sha = digest(encode(inventory))
    version = version or "awe-" + digest((closure_sha + binding_sha).encode())[:24]
    require(re.fullmatch(VERSION, version), "INVALID_VERSION", "Use a bounded lowercase release ID.")
    same_or_new(root / "awe.ps1", launcher, "BOOTSTRAP_IDENTITY_MISMATCH")
    same_or_new(root / "AGENT-ENTRY.md", entry, "DISCOVERY_IDENTITY_MISMATCH")
    manifest = {"schema": "awe.release/v1", "installation_id": metadata["installation_id"],
                "machine": metadata["machine"], "version": version, "binding_sha256": binding_sha,
                "source_closure_sha256": closure_sha, "files": inventory,
                "launcher_sha256": digest(launcher), "entry_sha256": digest(entry)}
    if binding.get("toolkit"):
        manifest.update(toolkit=binding["toolkit"], toolkit_manifest_sha256=toolkit_sha)
    raw = encode(manifest)
    release = root / "versions" / version
    if release.exists():
        plain(release / "manifest.json")
        require((release / "manifest.json").read_bytes() == raw, "VERSION_ALREADY_STAGED",
                "This identifier already belongs to another source snapshot.")
        validate_release(root, metadata, version)
    else:
        with scratch(root, root / "versions") as temporary:
            for name, data in files.items():
                destination = temporary / PurePosixPath(name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                write_new(destination, data)
            write_new(temporary / "manifest.json", raw)
            temporary.rename(release)
    return {"root": str(root), "installation_id": metadata["installation_id"], "version": version,
            "binding_sha256": binding_sha, "release_sha256": digest(raw), "source_closure_sha256": closure_sha,
            "current_changed": False}


def switch(args, root, *, installation_id=None, release_sha256=None, open_selected=None):
    open_selected = open_selected or read_deployment
    metadata = open_selected(root, installation_id=installation_id)
    with writer(root):
        if installation_id is not None:
            metadata = open_selected(root, installation_id=installation_id)
        pointer = root / "current.json"
        plain(pointer)
        before = read_object(pointer)[1] if pointer.exists() else None
        before_sha = digest(before) if before is not None else "ABSENT"
        expected = args.expected_sha256 if args.expected_sha256 == "ABSENT" else args.expected_sha256.lower()
        require(before_sha == expected, "CURRENT_PREIMAGE_MISMATCH",
                "The observed current pointer changed. Read its current digest before choosing again.")
        manifest, manifest_sha = validate_release(root, metadata, args.version)
        require(release_sha256 is None or release_sha256 == manifest_sha, "TARGET_RELEASE_MISMATCH",
                "The validated target release differs from the expected manifest bytes.")
        raw = encode({"schema": "awe.current/v1", "installation_id": metadata["installation_id"], "machine": metadata["machine"],
                      "version": args.version, "release_sha256": manifest_sha,
                      "binding_sha256": manifest["binding_sha256"]})
        if raw != before:
            temporary = root / (".current-" + uuid4().hex + ".tmp")
            write_new(temporary, raw)
            try:
                latest = read_object(pointer)[1] if pointer.exists() else None
                require(latest == before, "CURRENT_PREIMAGE_MISMATCH",
                        "Current changed while validating the selected release.")
                try:
                    if before is None:
                        temporary.rename(pointer)
                    else:
                        os.replace(temporary, pointer)
                except OSError as error:
                    raise DeploymentError("CURRENT_REPLACE_FAILED",
                                          f"Atomic pointer replacement failed (WinError {error.winerror}).")
            finally:
                temporary.unlink(missing_ok=True)
        require(pointer.read_bytes() == raw, "CURRENT_READBACK_MISMATCH", "Current changed after replacement.")
    return {"root": str(root), "installation_id": metadata["installation_id"], "version": args.version,
            "previous_sha256": before_sha, "current_sha256": digest(raw), "release_sha256": manifest_sha,
            "binding_sha256": manifest["binding_sha256"], "current_changed": raw != before}


def disable(args, root, *, installation_id=None, open_selected=None):
    open_selected = open_selected or read_deployment
    metadata = open_selected(root, installation_id=installation_id)
    with writer(root):
        if installation_id is not None:
            metadata = open_selected(root, installation_id=installation_id)
        pointer = root / "current.json"
        plain(pointer)
        require(pointer.is_file(), "CURRENT_NOT_SET", "There is no active pointer to withdraw.")
        before = read_object(pointer)[1]
        before_sha = digest(before)
        require(before_sha == args.expected_sha256.lower(), "CURRENT_PREIMAGE_MISMATCH",
                "The current pointer changed. Read the current digest before disabling.")
        inactive = root / "inactive"
        plain(inactive)
        inactive.mkdir(exist_ok=True)
        escrow = inactive / f"current-{before_sha}-{uuid4().hex}.json"
        require(read_object(pointer)[1] == before, "CURRENT_PREIMAGE_MISMATCH",
                "Current changed while preparing the escrow directory.")
        try:
            pointer.rename(escrow)
        except OSError as error:
            raise DeploymentError("CURRENT_REPLACE_FAILED",
                                  f"Atomic pointer withdrawal failed (WinError {error.winerror}).")
        require(not pointer.exists() and escrow.read_bytes() == before,
                "CURRENT_READBACK_MISMATCH", "Escrow or current changed after withdrawal.")
    return {"root": str(root), "installation_id": metadata["installation_id"], "previous_sha256": before_sha,
            "current_sha256": "ABSENT", "escrow": str(escrow), "current_changed": True}
