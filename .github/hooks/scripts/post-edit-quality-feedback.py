# /// script
# requires-python = ">=3.13"
# ///
"""postToolUse hook: run edit-time quality checks and report feedback.

Runs after edit/create/write tool use:
  *.py    -> ruff check --fix + ruff format (workspace ruff config at the repo root)
  *.bicep -> bicep format with the CLI pinned in ci.yml, installed by build-bicep

When checks modify files or fail, emits additionalContext JSON for Copilot.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from shutil import which

COMMAND_TIMEOUT_SEC = 45
MAX_OUTPUT_CHARS = 1600
MAX_CONTEXT_CHARS = 4000

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from bicep_cli import (  # noqa: E402
    BicepCliUnavailableError,
    bicep_executable,
    bicep_runtime_env,
    pinned_bicep_version,
)


@dataclass(frozen=True)
class CommandResult:
    command: list[str]
    returncode: int | None
    stdout: str
    stderr: str
    cwd: Path | None = None
    timed_out: bool = False

    @property
    def failed(self) -> bool:
        return self.timed_out or self.returncode is None or self.returncode != 0


def project_ruff_path() -> Path:
    if os.name == "nt":
        return REPO_ROOT / ".venv" / "Scripts" / "ruff.exe"
    return REPO_ROOT / ".venv" / "bin" / "ruff"


def to_text(value: str | bytes | None) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode(errors="replace")
    return value


def resolve_command(command: list[str]) -> list[str]:
    executable = command[0]
    if Path(executable).name != executable:
        return command

    candidates = [executable]
    if os.name == "nt" and not Path(executable).suffix:
        candidates = [
            f"{executable}.exe",
            f"{executable}.cmd",
            f"{executable}.bat",
            executable,
        ]

    for candidate in candidates:
        resolved = which(candidate)
        if resolved:
            return [resolved, *command[1:]]

    return command


def run_command(
    command: list[str],
    *,
    cwd: Path | None = None,
    timeout_sec: int = COMMAND_TIMEOUT_SEC,
    extra_env: dict[str, str] | None = None,
) -> CommandResult:
    resolved_command = resolve_command(command)
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    env.setdefault("PYTHONUTF8", "1")
    if extra_env:
        env.update(extra_env)
    try:
        completed = subprocess.run(
            resolved_command,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
            env=env,
        )
    except FileNotFoundError:
        return CommandResult(
            command=command,
            returncode=None,
            stdout="",
            stderr=f"Command not found: {command[0]}",
            cwd=cwd,
        )
    except OSError as exc:
        return CommandResult(
            command=command,
            returncode=None,
            stdout="",
            stderr=f"Could not start command {command[0]}: {exc}",
            cwd=cwd,
        )
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            command=command,
            returncode=None,
            stdout=to_text(exc.stdout),
            stderr=to_text(exc.stderr),
            cwd=cwd,
            timed_out=True,
        )

    return CommandResult(
        command=command,
        returncode=completed.returncode,
        stdout=completed.stdout or "",
        stderr=completed.stderr or "",
        cwd=cwd,
    )


def summarize_output(result: CommandResult) -> str:
    output = "\n".join(part for part in (result.stderr, result.stdout) if part.strip())
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    summary = "\n".join(lines)
    if not summary:
        return "No output captured."
    if len(summary) <= MAX_OUTPUT_CHARS:
        return summary
    return f"{summary[:MAX_OUTPUT_CHARS].rstrip()}..."


def command_label(result: CommandResult) -> str:
    rendered = (
        shlex.join(result.command)
        if os.name != "nt"
        else subprocess.list2cmdline(result.command)
    )
    if result.cwd is not None:
        try:
            rel = result.cwd.relative_to(REPO_ROOT)
            cwd_label = str(rel) if str(rel) not in (".", "") else "."
        except ValueError:
            cwd_label = str(result.cwd)
        return f"{rendered} (cwd: {cwd_label})"
    return rendered


def failure_message(path: Path, result: CommandResult) -> str:
    if result.timed_out:
        status = f"timed out after {COMMAND_TIMEOUT_SEC}s"
    elif result.returncode is None:
        status = "could not start"
    else:
        status = f"exited with code {result.returncode}"

    return (
        f"`{command_label(result)}` for `{path}` {status}. "
        f"Output summary: {summarize_output(result)}"
    )


def read_tool_args(raw_args: object) -> dict[str, object] | None:
    if isinstance(raw_args, str):
        try:
            parsed_args = json.loads(raw_args)
        except json.JSONDecodeError:
            return None
    else:
        parsed_args = raw_args

    if not isinstance(parsed_args, dict):
        return None
    return parsed_args


def additional_context(messages: list[str]) -> str:
    context = "postToolUse quality hook feedback:\n" + "\n".join(
        f"- {message}" for message in messages
    )
    if len(context) <= MAX_CONTEXT_CHARS:
        return context
    return f"{context[:MAX_CONTEXT_CHARS].rstrip()}..."


def emit_additional_context(messages: list[str]) -> None:
    if not messages:
        return
    json.dump({"additionalContext": additional_context(messages)}, sys.stdout)


def file_changed_message(path: Path) -> str:
    return (
        f"Quality hook modified `{path}`. Re-read the file before making "
        "further edits so subsequent changes use the latest content."
    )


def process_python(path: Path) -> list[str]:
    """Run ruff against *path* using the workspace config at the repo root."""

    try:
        absolute = path.resolve()
    except OSError:
        return []
    # Only act on files inside the repository to avoid surprises for ad-hoc edits.
    try:
        absolute.relative_to(REPO_ROOT)
    except ValueError:
        return []

    before = absolute.read_bytes()
    messages: list[str] = []
    ruff = project_ruff_path()
    if not ruff.is_file():
        return [
            "The project virtual environment does not contain ruff. Run the "
            "appropriate sync target before editing Python files."
        ]

    for command in (
        [
            str(ruff),
            "check",
            "--fix",
            "--quiet",
            str(absolute),
        ],
        [
            str(ruff),
            "format",
            "--quiet",
            str(absolute),
        ],
    ):
        result = run_command(command, cwd=REPO_ROOT)
        if result.failed:
            messages.append(failure_message(path, result))

    if absolute.exists() and absolute.read_bytes() != before:
        messages.append(file_changed_message(path))

    return messages


def _detect_eol(content: bytes) -> bytes:
    if b"\r\n" in content:
        return b"\r\n"
    return b"\n"


def _normalize_eol(content: bytes, eol: bytes) -> bytes:
    unified = content.replace(b"\r\n", b"\n")
    if eol == b"\n":
        return unified
    return unified.replace(b"\n", b"\r\n")


def process_bicep_format(path: Path) -> list[str]:
    try:
        version = pinned_bicep_version(REPO_ROOT)
    except BicepCliUnavailableError as error:
        return [
            f"Skipped Bicep format for `{path}`: cannot determine the pinned "
            f"Bicep CLI version: {error}"
        ]
    bicep = bicep_executable(REPO_ROOT, version)
    if not bicep.is_file():
        return [
            f"Skipped Bicep format for `{path}`: Bicep CLI v{version} pinned in "
            "ci.yml is not installed. Run the build-bicep target to install it."
        ]

    before = path.read_bytes()
    original_eol = _detect_eol(before)
    messages: list[str] = []

    format_result = run_command(
        [str(bicep), "format", str(path)], extra_env=bicep_runtime_env(bicep)
    )
    if format_result.failed:
        messages.append(failure_message(path, format_result))
    else:
        if path.exists():
            formatted = path.read_bytes()
            preserved = _normalize_eol(formatted, original_eol)
            if preserved != formatted:
                path.write_bytes(preserved)

    if path.exists() and path.read_bytes() != before:
        messages.append(file_changed_message(path))

    return messages


def target_path(data: dict[str, object]) -> Path | None:
    raw_args = data.get("toolArgs", data.get("tool_input", {}))
    tool_args = read_tool_args(raw_args)
    if tool_args is None:
        return None

    file_path = tool_args.get("path") or tool_args.get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return None
    return Path(file_path)


def main() -> None:
    raw = sys.stdin.read()
    if not raw.strip():
        return

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return

    tool_name = str(data.get("toolName", data.get("tool_name", ""))).lower()
    if tool_name not in ("edit", "create", "write"):
        return

    path = target_path(data)
    if path is None:
        return

    suffix = path.suffix.lower()
    if not path.exists():
        return

    messages: list[str] = []
    if suffix == ".py":
        messages = process_python(path)
    elif suffix == ".bicep":
        messages = process_bicep_format(path)

    emit_additional_context(messages)


if __name__ == "__main__":
    main()
