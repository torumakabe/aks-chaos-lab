from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from datetime import UTC, datetime, timedelta
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from public_lock import (  # noqa: E402
    PUBLIC_PYPI_INDEX,
    PublicLockError,
    validate_public_lock,
)
from renovate_contract import RELEASE_COOLDOWN_DAYS  # noqa: E402
from task_runtime import (  # noqa: E402
    API_DIR,
    ROOT,
    WORKFLOWS_DIR,
    command_output,
    print_step,
    print_success,
    require_command,
    resolve_command,
    run,
    workspace_manifest_names,
)


def target_check_uv_version() -> None:
    root_pyproject = tomllib.loads(
        (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    required_version = root_pyproject["tool"]["uv"].get("required-version", "")
    # Development machines keep uv at their tool manager's latest release, so
    # the workspace declares only a lower bound; an upper bound would reject
    # the host as soon as a new minor ships.
    required_match = re.fullmatch(r">=([0-9]+\.[0-9]+\.[0-9]+)", required_version)
    if required_match is None:
        print(
            "error: [tool.uv].required-version must be a >=X.Y.Z lower bound",
            file=sys.stderr,
        )
        raise SystemExit(1)
    minimum_text = required_match.group(1)
    minimum = tuple(int(part) for part in minimum_text.split("."))

    root_uv_config = ROOT / "uv.toml"
    if root_uv_config.exists():
        uv_config = tomllib.loads(root_uv_config.read_text(encoding="utf-8"))
        if "required-version" in uv_config:
            print(
                "error: root uv.toml must not override the workspace required-version",
                file=sys.stderr,
            )
            raise SystemExit(1)

    local_version_output = command_output(
        ["uv", "--version"], allow_failure=True, quiet_stderr=True
    )
    local_version = (
        local_version_output.split()[1] if local_version_output else "not installed"
    )

    dockerfile = (API_DIR / "Dockerfile").read_text(encoding="utf-8")
    docker_match = re.search(
        r"^FROM\s+astral/uv:"
        r"([0-9]+\.[0-9]+\.[0-9]+)(?:@sha256:[0-9a-f]+)?\s+AS\s+uv\s*$",
        dockerfile,
        flags=re.IGNORECASE | re.MULTILINE,
    )
    docker_version = docker_match.group(1) if docker_match else "not found"

    workflow_settings: list[
        tuple[Path, str | None, str | None, str | None, str | None]
    ] = []
    workflow_paths = sorted(
        (*WORKFLOWS_DIR.glob("*.yml"), *WORKFLOWS_DIR.glob("*.yaml"))
    )
    for workflow_path in workflow_paths:
        lines = workflow_path.read_text(encoding="utf-8").splitlines()
        for index, line in enumerate(lines):
            if "uses: astral-sh/setup-uv@" not in line:
                continue
            action_indent = len(line) - len(line.lstrip())
            with_indent: int | None = None
            with_child_indent: int | None = None
            version: str | None = None
            version_file: str | None = None
            resolution_strategy: str | None = None
            working_directory: str | None = None
            for candidate in lines[index + 1 :]:
                stripped_candidate = candidate.strip()
                if not stripped_candidate:
                    continue
                candidate_indent = len(candidate) - len(candidate.lstrip())
                if candidate_indent <= action_indent and candidate.lstrip().startswith(
                    "- "
                ):
                    break
                if with_indent is None:
                    if stripped_candidate == "with:":
                        with_indent = candidate_indent
                    continue
                if candidate_indent <= with_indent:
                    break
                if with_child_indent is None:
                    with_child_indent = candidate_indent
                if candidate_indent != with_child_indent:
                    continue
                setting_match = re.match(r"([a-z-]+):(?:\s*(.*))?$", stripped_candidate)
                if setting_match is None:
                    continue
                name, raw_value = setting_match.groups()
                value = (
                    (raw_value or "").split(" #", maxsplit=1)[0].strip().strip("\"'")
                )
                if name == "version":
                    version = value
                elif name == "version-file":
                    version_file = value
                elif name == "resolution-strategy":
                    resolution_strategy = value
                elif name == "working-directory":
                    working_directory = value
            workflow_settings.append(
                (
                    workflow_path,
                    version,
                    version_file,
                    resolution_strategy,
                    working_directory,
                )
            )

    print(f"  Required workspace uv:  {required_version}")
    print(f"  Local uv:               {local_version}")
    print(f"  Pinned Docker uv:       {docker_version}")
    print("  Workflow uv:            pyproject.toml lower bound")

    if docker_version != minimum_text:
        print(
            f"error: Docker uv ({docker_version}) must remain pinned to "
            f"the minimum workspace version ({minimum_text})",
            file=sys.stderr,
        )
        raise SystemExit(1)

    for (
        workflow_path,
        workflow_version,
        workflow_version_file,
        resolution_strategy,
        working_directory,
    ) in workflow_settings:
        if workflow_version is not None or workflow_version_file is not None:
            print(
                f"error: {workflow_path.relative_to(ROOT)} setup-uv "
                "must read required-version from the root pyproject.toml",
                file=sys.stderr,
            )
            raise SystemExit(1)
        if working_directory is not None:
            print(
                f"error: {workflow_path.relative_to(ROOT)} setup-uv must resolve "
                "required-version from the repository root",
                file=sys.stderr,
            )
            raise SystemExit(1)
        if resolution_strategy != "lowest":
            print(
                f"error: {workflow_path.relative_to(ROOT)} setup-uv must set "
                'resolution-strategy: "lowest"',
                file=sys.stderr,
            )
            raise SystemExit(1)

    local_match = re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", local_version)
    if local_match is None:
        print(
            f"error: Local uv version is unavailable or invalid ({local_version})",
            file=sys.stderr,
        )
        raise SystemExit(1)
    local = tuple(int(part) for part in local_version.split("."))
    if local < minimum:
        print(
            f"error: Local uv ({local_version}) does not satisfy {required_version}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    print_success(
        "Local uv is compatible; CI and Docker use the workspace minimum version"
    )


def target_check_public_lock() -> None:
    print_step("Checking public uv.lock package sources")
    try:
        validate_public_lock(ROOT / "pyproject.toml", ROOT / "uv.lock")
    except (OSError, PublicLockError, tomllib.TOMLDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    print_success("uv.lock contains only public PyPI package sources")


class LockCutoffError(RuntimeError):
    """The lock was not built with an acceptable release-age cutoff."""


def lock_cutoff_timestamp(now: datetime | None = None) -> str:
    """Return the resolution cutoff, floored to a UTC day to limit lock churn."""
    moment = (now or datetime.now(UTC)).astimezone(UTC) - timedelta(
        days=RELEASE_COOLDOWN_DAYS
    )
    midnight = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight.strftime("%Y-%m-%dT%H:%M:%SZ")


def recorded_lock_cutoff(lock_path: Path, now: datetime | None = None) -> str:
    """Return the cutoff recorded by `uv lock`, refusing a too-recent one."""
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    recorded = data.get("options", {}).get("exclude-newer")
    if not isinstance(recorded, str):
        raise LockCutoffError(
            "uv.lock records no resolution cutoff. Regenerate it with the "
            f"{ADOPT_LOCK_WORKFLOW} workflow and adopt the artifact."
        )
    try:
        moment = datetime.fromisoformat(recorded)
    except ValueError as error:
        raise LockCutoffError(
            f"uv.lock records an unreadable resolution cutoff: {recorded}"
        ) from error
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    # The generating run floors its own cutoff to a UTC day, so a lock created
    # just after midnight there is legitimately newer than the cutoff this
    # machine computes. Accept exactly one flooring period of clock skew.
    limit = datetime.fromisoformat(lock_cutoff_timestamp(now)) + timedelta(days=1)
    if moment > limit:
        raise LockCutoffError(
            f"uv.lock records a resolution cutoff that is too recent: {recorded}. "
            f"Regenerate it with the {ADOPT_LOCK_WORKFLOW} workflow."
        )
    return recorded


def target_lock_cutoff() -> None:
    print(lock_cutoff_timestamp())


def target_check_uv_lock() -> None:
    print_step("Checking uv.lock consistency")
    try:
        cutoff = recorded_lock_cutoff(ROOT / "uv.lock")
    except (LockCutoffError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    # Offline against the public index the lock records, so the check never
    # re-resolves through a machine-local index that cannot report upload dates
    # and never reaches the network from a development machine.
    completed = run(
        [
            "uv",
            "lock",
            "--check",
            "--offline",
            "--default-index",
            PUBLIC_PYPI_INDEX,
            "--exclude-newer",
            cutoff,
        ],
        cwd=ROOT,
        check=False,
    )
    if completed.returncode:
        print(
            "error: uv.lock does not match the workspace manifests.\n"
            f"Run the {ADOPT_LOCK_WORKFLOW} workflow for this commit and adopt "
            "its artifact with the adopt-public-lock task. Do not run `uv lock` "
            "locally: a lock resolved without the recorded cutoff fails this "
            "check and may reference versions the approved package index does "
            "not serve yet.",
            file=sys.stderr,
        )
        raise SystemExit(completed.returncode)
    print_success(f"uv.lock is consistent with the manifests (cutoff {cutoff})")


ADOPT_LOCK_WORKFLOW = "refresh-uv-lock.yml"
ADOPT_LOCK_ARTIFACT = "uv-lock-public"
ADOPT_LOCK_GIT_TIMEOUT_SECONDS = 30
ADOPT_LOCK_GH_TIMEOUT_SECONDS = 300


class AdoptPublicLockError(RuntimeError):
    """Stop the adoption before uv.lock is replaced."""


def adopt_lock_git(*args: str) -> bytes:
    result = subprocess.run(
        resolve_command(["git", "--no-pager", *args]),
        cwd=ROOT,
        capture_output=True,
        check=False,
        timeout=ADOPT_LOCK_GIT_TIMEOUT_SECONDS,
    )
    if result.returncode:
        raise AdoptPublicLockError(
            f"Git command failed: git {' '.join(args)}\n"
            f"{result.stderr.decode('utf-8', 'replace').strip()}"
        )
    return result.stdout


def adopt_lock_gh(*args: str) -> bytes:
    result = subprocess.run(
        resolve_command(["gh", *args]),
        cwd=ROOT,
        capture_output=True,
        check=False,
        timeout=ADOPT_LOCK_GH_TIMEOUT_SECONDS,
    )
    if result.returncode:
        raise AdoptPublicLockError(
            f"GitHub CLI command failed: gh {' '.join(args)}\n"
            f"{result.stderr.decode('utf-8', 'replace').strip()}"
        )
    return result.stdout


def adopt_lock_snapshot() -> str:
    """Return HEAD after refusing to adopt onto an unclean lock or manifest."""
    head = adopt_lock_git("rev-parse", "--verify", "HEAD").decode().strip()
    project_bytes = adopt_lock_git("show", f"{head}:pyproject.toml")
    try:
        manifests = workspace_manifest_names(project_bytes)
    except ValueError as error:
        raise AdoptPublicLockError(
            "Unsupported workspace member path in pyproject.toml."
        ) from error
    paths = ["uv.lock", *manifests]
    if adopt_lock_git("ls-files", "--unmerged", "--", *paths):
        raise AdoptPublicLockError(
            "uv.lock or a workspace manifest has unresolved conflicts."
        )
    if adopt_lock_git("diff", "--cached", "--name-only", head, "--", *paths):
        raise AdoptPublicLockError(
            "uv.lock or a workspace manifest has staged changes. "
            "Commit or reset them first."
        )
    if adopt_lock_git("diff", "--name-only", head, "--", *paths):
        raise AdoptPublicLockError(
            "uv.lock or a workspace manifest has uncommitted changes. "
            "Commit or reset them first."
        )
    return head


def adopt_lock_run_id(head: str) -> str:
    payload = adopt_lock_gh(
        "run",
        "list",
        "--workflow",
        ADOPT_LOCK_WORKFLOW,
        "--commit",
        head,
        "--status",
        "success",
        "--limit",
        "1",
        "--json",
        "databaseId",
    )
    try:
        runs = json.loads(payload or b"[]")
    except json.JSONDecodeError as error:
        raise AdoptPublicLockError(
            f"Could not read the {ADOPT_LOCK_WORKFLOW} run list."
        ) from error
    if not runs:
        raise AdoptPublicLockError(
            f"No successful {ADOPT_LOCK_WORKFLOW} run for commit {head}. "
            "Push the commit and wait for the workflow to finish."
        )
    return str(runs[0]["databaseId"])


def adopt_lock_download(run_id: str, directory: Path) -> Path:
    adopt_lock_gh(
        "run",
        "download",
        run_id,
        "--name",
        ADOPT_LOCK_ARTIFACT,
        "--dir",
        str(directory),
    )
    candidate = directory / "uv.lock"
    if not candidate.is_file():
        raise AdoptPublicLockError(
            f"Run {run_id} did not provide the {ADOPT_LOCK_ARTIFACT} artifact."
        )
    return candidate


def target_adopt_public_lock() -> None:
    print_step("Adopting the public uv.lock built for this commit")
    require_command("git")
    require_command("gh")
    lock_path = ROOT / "uv.lock"
    temporary_root = ROOT / "tmp"
    directory: Path | None = None
    try:
        if lock_path.is_symlink():
            raise AdoptPublicLockError("Cannot replace a symlinked uv.lock.")
        head = adopt_lock_snapshot()
        current = lock_path.read_bytes()
        run_id = adopt_lock_run_id(head)
        temporary_root.mkdir(exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="adopt-lock-", dir=temporary_root))
        candidate = adopt_lock_download(run_id, directory)
        validate_public_lock(ROOT / "pyproject.toml", candidate)
        recorded_lock_cutoff(candidate)
        if adopt_lock_snapshot() != head or lock_path.read_bytes() != current:
            raise AdoptPublicLockError(
                "The lock or a workspace manifest changed during the download."
            )
        candidate.chmod(stat.S_IMODE(lock_path.stat().st_mode))
        os.replace(candidate, lock_path)
    except (
        AdoptPublicLockError,
        LockCutoffError,
        OSError,
        PublicLockError,
        subprocess.TimeoutExpired,
        tomllib.TOMLDecodeError,
        UnicodeError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        print("uv.lock was left unchanged.", file=sys.stderr)
        raise SystemExit(1) from error
    finally:
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)
    summary = adopt_lock_git("diff", "--stat", "--", "uv.lock").decode().strip()
    print(summary or "uv.lock already matched the artifact.")
    print_success(f"Adopted uv.lock from run {run_id}. Review and commit it.")
