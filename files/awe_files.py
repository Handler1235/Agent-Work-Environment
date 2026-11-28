"""Read or create explicitly named local file artifacts without rewriting inputs."""

import argparse
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import zipfile


class FileError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class NumberLexeme(str):
    """Identify numbers when Python projects them to lossless JSON strings."""


def positive(value):
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return parsed


def nonnegative(value):
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must be nonnegative")
    return parsed


def page_size(value):
    parsed = positive(value)
    if parsed > 1000:
        raise argparse.ArgumentTypeError("must not exceed 1000")
    return parsed


def require_scope(path, root, field):
    if root is not None:
        root = root.resolve(strict=True)
        if not root.is_dir() or not path.is_relative_to(root):
            raise FileError("OUT_OF_SCOPE", f"{field} is outside the explicitly selected root")


def stat_key(snapshot):
    return (
        snapshot.st_dev, snapshot.st_ino, snapshot.st_size,
        snapshot.st_mtime_ns, snapshot.st_ctime_ns,
    )


def ensure_stable(stream, path, before):
    if stat_key(os.fstat(stream.fileno())) != stat_key(before) or stat_key(path.stat()) != stat_key(before):
        raise FileError("SOURCE_CHANGED", "Source changed while it was being read")


def read_source(options):
    path = options.source.resolve(strict=True)
    require_scope(path, options.source_root, "source")
    if not stat.S_ISREG(path.stat().st_mode):
        raise FileError("NOT_FILE", "Source is not a regular file")
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        digest = hashlib.sha256()
        data = None
        if options.command == "inspect":
            digest = hashlib.file_digest(stream, "sha256")
            result = {}
        elif options.command == "zip":
            if before.st_size > options.max_bytes:
                raise FileError("INPUT_LIMIT", f"Archive exceeds {options.max_bytes} bytes")
            digest = hashlib.file_digest(stream, "sha256")
            stream.seek(0)
            result = zip_directory(stream, options.offset, options.limit)
        else:
            if before.st_size > options.max_bytes:
                raise FileError("INPUT_LIMIT", f"Source exceeds {options.max_bytes} bytes")
            data = stream.read(options.max_bytes + 1)
            if len(data) != before.st_size:
                raise FileError("SOURCE_CHANGED", "Source length changed while it was being read")
            digest.update(data)
            result = {}
        ensure_stable(stream, path, before)
    return {"path": str(path), "bytes": before.st_size, "sha256": digest.hexdigest()}, data, result


def zip_directory(stream, offset, limit):
    with zipfile.ZipFile(stream) as archive:
        infos = archive.infolist()
        items = []
        for info in infos[offset:offset + limit]:
            name = info.orig_filename
            parts = name.replace("\\", "/").split("/")
            items.append({
                "name": name,
                "bytes": info.file_size,
                "compressed_bytes": info.compress_size,
                "directory": info.is_dir(),
                "symlink": stat.S_ISLNK(info.external_attr >> 16),
                "encrypted": bool(info.flag_bits & 1),
                "unsafe_path": not parts[0] or ".." in parts or "\x00" in name or any(":" in part for part in parts),
            })
        return page_result("members", items, len(infos), offset) | {"members_extracted": 0}


def page_result(field, items, total, offset):
    return {
        "offset": offset,
        "returned": len(items),
        "total": total,
        "next_offset": offset + len(items) if offset + len(items) < total else None,
        field: items,
    }


def detect_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise FileError("DUPLICATE_JSON_KEY", "JSON contains a duplicate object key")
        result[key] = value
    return result


def reject_constant(_):
    raise FileError("INVALID_JSON", "NaN and infinite values are outside the JSON number grammar")


def json_pointer(value, pointer):
    if pointer and not pointer.startswith("/"):
        raise FileError("INVALID_POINTER", "A nonempty JSON Pointer must start with '/'")
    for token in pointer[1:].split("/") if pointer else ():
        if re.search(r"~(?:[^01]|$)", token):
            raise FileError("INVALID_POINTER", "JSON Pointer escapes must be ~0 or ~1")
        key = token.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and key in value:
            value = value[key]
        elif isinstance(value, list) and re.fullmatch(r"(?:0|[1-9][0-9]{0,19})", key) and int(key) < len(value):
            value = value[int(key)]
        else:
            raise FileError("POINTER_NOT_FOUND", "JSON Pointer does not identify a value")
    return value


def number_pointers(value, path=""):
    if isinstance(value, NumberLexeme):
        yield path
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from number_pointers(child, f"{path}/{index}")
    elif isinstance(value, dict):
        for key, child in value.items():
            escaped = key.replace("~", "~0").replace("/", "~1")
            yield from number_pointers(child, f"{path}/{escaped}")


def read_csv(text, offset, limit, max_bytes):
    csv.field_size_limit(max_bytes)
    rows = []
    total = 0
    with io.StringIO(text, newline="") as stream:
        for index, row in enumerate(csv.reader(stream, strict=True)):
            if offset <= index < offset + limit:
                rows.append(row)
            total += 1
    return page_result("rows", rows, total, offset)


def json_bytes(value):
    # Lone escaped UTF-16 surrogates may occur in JSON strings. Keep them as
    # JSON escapes rather than emitting malformed UTF-8.
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode(
        "utf-8", errors="backslashreplace"
    )


def choose_payload(options, data, result):
    if options.command == "inspect":
        return result, None
    if options.command == "zip":
        if options.output is not None:
            return {key: value for key, value in result.items() if key != "members"}, json_bytes(result)
        return result, None
    if options.command == "copy":
        return {"format": "bytes"}, data
    if options.command == "text":
        end = len(data) if options.end is None else options.end
        if not options.start <= end <= len(data):
            raise FileError("INVALID_RANGE", "Require 0 <= start <= end <= source bytes")
        data.decode("utf-8")
        selected = data[options.start:end]
        text = selected.decode("utf-8")
        details = {"encoding": "UTF-8", "start": options.start, "end": end, "complete": options.start == 0 and end == len(data)}
        return details | ({"text": text} if options.output is None else {}), selected
    text = data.decode("utf-8-sig")
    encoding = {"encoding": "UTF-8", "source_bom": data.startswith(b"\xef\xbb\xbf")}
    if options.command == "csv":
        result = encoding | read_csv(text, options.offset, options.limit, options.max_bytes)
        if options.output is None:
            return result, None
        summary = {key: value for key, value in result.items() if key != "rows"}
        return summary, json_bytes(result)
    value = json.loads(
        text, parse_int=NumberLexeme, parse_float=NumberLexeme,
        parse_constant=reject_constant, object_pairs_hook=detect_duplicate_keys,
    )
    if options.output is not None and options.pointer == "":
        return encoding | {"format": "original-json-bytes"}, data
    selected = json_pointer(value, options.pointer)
    result = encoding | {
        "pointer": options.pointer,
        "value": selected,
        "json_numbers": {"encoding": "decimal-lexeme-v1", "pointers": list(number_pointers(selected))},
    }
    if options.output is None:
        return result, None
    return encoding | {"format": "json-pointer-envelope", "pointer": options.pointer}, json_bytes(result)


def checked_output(options):
    if options.output is None:
        if options.output_root is not None:
            raise FileError("OUTPUT_REQUIRED", "--output-root requires --output")
        return None
    path = options.output.parent.resolve(strict=True) / options.output.name
    require_scope(path, options.output_root, "output")
    return path


def write_new(path, payload):
    try:
        output = path.open("xb")
    except FileExistsError as error:
        raise FileError("OUTPUT_EXISTS", "Output already exists") from error
    created = os.fstat(output.fileno())
    try:
        with output:
            output.write(payload)
    except OSError:
        try:
            if os.path.samestat(created, path.lstat()):
                path.unlink()
        except OSError:
            pass
        raise


def run(options):
    output = checked_output(options)
    identity, data, result = read_source(options)
    result, payload = choose_payload(options, data, result)
    if output is not None:
        if options.command == "inspect":
            payload = json_bytes({"source": identity})
        result["output"] = {"path": str(output), "bytes": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    receipt = json_bytes({"status": "OK", "command": options.command, "source": identity, "data": result})
    if len(receipt) > options.max_output_bytes:
        raise FileError("OUTPUT_LIMIT", "Result exceeds the stdout budget. Select a range/page or a new output file.")
    if output is not None:
        write_new(output, payload)
    return receipt


def parser():
    commands = argparse.ArgumentParser(description=__doc__)
    subcommands = commands.add_subparsers(dest="command", required=True)
    descriptions = {
        "inspect": "Read identity and SHA-256 only",
        "copy": "Copy original bytes to a new file",
        "text": "Read exact UTF-8 text, optionally as a byte range",
        "json": "Read strict UTF-8 JSON with preserved number lexemes",
        "csv": "Read UTF-8 CSV fields without implicit type conversion",
        "zip": "List archive members without extracting",
    }
    for name, description in descriptions.items():
        command = subcommands.add_parser(name, help=description)
        command.add_argument("source", type=Path)
        command.add_argument("--source-root", type=Path)
        command.add_argument("--output", type=Path, required=name == "copy")
        command.add_argument("--output-root", type=Path)
        if name != "inspect":
            command.add_argument("--max-bytes", type=positive, default=(256 if name == "zip" else 16) * 1024 * 1024)
        command.add_argument("--max-output-bytes", type=positive, default=256 * 1024)
        if name == "text":
            command.add_argument("--start", type=nonnegative, default=0)
            command.add_argument("--end", type=nonnegative)
        elif name == "json":
            command.add_argument("--pointer", default="")
        elif name in {"csv", "zip"}:
            command.add_argument("--offset", type=nonnegative, default=0)
            command.add_argument("--limit", type=page_size, default=100)
    return commands


def main(argv=None):
    options = parser().parse_args(argv)
    try:
        sys.stdout.buffer.write(run(options))
    except FileError as error:
        sys.stderr.buffer.write(json_bytes({"status": error.code, "message": str(error)}))
        return 1
    except (OSError, ValueError, csv.Error, zipfile.BadZipFile, OverflowError, RecursionError) as error:
        sys.stderr.buffer.write(json_bytes({"status": "UNAVAILABLE", "error": type(error).__name__, "message": str(error)}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
