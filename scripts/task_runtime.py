from __future__ import annotations

import errno
import os
import shutil
import socket
import subprocess
import sys
import tomllib
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from approved_index_config import UNSAFE_UV_ENVIRONMENT_VARIABLES  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
API_DIR = SRC / "api"
PUBLISHER_DIR = SRC / "external-sli-publisher"
WORKFLOWS_DIR = ROOT / ".github" / "workflows"
DOCKER_SOCKET = "/var/run/docker.sock"
DOCKER_WINDOWS_PIPE = r"\\.\pipe\docker_engine"


def print_step(message: str) -> None:
    print(f"-> {message}")


def print_success(message: str) -> None:
    print(f"ok: {message}")


def require_command(command: str) -> None:
    if shutil.which(command) is None:
        print(f"error: {command} not found", file=sys.stderr)
        raise SystemExit(1)


def resolve_command(args: Sequence[str]) -> list[str]:
    resolved_args = list(args)
    executable = shutil.which(resolved_args[0])
    if executable:
        resolved_args[0] = executable
    return resolved_args


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env.pop("VIRTUAL_ENV", None)
    for name in UNSAFE_UV_ENVIRONMENT_VARIABLES:
        env.pop(name, None)
    for name in tuple(env):
        normalized_name = name.upper()
        if normalized_name.startswith("UV_INDEX_") and normalized_name.endswith(
            ("_USERNAME", "_PASSWORD")
        ):
            env.pop(name, None)
    env.setdefault("PYTHONUTF8", "1")
    if extra:
        env.update(extra)
    return env


def workspace_manifest_names(project_bytes: bytes) -> list[str]:
    """Return repository-relative manifests for the uv workspace."""
    project = tomllib.loads(project_bytes.decode("utf-8"))
    members = project["tool"]["uv"]["workspace"]["members"]
    manifests = ["pyproject.toml"]
    for member in members:
        path = PurePosixPath(member)
        if path.is_absolute() or ".." in path.parts or any(c in member for c in "*?["):
            raise ValueError(f"Unsupported workspace path: {member}")
        manifests.append(str(path / "pyproject.toml"))
    return manifests


def run(
    args: Sequence[str],
    *,
    cwd: Path = ROOT,
    env: dict[str, str] | None = None,
    check: bool = True,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[bytes]:
    completed = subprocess.run(
        resolve_command(args),
        cwd=cwd,
        env=child_env(env),
        check=False,
        timeout=timeout,
    )
    if check and completed.returncode != 0:
        raise SystemExit(completed.returncode)
    return completed


def command_output(
    args: Sequence[str],
    *,
    cwd: Path = ROOT,
    allow_failure: bool = False,
    quiet_stderr: bool = False,
    timeout: float | None = None,
    env: dict[str, str] | None = None,
) -> str:
    completed = subprocess.run(
        resolve_command(args),
        cwd=cwd,
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL if quiet_stderr else subprocess.PIPE,
        env=child_env(env),
        text=True,
        timeout=timeout,
    )
    if completed.returncode != 0 and not allow_failure:
        if completed.stderr:
            print(completed.stderr, file=sys.stderr, end="")
        raise SystemExit(completed.returncode)
    return completed.stdout.strip()


def docker_mount(path: Path, target: str) -> str:
    return f"type=bind,source={path},target={target}"


def require_unsandboxed_docker_socket() -> None:
    """Fail in a form that lets Copilot offer to rerun outside its sandbox.

    Copilot does not recognize the error Docker 29 prints when the macOS or
    Windows sandbox denies its Docker endpoint. See D-18 in docs/workarounds.md
    for the removal condition.
    """
    if os.environ.get("DOCKER_HOST"):
        return
    if sys.platform == "darwin":
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            try:
                client.connect(DOCKER_SOCKET)
            except OSError as error:
                # The sandbox reports EPERM; ordinary file permissions report EACCES.
                if error.errno != errno.EPERM:
                    return
                print(
                    f"dial unix {DOCKER_SOCKET}: connect: operation not permitted",
                    file=sys.stderr,
                )
                raise SystemExit(1) from error
    elif sys.platform == "win32":
        try:
            fd = os.open(DOCKER_WINDOWS_PIPE, os.O_RDWR)
        except PermissionError as error:
            print(
                f"file system sandbox blocked: cannot connect to {DOCKER_WINDOWS_PIPE}",
                file=sys.stderr,
            )
            raise SystemExit(1) from error
        except OSError:
            return
        os.close(fd)
