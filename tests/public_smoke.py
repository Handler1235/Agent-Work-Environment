"""Exercise the published Windows source without any optional provider or private binding."""

from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parents[1]


def run(executable, *args, expected=0, cwd=SOURCE):
    command = [str(executable), *map(str, args)]
    result = subprocess.run(command, cwd=cwd, capture_output=True, timeout=90)
    if result.returncode != expected:
        raise AssertionError((command, result.returncode, result.stdout.decode("utf-8", "replace"),
                              result.stderr.decode("utf-8", "replace")))
    return result.stdout


def envelope(executable, *args, expected="OK"):
    answer = json.loads(run(executable, *args, expected=0 if expected == "OK" else 2))
    assert answer["status"] == expected, answer
    return answer.get("data", answer)


def main():
    node = shutil.which("node.exe")
    powershell = shutil.which("pwsh.exe")
    assert node and powershell, "Use Windows with Node.js and PowerShell installed."
    with tempfile.TemporaryDirectory(prefix="awe-source-") as scratch:
        scope = Path(scratch).resolve()
        install, state, project = (scope / name for name in ("安装 root", "task state", "工程 root"))
        project.mkdir()
        maintain = (sys.executable, "-B", SOURCE / "deploy/portable.py", "--root", install)
        stable = (powershell, "-NoLogo", "-NoProfile", "-File", install / "awe.ps1")
        initial = envelope(*maintain, "install", "--state-root", state, "--node", Path(node).resolve(),
                           "--python", Path(sys.executable).resolve(), "--version", "ci-blue")
        installation_id = initial["installation_id"]
        assert initial["current"]["version"] == "ci-blue"
        blue_sha = initial["current_sha256"]
        blue_release = initial["current"]["release_sha256"]
        assert envelope(*maintain, "status", "--verify")["current_sha256"] == blue_sha
        assert envelope(*stable, "env")["installation_id"] == installation_id
        assert any("files.exact" in category["entries"] for category in envelope(*stable, "list")["categories"])

        usage = (sys.executable, "-B", install/"versions"/"ci-blue"/"usage"/"awe_usage.py", "--state-root", state)
        intake = ("--project", "synthetic", "--origin", "synthetic", "--id", "file-smoke")
        assert json.loads(run(*usage, "task-start", *intake))["inserted"]
        assert not json.loads(run(*usage, "task-start", *intake))["inserted"]
        spec = project / "spec.json"
        spec.write_text(json.dumps({"goal": "Synthetic source regression", "authorization_ref": "Owned fixture."}),
                        encoding="utf-8")
        task = envelope(*stable, "task", "prepare", "--from", spec, "--business-root", project)
        context = Path(task["paths"]["context"])
        old_bytes = context.read_bytes()
        assert task["installation_version"] == "ci-blue" and Path(task["task_state_root"]) == state
        recipe = envelope(*stable, "resolve", "files.exact", "--task", context)
        source = project / "原字节.txt"
        source.write_bytes("00313\r\n\r\nUTF-8 🧪 2.5300\r\n".encode())
        result = Path(task["paths"]["artifacts"]) / "copy.txt"
        run(recipe["executable"], *recipe["argv_prefix"], "copy", source, "--output", result,
            cwd=Path(recipe["cwd"]))
        assert hashlib.sha256(source.read_bytes()).digest() == hashlib.sha256(result.read_bytes()).digest()

        green = envelope(*maintain, "stage", "--installation-id", installation_id, "--version", "ci-green")
        envelope(*maintain, "switch", "--installation-id", installation_id, "--version", "ci-green",
                 "--expected-sha256", "0" * 64, "--release-sha256", green["release_sha256"],
                 expected="CURRENT_PREIMAGE_MISMATCH")
        switched = envelope(*maintain, "switch", "--installation-id", installation_id, "--version", "ci-green",
                            "--expected-sha256", blue_sha, "--release-sha256", green["release_sha256"])
        assert envelope(*stable, "task", "show", "--task", context)["installation_version"] == "ci-blue"
        envelope(*maintain, "disable", "--installation-id", installation_id,
                 "--expected-sha256", switched["current_sha256"])
        envelope(*stable, "env", expected="CURRENT_NOT_SET")
        assert envelope(*stable, "task", "show", "--task", context)["work_id"] == task["work_id"]
        restored = envelope(*maintain, "rollback", "--installation-id", installation_id, "--version", "ci-blue",
                            "--release-sha256", blue_release, "--expected-sha256", "ABSENT")
        assert restored["current_sha256"] == blue_sha and context.read_bytes() == old_bytes

        native = project / "synthetic-events.jsonl"
        marker = "private-synthetic-output-must-not-survive"
        rows = [
            {"type": "thread.started", "thread_id": "synthetic-thread"},
            {"type": "turn.started"},
            {"type": "item.completed", "item": {"id": "synthetic-command", "type": "command_execution",
             "status": "completed", "exit_code": 0, "command": "echo synthetic",
             "aggregated_output": marker}},
            {"type": "turn.completed", "usage": {"input_tokens": 60, "cached_input_tokens": 7, "output_tokens": 8}},
        ]
        native.write_bytes(b"".join((json.dumps(row)+"\n").encode() for row in rows))
        run(*usage, "task-close", *intake, "--usage", "used", "--verification", "verified", "--evidence", result)
        adoption = json.loads(run(*usage, "task-report", "--project", "synthetic", "--origin", "synthetic"))
        assert (adoption["total"], adoption["used"], adoption["used_task_verification"]["verified"]) == (1, 1, 1)
        collect = ("collect", "--project", "synthetic", "--task", context, "--origin", "synthetic",
                   "--codex-events", native)
        run(*usage, *collect)
        journal = state/"usage"/"events"
        events = sorted(journal.glob("*.json"))
        assert events
        contents = {f.name:f.read_bytes() for f in events}
        assert all(marker.encode() not in body for body in contents.values())
        run(*usage, *collect)
        assert contents == {f.name:f.read_bytes() for f in journal.glob("*.json")}
        exported = run(*usage, "export", "--format", "json")
        assert json.loads(exported)["token_usage"]["synthetic"]["input_tokens"]["observed_total"] == 60
        assert marker.encode() not in exported and b"synthetic-thread" not in exported
    print("PASS: portable install, exact-byte files, version-safe tasks and private journal export")


if __name__ == "__main__":
    main()
