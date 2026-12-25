#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

# Keep sibling imports available when this script is loaded through importlib.
from aks_connection import (  # noqa: E402
    AKSConnectionError,
    Deadline,
    aks_connection,
)
from aks_connection import (  # noqa: E402
    run_command as run_aks_command,
)
from approved_index_config import (  # noqa: E402
    ApprovedIndexConfigError,
    config_sha256,
    select_approved_index_config,
    user_uv_config_path,
    validate_approved_index_config,
)
from public_lock import (  # noqa: E402
    PUBLIC_PYPI_INDEX,
    PublicLockError,
    validate_exported_requirements,
    validate_public_lock,
)
from public_pypi_policy import (  # noqa: E402
    DISALLOW_PUBLIC_PYPI_VARIABLE,
    PublicPypiPolicyError,
    public_pypi_disallowed,
)
from renovate_contract import (  # noqa: E402
    CHAOS_MESH_CHART_VERSION,
    target_check_renovate_config,
    target_check_version_pins,
)
from repo_health import load_kubernetes_schema_excluded_kinds  # noqa: E402
from review_repo import (  # noqa: E402
    REVIEW_CHECK_TIMEOUT_SECONDS,
    target_review_repo_fast,
    target_review_repo_full,
)
from task_runtime import (  # noqa: E402
    API_DIR,
    PUBLISHER_DIR,
    ROOT,
    SRC,
    child_env,
    command_output,
    docker_mount,
    print_step,
    print_success,
    require_command,
    require_unsandboxed_docker_socket,
    resolve_command,
    run,
)
from uv_lock_workflow import (  # noqa: E402
    LockCutoffError,
    recorded_lock_cutoff,
    target_adopt_public_lock,
    target_check_public_lock,
    target_check_uv_lock,
    target_check_uv_version,
    target_lock_cutoff,
)

ACTIONLINT_IMAGE = "rhysd/actionlint:1.7.12"
KUBECONFORM_IMAGE = "ghcr.io/yannh/kubeconform:v0.8.0"
HELM_VERSION = "v4.2.4"
K8S_VERSION = "1.36.0"
KUBECONFORM_SKIP_KINDS = load_kubernetes_schema_excluded_kinds(
    ROOT / ".github" / "repo-health.toml"
)
KUBECONFORM_SKIP = ",".join(KUBECONFORM_SKIP_KINDS)
CHAOS_MESH_CHART = "chaos-mesh"
CHAOS_MESH_REPOSITORY = "https://charts.chaos-mesh.org"
CHAOS_MESH_VALUES = Path("infra/helm/chaos-mesh-values.yaml")
# .github/renovate.json contains a customManagers regex entry that keeps this
# pin current; Renovate updates its own validator image through that entry.
RENOVATE_VALIDATOR_IMAGE = "renovate/renovate:45.45.2"
# build-bicep uses the Bicep CLI version pinned in ci.yml (Renovate keeps it
# current) instead of `az bicep build`, so a local build never reads the Azure
# CLI configuration directory, which also holds the token cache.
BICEP_CI_WORKFLOW = Path(".github/workflows/ci.yml")
BICEP_TOOL_DIRECTORY = Path(".tools") / "bicep"
BICEP_RELEASE_API_URL_TEMPLATE = (
    "https://api.github.com/repos/Azure/bicep/releases/tags/v{version}"
)
BICEP_NETWORK_TIMEOUT_SECONDS = 60
APPROVED_INDEX_CACHE_DIRECTORY = Path(".uv-state") / "cache"


def project_environment_path() -> Path:
    configured = os.environ.get("UV_PROJECT_ENVIRONMENT")
    if not configured:
        return ROOT / ".venv"
    path = Path(configured).expanduser()
    return path if path.is_absolute() else ROOT / path


def approved_index_cache_path() -> Path:
    return ROOT / APPROVED_INDEX_CACHE_DIRECTORY


def approved_index_credentials(config_path: Path) -> dict[str, str]:
    config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    index_name = config["index"][0]["name"]
    normalized_name = re.sub(r"[^A-Za-z0-9]", "_", index_name).upper()
    prefix = f"UV_INDEX_{normalized_name}"
    return {
        name: os.environ[name]
        for name in (f"{prefix}_USERNAME", f"{prefix}_PASSWORD")
        if name in os.environ
    }


def lock_sha256() -> str:
    digest = hashlib.sha256()
    with (ROOT / "uv.lock").open("rb") as lock_file:
        for chunk in iter(lambda: lock_file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_public_lock() -> None:
    try:
        validate_public_lock(ROOT / "pyproject.toml", ROOT / "uv.lock")
    except (OSError, PublicLockError, tomllib.TOMLDecodeError, UnicodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error


def selected_approved_index_config() -> Path | None:
    try:
        config_path = user_uv_config_path()
        return select_approved_index_config(
            config_path,
            explicit=bool(os.environ.get("UV_CONFIG_FILE")),
        )
    except ApprovedIndexConfigError as error:
        raise SystemExit(f"error: {error}") from error


def command_nul_output(
    args: Sequence[str],
    *,
    cwd: Path = ROOT,
    timeout: float | None = None,
) -> list[str]:
    completed = subprocess.run(
        resolve_command(args),
        cwd=cwd,
        check=False,
        capture_output=True,
        env=child_env(),
        timeout=timeout,
    )
    if completed.returncode != 0:
        if completed.stderr:
            print(os.fsdecode(completed.stderr), file=sys.stderr, end="")
        raise SystemExit(completed.returncode)

    fields = completed.stdout.split(b"\0")
    if fields and fields[-1] == b"":
        fields.pop()
    return [os.fsdecode(field) for field in fields]


def run_uv(args: Sequence[str], *, env: dict[str, str] | None = None) -> None:
    """Run a command in the workspace venv from the repository root."""
    project_env = {
        "UV_PROJECT_ENVIRONMENT": str(project_environment_path()),
        **(env or {}),
    }
    run(
        [
            "uv",
            "run",
            "--project",
            str(ROOT),
            "--no-sync",
            *args,
        ],
        cwd=ROOT,
        env=project_env,
    )


def run_uv_in(
    cwd: Path,
    args: Sequence[str],
    *,
    env: dict[str, str] | None = None,
) -> None:
    """Run a command in the workspace venv from a specific subdirectory.

    Used for pytest invocations that rely on the subpackage's pytest config and
    PYTHONPATH layout (e.g. `tests/` discovering `app/` via cwd-based imports).
    """
    project_env = {
        "UV_PROJECT_ENVIRONMENT": str(project_environment_path()),
        **(env or {}),
    }
    run(
        [
            "uv",
            "run",
            "--project",
            str(ROOT),
            "--no-sync",
            *args,
        ],
        cwd=cwd,
        env=project_env,
    )


def pythonpath_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(extra or {})
    existing = os.environ.get("PYTHONPATH")
    env["PYTHONPATH"] = f".{os.pathsep}{existing}" if existing else "."
    return env


def target_help() -> None:
    print('Usage: uv run --no-project "${PWD}/scripts/tasks.py" <target>')
    print()
    print("Targets:")
    for name in sorted({*TARGETS, "deploy-api-approved-index", "deploy-services"}):
        print(f"  {name}")


def run_private_index_sync(
    args: Sequence[str],
    *,
    config_path: Path,
) -> None:
    """Run private-index installation without exposing credential-bearing output."""
    environment = child_env(
        {
            "UV_CACHE_DIR": str(approved_index_cache_path()),
            "UV_CONFIG_FILE": str(config_path),
            **approved_index_credentials(config_path),
        }
    )
    try:
        completed = subprocess.run(
            resolve_command(args),
            cwd=ROOT,
            env=environment,
            capture_output=True,
            check=False,
        )
    except OSError:
        print(
            "error: Approved-index synchronization could not start. "
            "Check the configured index and credentials.",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
    if completed.returncode:
        print(
            "error: Approved-index synchronization failed. "
            "Check the configured index, package availability, and credentials.",
            file=sys.stderr,
        )
        raise SystemExit(completed.returncode)


def sync_private_index(
    config_path: Path,
    *,
    include_dev: bool,
) -> None:
    ensure_public_lock()
    lock_digest = lock_sha256()
    environment = project_environment_path()
    with tempfile.TemporaryDirectory(prefix="aks-chaos-lab-uv-") as temporary_dir:
        requirements = Path(temporary_dir) / "requirements.txt"
        run(
            [
                "uv",
                "venv",
                "--clear",
                "--no-config",
                "--python",
                "3.14",
                str(environment),
            ]
        )
        export_args = [
            "uv",
            "export",
            "--project",
            str(ROOT),
            "--quiet",
            "--frozen",
            "--no-config",
            "--all-packages",
            *(["--all-groups"] if include_dev else ["--no-dev"]),
            "--no-emit-workspace",
            "--no-emit-index-url",
            "--output-file",
            str(requirements),
        ]
        run(export_args)
        try:
            validate_exported_requirements(requirements)
        except (OSError, PublicLockError) as error:
            print(f"error: {error}", file=sys.stderr)
            raise SystemExit(1) from error
        run_private_index_sync(
            [
                "uv",
                "pip",
                "sync",
                "--require-hashes",
                str(requirements),
                "--python",
                str(
                    environment
                    / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
                ),
            ],
            config_path=config_path,
        )
        site_packages = (
            environment / "Lib/site-packages"
            if os.name == "nt"
            else environment / "lib" / "python3.14" / "site-packages"
        )
        site_packages.mkdir(parents=True, exist_ok=True)
        (site_packages / "aks-chaos-lab-workspace.pth").write_text(
            f"{API_DIR.resolve()}\n{PUBLISHER_DIR.resolve()}\n",
            encoding="utf-8",
        )
    if lock_sha256() != lock_digest:
        print(
            "error: uv.lock changed while the approved-index environment was syncing. "
            "Run the sync target again.",
            file=sys.stderr,
        )
        raise SystemExit(1)


def sync_dependencies(*, include_dev: bool) -> None:
    config_path = selected_approved_index_config()
    scope = "development" if include_dev else "runtime"
    if config_path is not None:
        print_step(f"Syncing {scope} dependencies from the approved package index")
        sync_private_index(config_path, include_dev=include_dev)
        print_success(f"Approved-index {scope} dependencies synced")
        return

    print_step(f"Syncing workspace {scope} dependencies from public PyPI")
    ensure_public_lock()
    try:
        cutoff = recorded_lock_cutoff(ROOT / "uv.lock")
    except (LockCutoffError, OSError, tomllib.TOMLDecodeError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    args = [
        "uv",
        "sync",
        "--project",
        str(ROOT),
        "--all-packages",
        "--locked",
        "--no-config",
        "--exclude-newer",
        cutoff,
    ]
    args.extend(["--all-groups"] if include_dev else ["--no-dev"])
    try:
        run(args)
    except SystemExit as error:
        print(
            "error: Public PyPI synchronization failed; public PyPI was selected. "
            "No automatic switch to a private index was attempted. To use an "
            "organization-approved index, configure one user-level [[index]] "
            "with default = true as described in docs/deployment.md under "
            '"組織承認済み package index を使う環境", then rerun sync or sync-dev.',
            file=sys.stderr,
        )
        raise SystemExit(error.code) from None
    print_success(f"Public PyPI {scope} dependencies synced")


def target_sync() -> None:
    sync_dependencies(include_dev=False)


def target_sync_dev() -> None:
    sync_dependencies(include_dev=True)


# ---------------------------------------------------------------------------
# Lint / format / typecheck — unified workspace invocations
# ---------------------------------------------------------------------------

LINT_PATHS = ["src", "scripts", ".github/skills"]
TYPECHECK_PLATFORMS = ("linux", "win32")


def target_format() -> None:
    print_step("Formatting workspace Python code")
    run_uv(["ruff", "format", *LINT_PATHS])
    print_success("Code formatted")


def target_format_check() -> None:
    print_step("Checking workspace Python format")
    run_uv(["ruff", "format", "--check", *LINT_PATHS])
    print_success("Format check passed")


def target_lint() -> None:
    print_step("Linting workspace Python code")
    run_uv(["ruff", "check", "--fix", *LINT_PATHS])
    print_success("Lint passed")


def target_lint_check() -> None:
    print_step("Checking workspace Python lint")
    run_uv(["ruff", "check", *LINT_PATHS])
    print_success("Lint check passed")


def target_typecheck() -> None:
    print_step("Type checking workspace Python code")
    for target_platform in TYPECHECK_PLATFORMS:
        run_uv(["ty", "check", "--python-platform", target_platform, *LINT_PATHS])
    print_success("Type check passed")


# ---------------------------------------------------------------------------
# Tests — kept per subpackage because their pytest config and import roots differ
# ---------------------------------------------------------------------------


def target_test_api() -> None:
    print_step("Running API unit tests")
    run_uv_in(API_DIR, ["pytest", "tests/unit/", "-q"], env=pythonpath_env())
    print_success("API unit tests passed")


def target_test_publisher() -> None:
    print_step("Running external SLI publisher unit tests")
    run_uv_in(PUBLISHER_DIR, ["pytest", "tests/unit/", "-q"], env=pythonpath_env())
    print_success("External SLI publisher unit tests passed")


def skill_test_paths() -> list[str]:
    skills_dir = ROOT / ".github" / "skills"
    if not skills_dir.is_dir():
        return []
    return sorted(
        str(path.relative_to(ROOT).as_posix())
        for path in skills_dir.glob("*/scripts/tests")
        if path.is_dir()
    )


def target_test_hooks() -> None:
    print_step("Testing repository hooks and skill scripts")
    target_check_lefthook()
    run_uv(
        ["pytest", "scripts/tests/", *skill_test_paths(), "-q"],
        env=pythonpath_env(),
    )
    print_success("Repository hook and skill script tests passed")


def target_test() -> None:
    target_test_api()
    target_test_publisher()
    print_success("Unit tests passed")


def target_test_cov() -> None:
    print_step("Running API unit tests with coverage")
    run_uv_in(
        API_DIR,
        [
            "pytest",
            "tests/unit/",
            "--cov=app",
            "--cov-report=term-missing",
            "--cov-report=html",
        ],
        env=pythonpath_env(),
    )
    print_success("Coverage report generated")


def target_test_integration() -> None:
    print_step("Running API integration tests")
    run_uv_in(API_DIR, ["pytest", "tests/integration/", "-q"], env=pythonpath_env())
    print_success("Integration tests passed")


def target_test_all() -> None:
    target_test()
    target_test_integration()


# ---------------------------------------------------------------------------
# QA aggregates
# ---------------------------------------------------------------------------


def target_qa_app(*, check_publisher_requirements: bool = True) -> None:
    target_format_check()
    target_lint_check()
    target_typecheck()
    target_test()
    if check_publisher_requirements:
        target_check_publisher_requirements()
    print_success("Application QA passed")


def target_qa_scripts() -> None:
    """Backward-compatible alias.

    Workspace ruff/ty already cover scripts/ via target_qa_app, but qa-scripts
    remains exposed for CI ergonomics and documentation continuity.
    """
    print_step("Running scripts QA (workspace lint + format + typecheck)")
    target_lint_check()
    target_format_check()
    target_typecheck()
    print_success("Scripts QA passed")


def generate_repo_health_check_json(destination: Path) -> int:
    completed = subprocess.run(
        resolve_command(
            [
                sys.executable,
                str(ROOT / "scripts" / "repo_health.py"),
                "check",
                "--format",
                "json",
            ]
        ),
        cwd=ROOT,
        env=child_env(),
        check=False,
        capture_output=True,
        timeout=REVIEW_CHECK_TIMEOUT_SECONDS,
    )
    if completed.stderr:
        sys.stderr.buffer.write(completed.stderr)
        sys.stderr.flush()
    if not completed.stdout:
        print("error: repository health check produced no JSON", file=sys.stderr)
        raise SystemExit(completed.returncode or 1)
    try:
        json.loads(completed.stdout)
    except json.JSONDecodeError as error:
        print(
            f"error: repository health check produced invalid JSON: {error}",
            file=sys.stderr,
        )
        raise SystemExit(completed.returncode or 1) from error
    destination.write_bytes(completed.stdout)
    return completed.returncode


def render_repo_health_check(report_path: Path) -> None:
    run(
        [
            sys.executable,
            str(ROOT / "scripts" / "repo_health.py"),
            "report",
            str(report_path),
        ],
        timeout=REVIEW_CHECK_TIMEOUT_SECONDS,
    )


def target_check_repo_health() -> None:
    print_step("Checking repository health consistency")
    with tempfile.TemporaryDirectory(
        prefix="aks-chaos-lab-repo-health-"
    ) as temporary_directory:
        report_path = Path(temporary_directory) / "checks.json"
        return_code = generate_repo_health_check_json(report_path)
        render_repo_health_check(report_path)
    if return_code != 0:
        raise SystemExit(return_code)
    print_success("Repository health checks passed")


_BICEP_VERSION_PATTERN = re.compile(
    r"^[ \t]*BICEP_VERSION=v(?P<value>[0-9]+\.[0-9]+\.[0-9]+)[ \t]*\r?$",
    re.MULTILINE,
)


class BicepCliUnavailableError(RuntimeError):
    pass


def bicep_cli_version() -> str:
    text = (ROOT / BICEP_CI_WORKFLOW).read_text(encoding="utf-8")
    matches = list(_BICEP_VERSION_PATTERN.finditer(text))
    if len(matches) != 1:
        raise BicepCliUnavailableError(
            f"expected exactly one BICEP_VERSION= in {BICEP_CI_WORKFLOW}, "
            f"found {len(matches)}"
        )
    return matches[0].group("value")


def bicep_asset_name() -> str:
    system = platform.system()
    machine = platform.machine().lower()
    architecture = {
        "x86_64": "x64",
        "amd64": "x64",
        "arm64": "arm64",
        "aarch64": "arm64",
    }.get(machine)
    operating_system = {"Darwin": "osx", "Linux": "linux", "Windows": "win"}.get(system)
    if architecture is None or operating_system is None:
        raise BicepCliUnavailableError(
            f"no Bicep CLI release asset for {system} {machine}"
        )
    suffix = ".exe" if operating_system == "win" else ""
    return f"bicep-{operating_system}-{architecture}{suffix}"


def bicep_release_asset(version: str, asset_name: str) -> tuple[str, str]:
    """Return the download URL and published SHA-256 of a Bicep CLI asset."""
    url = BICEP_RELEASE_API_URL_TEMPLATE.format(version=version)
    try:
        with open_github_url(url, BICEP_NETWORK_TIMEOUT_SECONDS) as response:
            release = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as error:
        raise BicepCliUnavailableError(
            f"could not read the Bicep v{version} release from {url}: {error}"
        ) from error
    for asset in release.get("assets", []):
        if asset.get("name") != asset_name:
            continue
        digest = asset.get("digest") or ""
        download_url = asset.get("browser_download_url")
        if not digest.startswith("sha256:") or not download_url:
            break
        return download_url, digest.removeprefix("sha256:")
    raise BicepCliUnavailableError(
        f"the Bicep v{version} release has no {asset_name} asset with a sha256 digest"
    )


def install_bicep_cli(version: str) -> Path:
    """Download the pinned Bicep CLI into the worktree once and reuse it."""
    asset_name = bicep_asset_name()
    directory = ROOT / BICEP_TOOL_DIRECTORY / version
    executable = directory / ("bicep.exe" if asset_name.endswith(".exe") else "bicep")
    if executable.is_file():
        return executable
    print_step(f"Downloading Bicep CLI v{version} ({asset_name})")
    download_url, expected_sha256 = bicep_release_asset(version, asset_name)
    directory.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=directory, prefix=".bicep.", suffix=".tmp", delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            # The release asset redirects to a CDN; do not forward a GitHub token.
            request = urllib.request.Request(
                download_url, headers={"User-Agent": "aks-chaos-lab-maintenance"}
            )
            with urllib.request.urlopen(
                request, timeout=BICEP_NETWORK_TIMEOUT_SECONDS
            ) as response:
                for chunk in iter(lambda: response.read(1024 * 1024), b""):
                    digest.update(chunk)
                    temporary.write(chunk)
        if digest.hexdigest() != expected_sha256:
            raise BicepCliUnavailableError(
                f"{asset_name} sha256 {digest.hexdigest()} does not match the "
                f"published digest {expected_sha256}"
            )
        os.chmod(temporary_path, stat.S_IRWXU)
        os.replace(temporary_path, executable)
        temporary_path = None
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise BicepCliUnavailableError(
            f"could not download {download_url}: {error}"
        ) from error
    finally:
        if temporary_path is not None:
            with suppress(FileNotFoundError):
                temporary_path.unlink()
    return executable


def target_build_bicep() -> None:
    try:
        bicep = install_bicep_cli(bicep_cli_version())
    except BicepCliUnavailableError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    # The single-file Bicep CLI extracts its runtime under HOME by default,
    # which a sandboxed agent shell cannot write.
    env = {"DOTNET_BUNDLE_EXTRACT_BASE_DIR": str(bicep.parent / "extract")}
    for template in ("infra/main.bicep", "infra/sli/main.bicep"):
        print_step(f"Building Bicep template {template}")
        command_output([str(bicep), "build", template, "--stdout"], env=env)
    print_success("Bicep build passed")


def target_validate_bicep_parameters() -> None:
    print_step("Validating Bicep parameter files")
    run(
        [
            sys.executable,
            str(ROOT / "scripts" / "repo_health.py"),
            "validate-bicep-parameters",
        ],
        timeout=REVIEW_CHECK_TIMEOUT_SECONDS,
    )
    print_success("Bicep parameter files passed")


def target_lint_k8s() -> None:
    target_check_docker()
    require_unsandboxed_docker_socket()
    manifest_paths = sorted(
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "k8s").rglob("*")
        if path.is_file() and path.suffix in {".yaml", ".yml"}
    )
    print_step("Validating Kubernetes manifests")
    run(
        [
            "docker",
            "run",
            "--rm",
            "--mount",
            docker_mount(ROOT, "/repo"),
            "-w",
            "/repo",
            "--entrypoint",
            "/kubeconform",
            KUBECONFORM_IMAGE,
            "-strict",
            "-summary",
            "-kubernetes-version",
            K8S_VERSION,
            "-skip",
            KUBECONFORM_SKIP,
            *manifest_paths,
        ]
    )
    print_success("Kubernetes manifest validation passed")


def target_validate_helm_values() -> None:
    require_command("helm")
    values_path = ROOT / CHAOS_MESH_VALUES
    if not values_path.is_file():
        print(
            f"error: Helm values file not found: {CHAOS_MESH_VALUES}", file=sys.stderr
        )
        raise SystemExit(1)
    print_step("Rendering the pinned Chaos Mesh Helm chart with repository values")
    with tempfile.TemporaryDirectory(
        prefix="aks-chaos-lab-chaos-mesh-"
    ) as temporary_directory:
        helm_root = Path(temporary_directory)
        helm_environment = {
            "HELM_CONFIG_HOME": str(helm_root / "config"),
            "HELM_CACHE_HOME": str(helm_root / "cache"),
            "HELM_DATA_HOME": str(helm_root / "data"),
        }
        run(
            ["helm", "repo", "add", CHAOS_MESH_CHART, CHAOS_MESH_REPOSITORY],
            env=helm_environment,
            timeout=60,
        )
        run(
            [
                "helm",
                "template",
                CHAOS_MESH_CHART,
                f"{CHAOS_MESH_CHART}/{CHAOS_MESH_CHART}",
                "--version",
                CHAOS_MESH_CHART_VERSION,
                "--namespace",
                "chaos-testing",
                "--values",
                str(values_path),
                "--output-dir",
                str(helm_root / "rendered"),
            ],
            env=helm_environment,
            timeout=180,
        )
    print_success("Chaos Mesh Helm values rendered successfully")


def target_qa_platform() -> None:
    target_validate_bicep_parameters()
    target_build_bicep()
    target_lint_k8s()
    target_validate_helm_values()
    print_success("Platform QA passed")


def target_lint_workflows() -> None:
    target_check_docker()
    require_unsandboxed_docker_socket()
    print_step("Linting GitHub Actions workflows")
    run(
        [
            "docker",
            "run",
            "--rm",
            "--mount",
            docker_mount(ROOT, "/repo"),
            "-w",
            "/repo",
            ACTIONLINT_IMAGE,
            "-color",
        ]
    )
    print_success("Workflow lint passed")


def target_qa_workflows() -> None:
    target_lint_workflows()
    print_success("Workflow QA passed")


def target_qa() -> None:
    target_qa_workflows()
    target_qa_platform()
    target_qa_app()
    print_success("All QA passed")


# ---------------------------------------------------------------------------
# External tool checks
# ---------------------------------------------------------------------------


def target_check_docker() -> None:
    require_command("docker")


def target_check_az() -> None:
    require_command("az")


def target_check_lefthook() -> None:
    require_command("lefthook")
    run(["lefthook", "validate"])


def target_install_tools() -> None:
    target_check_docker()
    target_check_az()
    target_check_lefthook()
    print_success("All required external tools are available")


def github_api_request_headers() -> dict[str, str]:
    """Build GitHub request headers for an explicit maintenance command."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "aks-chaos-lab-maintenance",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def open_github_url(url: str, timeout: int) -> Any:
    request = urllib.request.Request(url, headers=github_api_request_headers())
    return urllib.request.urlopen(request, timeout=timeout)


def normalized_dependency(value: str) -> str:
    return value.strip().lower()


def target_check_publisher_requirements() -> None:
    print_step("Checking external SLI publisher requirements")
    pyproject = tomllib.loads((PUBLISHER_DIR / "pyproject.toml").read_text("utf-8"))
    pyproject_deps = {
        normalized_dependency(dep) for dep in pyproject["project"]["dependencies"]
    }
    requirements = {
        normalized_dependency(line)
        for line in (PUBLISHER_DIR / "requirements.txt").read_text("utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    if pyproject_deps != requirements:
        only_pyproject = sorted(pyproject_deps - requirements)
        only_requirements = sorted(requirements - pyproject_deps)
        print(
            "error: Publisher pyproject.toml and requirements.txt differ",
            file=sys.stderr,
        )
        if only_pyproject:
            print(f"  only in pyproject.toml: {only_pyproject}", file=sys.stderr)
        if only_requirements:
            print(f"  only in requirements.txt: {only_requirements}", file=sys.stderr)
        raise SystemExit(1)
    print_success("External SLI publisher requirements match")


def target_clean() -> None:
    print_step("Cleaning Python caches")
    for base in (ROOT, SRC, API_DIR, PUBLISHER_DIR):
        for path in base.rglob("__pycache__"):
            shutil.rmtree(path, ignore_errors=True)
        for path in base.rglob("*.pyc"):
            path.unlink(missing_ok=True)
    for path in (
        ROOT / ".ruff_cache",
        ROOT / ".pytest_cache",
        SRC / ".pytest_cache",
        SRC / ".ruff_cache",
        API_DIR / ".pytest_cache",
        API_DIR / ".ruff_cache",
        API_DIR / "htmlcov",
        PUBLISHER_DIR / ".pytest_cache",
        PUBLISHER_DIR / ".ruff_cache",
    ):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    (API_DIR / ".coverage").unlink(missing_ok=True)
    (PUBLISHER_DIR / ".coverage").unlink(missing_ok=True)
    print_success("Caches cleaned")


def target_build() -> None:
    print_step("Building local Docker image (workspace context)")
    run(
        [
            "docker",
            "build",
            "-f",
            "src/api/Dockerfile",
            "-t",
            "aks-chaos-lab:local",
            ".",
        ],
        cwd=ROOT,
    )
    print_success("Docker image built")


def target_package_api_approved_index() -> None:
    from api_artifact import ApiArtifactError, build_api_image

    print_step("Building the API image with the approved package index")
    try:
        config_path = user_uv_config_path()
        validate_approved_index_config(config_path)
    except ApprovedIndexConfigError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error

    ensure_public_lock()
    try:
        image = build_api_image(ROOT, config_path, config_sha256(config_path))
    except ApiArtifactError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    print_success("API image built; pass this reference to deploy --image:")
    print(image)


def configured_public_pypi_disallowance() -> bool:
    try:
        return public_pypi_disallowed(os.environ)
    except PublicPypiPolicyError as error:
        raise SystemExit(f"error: {error}") from error


def target_prepare_publisher_dependencies() -> None:
    disallowed = configured_public_pypi_disallowance()
    config_path = selected_approved_index_config()
    if config_path is None and disallowed:
        raise SystemExit(
            f"error: Public PyPI is disallowed by {DISALLOW_PUBLIC_PYPI_VARIABLE}=true; "
            "configure an approved index."
        )
    ensure_public_lock()
    digest = lock_sha256()
    with tempfile.TemporaryDirectory(prefix="sli-package-") as temporary:
        directory = Path(temporary)
        requirements = directory / "requirements.txt"
        run(
            [
                "uv",
                "export",
                "--quiet",
                "--project",
                str(ROOT),
                "--package",
                "external-sli-publisher",
                "--frozen",
                "--no-config",
                "--no-dev",
                "--no-emit-workspace",
                "--no-emit-index-url",
                "--output-file",
                str(requirements),
            ]
        )
        try:
            validate_exported_requirements(requirements)
        except (OSError, PublicLockError) as error:
            raise SystemExit(f"error: {error}") from error
        staging = directory / ".python_packages"
        dependencies = staging / "lib/site-packages"
        install = [
            "uv",
            "pip",
            "install",
            "--require-hashes",
            "--only-binary",
            ":all:",
            "--python-version",
            "3.14",
            "--python-platform",
            "x86_64-manylinux_2_28",
            "--target",
            str(dependencies),
            "-r",
            str(requirements),
        ]
        if config_path is not None:
            run_private_index_sync(install, config_path=config_path)
        else:
            run([*install, "--no-config", "--default-index", PUBLIC_PYPI_INDEX])
        if lock_sha256() != digest:
            raise SystemExit("error: uv.lock changed while packaging the publisher.")
        destination = PUBLISHER_DIR / ".python_packages"
        if destination.is_symlink():
            raise SystemExit(
                "error: Publisher dependency directory must not be a symlink."
            )
        if destination.exists():
            shutil.rmtree(destination)
        shutil.copytree(staging, destination)
    print_success("Publisher Linux x64 dependencies prepared for azd packaging.")


def target_deploy_services(*, image: str | None = None) -> None:
    disallowed = configured_public_pypi_disallowance()
    environment = deployment_environment_name(Deadline(30))
    config_path = selected_approved_index_config()
    if config_path is not None and not image:
        raise SystemExit(
            "error: An approved index requires --image from package-api-approved-index."
        )
    if config_path is None and disallowed:
        raise SystemExit(
            f"error: Public PyPI is disallowed by {DISALLOW_PUBLIC_PYPI_VARIABLE}=true; "
            "configure an approved index for the API build and publisher dependencies."
        )
    if image:
        from api_artifact import ApiArtifactError, inspect_local_image

        try:
            inspect_local_image(image)
        except ApiArtifactError as error:
            raise SystemExit(f"error: {error}") from error
    run(["azd", "deploy", "api-instrumentation", "-e", environment])
    target_deploy_node_provisioning()
    if image:
        target_deploy_api_approved_index(image)
    else:
        run(["azd", "deploy", "api", "-e", environment])
    for service in ("observability", "chaos-mesh"):
        run(["azd", "deploy", service, "-e", environment])
    run(["azd", "deploy", "external-sli-publisher", "-e", environment])


def deployment_environment_name(deadline: Deadline) -> str:
    name = os.environ.get("AZURE_ENV_NAME", "").strip()
    if not name:
        print(
            "error: run this task through azd exec -e <environment>.", file=sys.stderr
        )
        raise SystemExit(1)
    actual = run_aks_command(
        ["azd", "env", "get-value", "AZURE_ENV_NAME", "-e", name],
        deadline=deadline,
        env=os.environ,
        operation="resolve azd environment",
    )
    if actual != name:
        print(
            "error: azd environment does not match the task environment.",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return name


def node_provisioning_enabled() -> bool:
    value = os.environ.get("AZURE_AKS_ENABLE_NODE_AUTO_PROVISIONING")
    if value is None or value.lower() == "true":
        return True
    if value.lower() == "false":
        return False
    print(
        "error: AZURE_AKS_ENABLE_NODE_AUTO_PROVISIONING must be true or false.",
        file=sys.stderr,
    )
    raise SystemExit(1)


def target_deploy_api_approved_index(image: str) -> None:
    from api_artifact import (
        ApiArtifactError,
        inspect_local_image,
        inspect_published_image,
        verify_running_api,
    )

    try:
        local_id = inspect_local_image(image)
        environment = deployment_environment_name(Deadline(30))
    except (ApiArtifactError, AKSConnectionError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    print_step("Deploying the prebuilt API image through azd")
    run(
        [
            "azd",
            "deploy",
            "api",
            "-e",
            environment,
            "--from-package",
            image,
            "--no-prompt",
        ],
    )
    try:
        deadline = Deadline(600)
        remote_ref = run_aks_command(
            ["azd", "env", "get-value", "SERVICE_API_IMAGE_NAME", "-e", environment],
            deadline=deadline,
            env=os.environ,
            operation="read published API image",
        )
        published = inspect_published_image(local_id, remote_ref, deadline=deadline)
        with aks_connection(deadline=deadline) as connection:
            connection.rollout("chaos-app", "chaos-lab", 600)
            deployment = connection.json_resource(
                ["get", "deployment", "chaos-app", "-n", "chaos-lab"]
            )
            replicasets = connection.json_resource(
                ["get", "replicasets", "-n", "chaos-lab", "-l", "app=chaos-app"]
            )
            pods = connection.json_resource(
                ["get", "pods", "-n", "chaos-lab", "-l", "app=chaos-app"]
            )
            verify_running_api(published, deployment, pods, replicasets)
            deadline.remaining()
    except (ApiArtifactError, AKSConnectionError) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    print_success(f"API is running the supplied image: {remote_ref}")


def target_deploy_node_provisioning() -> None:
    try:
        deadline = Deadline(600)
        environment = deployment_environment_name(deadline)
        if not node_provisioning_enabled():
            print_step("Skipping node-provisioning: NAP is disabled")
            return
        with aks_connection(deadline=deadline) as connection:
            for crd in (
                "nodepools.karpenter.sh",
                "aksnodeclasses.karpenter.azure.com",
            ):
                for condition in ("create", "condition=Established"):
                    connection.kubectl(
                        [
                            "wait",
                            f"--for={condition}",
                            f"crd/{crd}",
                            f"--timeout={deadline.remaining():.3f}s",
                        ]
                    )
        run(["azd", "deploy", "node-provisioning", "-e", environment, "--no-prompt"])
    except AKSConnectionError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    print_success("Node provisioning declarations deployed")


def target_run() -> None:
    print_step("Starting app on http://localhost:8000")
    run_uv_in(
        API_DIR,
        [
            "uvicorn",
            "app.main:app",
            "--reload",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
        ],
        env=pythonpath_env(),
    )


def get_azd_env_value(name: str) -> str:
    if shutil.which("azd") is None:
        return ""
    return command_output(
        ["azd", "env", "get-value", name],
        allow_failure=True,
        quiet_stderr=True,
    )


def resolve_base_url() -> str:
    base_url = os.environ.get("BASE_URL", "")
    if base_url:
        return base_url.rstrip("/")

    ingress_fqdn = os.environ.get("AZURE_INGRESS_FQDN") or get_azd_env_value(
        "AZURE_INGRESS_FQDN"
    )
    if ingress_fqdn:
        ingress_host = ingress_fqdn.split("://", 1)[-1].split("/", 1)[0]
        base_url = f"http://{ingress_host}"
        print(f"BASE_URL auto-set from AZURE_INGRESS_FQDN: {base_url}", file=sys.stderr)
        return base_url

    gateway_name = os.environ.get("GATEWAY_NAME", "chaos-app")
    gateway_namespace = os.environ.get("GATEWAY_NS", "chaos-lab")
    gateway_service = f"{gateway_name}-approuting-istio"

    print(
        "BASE_URL not set, attempting to auto-detect from Gateway...", file=sys.stderr
    )
    print(
        f"  Gateway: {gateway_name} in namespace {gateway_namespace}", file=sys.stderr
    )
    require_command("kubectl")

    gateway_ip = command_output(
        [
            "kubectl",
            "get",
            "svc",
            "-n",
            gateway_namespace,
            gateway_service,
            "-o",
            "jsonpath={.status.loadBalancer.ingress[0].ip}",
        ],
        allow_failure=True,
        quiet_stderr=True,
    )
    if not gateway_ip:
        print(
            f"error: Could not get LoadBalancer IP from Gateway Service '{gateway_service}' "
            f"in namespace '{gateway_namespace}'.",
            file=sys.stderr,
        )
        print(
            "Set BASE_URL manually or check the Gateway configuration.", file=sys.stderr
        )
        raise SystemExit(1)

    base_url = f"http://{gateway_ip}"
    print(f"Auto-detected BASE_URL: {base_url}", file=sys.stderr)
    return base_url


def run_load_profile(profile: str) -> None:
    defaults = {
        "smoke": ("5", "2", "30"),
        "baseline": ("50", "5", "120"),
        "stress": ("200", "20", "300"),
        "spike": ("300", "100", "120"),
    }
    if profile not in defaults:
        print(f"error: Unknown load profile: {profile}", file=sys.stderr)
        raise SystemExit(1)

    default_users, default_spawn_rate, default_duration = defaults[profile]
    users = os.environ.get("USERS", default_users)
    spawn_rate = os.environ.get("SPAWN_RATE", default_spawn_rate)
    duration = os.environ.get("DURATION", default_duration)
    base_url = resolve_base_url()

    env = pythonpath_env({"TEST_BASE_PATH": base_url})
    print(
        f"[load] profile={profile} users={users} spawn_rate={spawn_rate}/s "
        f"duration={duration}s host={base_url}",
        file=sys.stderr,
    )
    run_uv_in(
        API_DIR,
        [
            "locust",
            "-f",
            "tests/load/locustfile.py",
            "--headless",
            "-u",
            users,
            "-r",
            spawn_rate,
            "--run-time",
            duration,
            "--host",
            base_url,
        ],
        env=env,
    )


def target_load_smoke() -> None:
    run_load_profile("smoke")


def target_load_baseline() -> None:
    run_load_profile("baseline")


def target_load_stress() -> None:
    run_load_profile("stress")


def target_load_spike() -> None:
    run_load_profile("spike")


TARGETS: dict[str, Callable[[], None]] = {
    "adopt-public-lock": target_adopt_public_lock,
    "build": target_build,
    "build-bicep": target_build_bicep,
    "check-az": target_check_az,
    "check-docker": target_check_docker,
    "check-lefthook": target_check_lefthook,
    "check-publisher-requirements": target_check_publisher_requirements,
    "check-public-lock": target_check_public_lock,
    "check-renovate-config": target_check_renovate_config,
    "check-repo-health": target_check_repo_health,
    "check-uv-lock": target_check_uv_lock,
    "check-uv-version": target_check_uv_version,
    "check-version-pins": target_check_version_pins,
    "clean": target_clean,
    "deploy-node-provisioning": target_deploy_node_provisioning,
    "format": target_format,
    "format-check": target_format_check,
    "help": target_help,
    "install-tools": target_install_tools,
    "lint": target_lint,
    "lint-check": target_lint_check,
    "lint-k8s": target_lint_k8s,
    "lint-workflows": target_lint_workflows,
    "lock-cutoff": target_lock_cutoff,
    "load-baseline": target_load_baseline,
    "load-smoke": target_load_smoke,
    "load-spike": target_load_spike,
    "load-stress": target_load_stress,
    "package-api-approved-index": target_package_api_approved_index,
    "prepare-publisher-dependencies": target_prepare_publisher_dependencies,
    "qa": target_qa,
    "qa-app": target_qa_app,
    "qa-platform": target_qa_platform,
    "qa-scripts": target_qa_scripts,
    "qa-workflows": target_qa_workflows,
    "review-repo-fast": target_review_repo_fast,
    "review-repo-full": target_review_repo_full,
    "run": target_run,
    "sync": target_sync,
    "sync-dev": target_sync_dev,
    "test": target_test,
    "test-all": target_test_all,
    "test-api": target_test_api,
    "test-cov": target_test_cov,
    "test-integration": target_test_integration,
    "test-hooks": target_test_hooks,
    "test-publisher": target_test_publisher,
    "typecheck": target_typecheck,
    "validate-bicep-parameters": target_validate_bicep_parameters,
    "validate-helm-values": target_validate_helm_values,
}


def _main(argv: Sequence[str]) -> int:
    if len(argv) == 0:
        target_help()
        return 0

    target = argv[0]
    if target == "deploy-services":
        parser = argparse.ArgumentParser(prog=f"tasks.py {target}")
        parser.add_argument("--image")
        args = parser.parse_args(argv[1:])
        target_deploy_services(image=args.image)
        return 0
    if target == "package-api-approved-index":
        parser = argparse.ArgumentParser(prog=f"tasks.py {target}")
        parser.parse_args(argv[1:])
        target_package_api_approved_index()
        return 0
    if target == "deploy-api-approved-index":
        parser = argparse.ArgumentParser(prog=f"tasks.py {target}")
        parser.add_argument("--image", required=True)
        args = parser.parse_args(argv[1:])
        target_deploy_api_approved_index(args.image)
        return 0
    if target == "load" and len(argv) > 1:
        run_load_profile(argv[1])
        return 0
    if target == "check-repo-health":
        parser = argparse.ArgumentParser(prog="tasks.py check-repo-health")
        parser.parse_args(argv[1:])
        target_check_repo_health()
        return 0
    if target in {"review-repo-fast", "review-repo-full"}:
        parser = argparse.ArgumentParser(prog=f"tasks.py {target}")
        parser.add_argument("--results-json", type=Path)
        args = parser.parse_args(argv[1:])
        review_target = (
            target_review_repo_fast
            if target == "review-repo-fast"
            else target_review_repo_full
        )
        review_target(args.results_json)
        return 0
    if target == "qa-app":
        parser = argparse.ArgumentParser(prog="tasks.py qa-app")
        parser.add_argument(
            "--skip-publisher-requirements",
            action="store_true",
            help="skip the publisher dependency check when an enclosing task ran it",
        )
        args = parser.parse_args(argv[1:])
        target_qa_app(check_publisher_requirements=not args.skip_publisher_requirements)
        return 0
    handler = TARGETS.get(target)
    if handler is None:
        print(f"error: Unknown target: {target}", file=sys.stderr)
        print(
            "Run 'uv run --no-project \"${PWD}/scripts/tasks.py\" help' "
            "for available targets.",
            file=sys.stderr,
        )
        return 1

    handler()
    return 0


def main(argv: Sequence[str]) -> int:
    return _main(argv)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
