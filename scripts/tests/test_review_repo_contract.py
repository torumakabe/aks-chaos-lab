from __future__ import annotations

import errno
import importlib.util
import json
import subprocess
import sys
import tomllib
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = REPO_ROOT / "scripts"


def load_tasks() -> ModuleType:
    sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(
        "review_repository_tasks", SCRIPTS_DIR / "tasks.py"
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("Unable to load scripts/tasks.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tasks = load_tasks()
import renovate_contract  # noqa: E402
import review_repo  # noqa: E402
import task_runtime  # noqa: E402

real_probe_review_tool = review_repo.probe_review_tool
real_require_unsandboxed_docker_socket = task_runtime.require_unsandboxed_docker_socket


@pytest.fixture(autouse=True)
def assume_review_tools_pass_preflight(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(review_repo, "probe_review_tool", lambda _tool: None)
    monkeypatch.setattr(review_repo, "require_unsandboxed_docker_socket", lambda: None)
    monkeypatch.setattr(tasks, "require_unsandboxed_docker_socket", lambda: None)
    monkeypatch.setattr(
        tasks, "user_uv_config_path", lambda: tmp_path / "missing-uv.toml"
    )
    for name in task_runtime.UNSAFE_UV_ENVIRONMENT_VARIABLES:
        monkeypatch.delenv(name, raising=False)


FAST_CHECK_NAMES = tuple(check.name for check in review_repo.FAST_REVIEW_CHECKS)
FAST_TARGET_CALLS = tuple(check.target_name for check in review_repo.FAST_REVIEW_CHECKS)


def review_command_stub(
    calls: list[str],
    handler: Callable[
        [list[str] | tuple[str, ...], str],
        subprocess.CompletedProcess[bytes] | None,
    ]
    | None = None,
) -> Callable[..., subprocess.CompletedProcess[bytes]]:
    """Build a run_review_command stub that records each target."""

    def run_check(
        args: list[str] | tuple[str, ...],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[bytes]:
        target = args[2]
        calls.append(target)
        if handler is not None:
            outcome = handler(args, target)
            if outcome is not None:
                return outcome
        return subprocess.CompletedProcess(args, 0)

    return run_check


class FakeDockerSocket:
    def __init__(self, error: int | None) -> None:
        self.error = error

    def __enter__(self) -> FakeDockerSocket:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def connect(self, path: str) -> None:
        if self.error is not None:
            raise OSError(self.error, "connect failed", path)


@pytest.mark.parametrize(
    ("error", "denied"),
    (
        (errno.EPERM, True),
        (errno.EACCES, False),
        (errno.ENOENT, False),
        (errno.ECONNREFUSED, False),
        (None, False),
    ),
)
def test_only_a_sandbox_denial_of_the_docker_socket_stops_the_task(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: int | None,
    denied: bool,
) -> None:
    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(task_runtime.sys, "platform", "darwin")
    monkeypatch.setattr(task_runtime.socket, "AF_UNIX", 1, raising=False)
    monkeypatch.setattr(
        task_runtime.socket, "socket", lambda *_args: FakeDockerSocket(error)
    )

    if denied:
        with pytest.raises(SystemExit) as stopped:
            real_require_unsandboxed_docker_socket()
        assert stopped.value.code == 1
        assert capsys.readouterr().err == (
            "dial unix /var/run/docker.sock: connect: operation not permitted\n"
        )
    else:
        real_require_unsandboxed_docker_socket()
        assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("outcome", "denied"),
    (
        (PermissionError(errno.EACCES, "Permission denied"), True),
        (FileNotFoundError(errno.ENOENT, "No such file or directory"), False),
        (OSError(errno.EBUSY, "Pipe busy"), False),
        (None, False),
    ),
)
def test_only_a_windows_permission_denial_of_the_docker_pipe_stops_the_task(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    outcome: OSError | None,
    denied: bool,
) -> None:
    closed: list[int] = []

    def fake_open(path: str, flags: int) -> int:
        assert path == task_runtime.DOCKER_WINDOWS_PIPE
        assert flags == task_runtime.os.O_RDWR
        if outcome is not None:
            raise outcome
        return 42

    monkeypatch.delenv("DOCKER_HOST", raising=False)
    monkeypatch.setattr(task_runtime.sys, "platform", "win32")
    monkeypatch.setattr(task_runtime.os, "open", fake_open)
    monkeypatch.setattr(task_runtime.os, "close", closed.append)

    if denied:
        with pytest.raises(SystemExit) as stopped:
            real_require_unsandboxed_docker_socket()
        assert stopped.value.code == 1
        assert capsys.readouterr().err == (
            "file system sandbox blocked: cannot connect to "
            r"\\.\pipe\docker_engine"
            "\n"
        )
        assert closed == []
    else:
        real_require_unsandboxed_docker_socket()
        assert capsys.readouterr().err == ""
        assert closed == ([42] if outcome is None else [])


def test_windows_docker_pipe_check_skips_when_docker_host_is_set(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected(*_args: object, **_kwargs: object) -> int:
        pytest.fail("os.open ran even though DOCKER_HOST was set")

    monkeypatch.setenv("DOCKER_HOST", "tcp://127.0.0.1:2375")
    monkeypatch.setattr(task_runtime.sys, "platform", "win32")
    monkeypatch.setattr(task_runtime.os, "open", unexpected)

    real_require_unsandboxed_docker_socket()


@pytest.mark.parametrize("target", ("lint-k8s", "lint-workflows", "review-repo-full"))
def test_docker_socket_denial_stops_before_any_check_runs(
    monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    def deny() -> None:
        raise SystemExit(1)

    def unexpected(*_args: object, **_kwargs: object) -> None:
        pytest.fail("a check ran after the Docker socket was denied")

    monkeypatch.setattr(tasks, "require_unsandboxed_docker_socket", deny)
    monkeypatch.setattr(review_repo, "require_unsandboxed_docker_socket", deny)
    monkeypatch.setattr(tasks, "target_check_docker", lambda: None)
    monkeypatch.setattr(tasks, "run", unexpected)
    monkeypatch.setattr(review_repo, "run_fast_review_checks", unexpected)

    with pytest.raises(SystemExit):
        tasks.TARGETS[target]()


def test_review_targets_are_registered() -> None:
    assert tasks.TARGETS["review-repo-fast"] is tasks.target_review_repo_fast
    assert tasks.TARGETS["review-repo-full"] is tasks.target_review_repo_full
    assert (
        tasks.TARGETS["validate-bicep-parameters"]
        is tasks.target_validate_bicep_parameters
    )
    assert tasks.TARGETS["validate-helm-values"] is tasks.target_validate_helm_values


@pytest.mark.parametrize(
    "failing_template", (None, "infra/main.bicep", "infra/sli/main.bicep")
)
def test_build_bicep_checks_both_layers_and_propagates_failure(
    monkeypatch: pytest.MonkeyPatch, failing_template: str | None, tmp_path: Path
) -> None:
    calls: list[str] = []
    bicep = tmp_path / "1.2.3" / "bicep"
    monkeypatch.setattr(tasks, "bicep_cli_version", lambda: "1.2.3")
    monkeypatch.setattr(tasks, "install_bicep_cli", lambda version: bicep)

    def build(args: list[str], *, env: dict[str, str]) -> None:
        assert args[:2] == [str(bicep), "build"]
        assert args[3] == "--stdout"
        assert env == {"DOTNET_BUNDLE_EXTRACT_BASE_DIR": str(bicep.parent / "extract")}
        calls.append(args[2])
        if args[2] == failing_template:
            raise SystemExit(1)

    monkeypatch.setattr(tasks, "command_output", build)
    if failing_template is None:
        tasks.target_build_bicep()
    else:
        with pytest.raises(SystemExit) as error:
            tasks.target_build_bicep()
        assert error.value.code == 1
    assert calls == (
        ["infra/main.bicep"]
        if failing_template == "infra/main.bicep"
        else ["infra/main.bicep", "infra/sli/main.bicep"]
    )


@pytest.mark.parametrize("published_matches", (True, False))
def test_install_bicep_cli_verifies_the_published_digest(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, published_matches: bool
) -> None:
    import hashlib
    import io

    payload = b"bicep-binary"
    published = hashlib.sha256(payload if published_matches else b"other").hexdigest()
    downloads: list[str] = []
    monkeypatch.setattr(tasks, "ROOT", tmp_path)
    monkeypatch.setattr(tasks, "bicep_asset_name", lambda: "bicep-osx-arm64")
    monkeypatch.setattr(tasks.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(
        tasks,
        "bicep_release_asset",
        lambda version, asset: ("https://example.invalid/bicep", published),
    )

    def urlopen(request: Any, timeout: float) -> io.BytesIO:
        assert "Authorization" not in request.headers
        downloads.append(request.full_url)
        return io.BytesIO(payload)

    monkeypatch.setattr(tasks.urllib.request, "urlopen", urlopen)
    directory = tmp_path / ".tools" / "bicep" / "1.2.3"
    if published_matches:
        executable = tasks.install_bicep_cli("1.2.3")
        assert executable == directory / "bicep"
        assert executable.read_bytes() == payload
        assert tasks.install_bicep_cli("1.2.3") == executable
        assert downloads == ["https://example.invalid/bicep"]
    else:
        with pytest.raises(tasks.BicepCliUnavailableError, match="does not match"):
            tasks.install_bicep_cli("1.2.3")
        assert list(directory.iterdir()) == []


def test_kubernetes_validation_includes_nested_yaml_and_yml(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    repository = tmp_path / "repository"
    (repository / "k8s/nested").mkdir(parents=True)
    (repository / "k8s/root.yaml").write_text("kind: Namespace\n", encoding="utf-8")
    (repository / "k8s/nested/resource.yml").write_text(
        "kind: ConfigMap\n", encoding="utf-8"
    )
    (repository / "k8s/ignored.txt").write_text("ignored\n", encoding="utf-8")
    calls: list[tuple[str, ...]] = []
    monkeypatch.setattr(tasks, "ROOT", repository)
    monkeypatch.setattr(tasks, "target_check_docker", lambda: None)
    monkeypatch.setattr(
        tasks,
        "run",
        lambda args, **_kwargs: (
            calls.append(tuple(args)) or subprocess.CompletedProcess(args, 0)
        ),
    )

    tasks.target_lint_k8s()

    assert calls[0][-2:] == (
        "k8s/nested/resource.yml",
        "k8s/root.yaml",
    )
    assert "-skip" in calls[0]
    assert tasks.KUBECONFORM_SKIP in calls[0]


def test_helm_values_validation_uses_pinned_chart(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    repository = tmp_path / "repository"
    values = repository / tasks.CHAOS_MESH_VALUES
    values.parent.mkdir(parents=True)
    values.write_text("chaosDaemon:\n  runtime: containerd\n", encoding="utf-8")
    calls: list[tuple[tuple[str, ...], dict[str, object]]] = []
    monkeypatch.setattr(tasks, "ROOT", repository)
    monkeypatch.setattr(tasks, "require_command", lambda _command: None)
    monkeypatch.setattr(
        tasks,
        "run",
        lambda args, **kwargs: (
            calls.append((tuple(args), kwargs)) or subprocess.CompletedProcess(args, 0)
        ),
    )

    tasks.target_validate_helm_values()

    assert calls[0][0] == (
        "helm",
        "repo",
        "add",
        "chaos-mesh",
        tasks.CHAOS_MESH_REPOSITORY,
    )
    command, render_options = calls[1]
    assert command[:4] == (
        "helm",
        "template",
        "chaos-mesh",
        "chaos-mesh/chaos-mesh",
    )
    assert tasks.CHAOS_MESH_CHART_VERSION in command
    assert str(values) in command
    assert render_options["timeout"] == 180
    assert render_options["env"] == calls[0][1]["env"]


def test_chaos_mesh_chart_version_is_read_from_azure_yaml(tmp_path: Path) -> None:
    azure_yaml = tmp_path / "azure.yaml"
    azure_yaml.write_text(
        "releases:\n"
        "  - name: chaos-mesh\n"
        "    chart: chaos-mesh/chaos-mesh\n"
        "    version: 9.9.9\n"
        "    values: infra/helm/chaos-mesh-values.yaml\n",
        encoding="utf-8",
    )

    assert renovate_contract.read_chaos_mesh_chart_version(azure_yaml) == "9.9.9"


def test_chaos_mesh_chart_version_rejects_ambiguous_azure_yaml(tmp_path: Path) -> None:
    azure_yaml = tmp_path / "azure.yaml"
    azure_yaml.write_text(
        "releases:\n"
        "  - name: chaos-mesh\n"
        "    chart: chaos-mesh/chaos-mesh\n"
        "    version: 1.0.0\n"
        "  - name: chaos-mesh-second\n"
        "    chart: chaos-mesh/chaos-mesh\n"
        "    version: 2.0.0\n",
        encoding="utf-8",
    )

    with pytest.raises(SystemExit) as error:
        renovate_contract.read_chaos_mesh_chart_version(azure_yaml)

    assert error.value.code == 1


def test_renovate_config_matches_its_own_declared_contract() -> None:
    assert (
        renovate_contract.renovate_contract_violations(
            renovate_contract.load_renovate_config()
        )
        == []
    )


def test_renovate_validator_image_updates_are_weekly() -> None:
    config = renovate_contract.load_renovate_config()
    rule = next(
        rule
        for rule in config["packageRules"]
        if rule["description"] == "renovate-validator-weekly"
    )
    assert config["timezone"] == "Asia/Tokyo"
    assert rule["matchPackageNames"] == ["renovate/renovate"]
    assert rule["matchManagers"] == ["custom.regex"]
    assert rule["schedule"] == ["* * * * 1"]


def _mutated_renovate_config(**overrides: object) -> dict[str, Any]:
    mutated = cast(
        dict[str, Any], json.loads(json.dumps(renovate_contract.load_renovate_config()))
    )
    mutated.update(overrides)
    return mutated


def test_renovate_covers_every_scheduled_version_update_ecosystem() -> None:
    """Renovate is the only scheduled version update mechanism.

    The built-in managers own the Python workspace, GitHub Actions, and
    Dockerfiles; the custom managers own every coordinate a built-in manager
    cannot read. Together they must cover the whole agreed target list.
    """
    config = renovate_contract.load_renovate_config()

    assert config["enabledManagers"] == [
        "pep621",
        "github-actions",
        "dockerfile",
        "custom.regex",
    ]
    assert {
        item.dep_name_template
        for item in renovate_contract.RENOVATE_MANAGER_EXPECTATIONS
    } == {
        "chaos-mesh",
        "rhysd/actionlint",
        "ghcr.io/yannh/kubeconform",
        "renovate/renovate",
        "Azure/bicep",
        "evilmartians/lefthook",
        "Azure/azure-dev",
        "uv",
    }


def test_renovate_config_contract_rejects_automerge() -> None:
    violations = renovate_contract.renovate_contract_violations(
        _mutated_renovate_config(automerge=True)
    )

    assert any("automerge" in violation for violation in violations)


def test_renovate_config_contract_rejects_a_different_pr_hourly_limit() -> None:
    violations = renovate_contract.renovate_contract_violations(
        _mutated_renovate_config(prHourlyLimit=2)
    )

    assert any("prHourlyLimit" in violation for violation in violations)


def test_renovate_config_contract_requires_an_explicit_pr_hourly_limit() -> None:
    config = renovate_contract.load_renovate_config()
    del config["prHourlyLimit"]

    violations = renovate_contract.renovate_contract_violations(config)

    assert any("prHourlyLimit" in violation for violation in violations)


def test_renovate_config_contract_rejects_a_disabled_manager() -> None:
    violations = renovate_contract.renovate_contract_violations(
        _mutated_renovate_config(enabledManagers=["custom.regex"])
    )

    assert any("enabledManagers" in violation for violation in violations)


def test_renovate_config_contract_requires_the_dependency_dashboard() -> None:
    violations = renovate_contract.renovate_contract_violations(
        _mutated_renovate_config(dependencyDashboard=False)
    )

    assert any("dependencyDashboard" in violation for violation in violations)


def test_renovate_config_contract_rejects_global_dashboard_approval() -> None:
    violations = renovate_contract.renovate_contract_violations(
        _mutated_renovate_config(dependencyDashboardApproval=True)
    )

    assert any("dependencyDashboardApproval" in violation for violation in violations)


def test_renovate_config_contract_requires_explicit_dashboard_approval_default() -> (
    None
):
    config = renovate_contract.load_renovate_config()
    del config["dependencyDashboardApproval"]

    violations = renovate_contract.renovate_contract_violations(config)

    assert any("dependencyDashboardApproval" in violation for violation in violations)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("enabled", False),
        ("minimumReleaseAge", "0 days"),
        ("prConcurrentLimit", 0),
        ("vulnerabilityFixStrategy", "highest"),
    ],
)
def test_renovate_config_contract_rejects_vulnerability_policy_drift(
    field: str, value: object
) -> None:
    config = renovate_contract.load_renovate_config()
    alerts = dict(config["vulnerabilityAlerts"])
    alerts[field] = value

    violations = renovate_contract.renovate_contract_violations(
        _mutated_renovate_config(vulnerabilityAlerts=alerts)
    )

    assert any("vulnerabilityAlerts" in violation for violation in violations)


def test_renovate_config_contract_rejects_a_missing_package_rule() -> None:
    config = renovate_contract.load_renovate_config()
    rules = [
        rule
        for rule in config["packageRules"]
        if rule["description"] != "uv-single-pull-request"
    ]

    violations = renovate_contract.renovate_contract_violations(
        _mutated_renovate_config(packageRules=rules)
    )

    assert any("uv-single-pull-request" in violation for violation in violations)


def test_renovate_config_contract_rejects_a_corrupted_custom_manager() -> None:
    config = cast(
        dict[str, Any], json.loads(json.dumps(renovate_contract.load_renovate_config()))
    )
    for manager in config["customManagers"]:
        if manager["description"] == "bicep-cli-version":
            manager["datasourceTemplate"] = "docker"

    violations = renovate_contract.renovate_contract_violations(config)

    assert any("bicep-cli-version" in violation for violation in violations)


def test_renovate_custom_managers_never_duplicate_a_builtin_manager() -> None:
    """No custom manager may re-extract a file a built-in manager reads."""
    for expectation in renovate_contract.RENOVATE_MANAGER_EXPECTATIONS:
        assert not expectation.target_path.endswith("Dockerfile")
        assert not expectation.target_path.startswith("src/")
    assert renovate_contract._renovate_manager_overlap_violations() == []


def test_uv_pin_coordinates_move_in_one_pull_request() -> None:
    """The uv lower bound and the Docker uv image must land together.

    Renovate groups both coordinates, and CI runs check-uv-version so a pull
    request that moved only one of them fails instead of merging a half-applied
    pin.
    """
    config = renovate_contract.load_renovate_config()
    group = next(
        rule
        for rule in config["packageRules"]
        if rule["description"] == "uv-single-pull-request"
    )

    assert group["groupName"] == "uv"
    assert set(group["matchPackageNames"]) == {"uv", "astral/uv"}
    ci = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert 'scripts/tasks.py" check-uv-version' in ci
    assert 'scripts/tasks.py" check-version-pins' in ci


def test_python_dependency_updates_stay_candidate_detection_only() -> None:
    """Renovate must not regenerate uv.lock; refresh-uv-lock.yml owns that."""
    config = renovate_contract.load_renovate_config()
    assert config["dependencyDashboardApproval"] is False
    rule = next(
        item
        for item in config["packageRules"]
        if item["description"] == "python-workspace-candidate-detection-only"
    )

    assert rule["matchManagers"] == ["pep621"]
    assert rule["dependencyDashboardApproval"] is True
    assert (REPO_ROOT / ".github" / "workflows" / "refresh-uv-lock.yml").exists()


def test_renovate_manager_expectations_match_exactly_one_coordinate_each() -> None:
    for expectation in renovate_contract.RENOVATE_MANAGER_EXPECTATIONS:
        text = (tasks.ROOT / expectation.target_path).read_text(encoding="utf-8")
        matches = list(tasks.re.finditer(expectation.pattern, text))
        assert len(matches) == expectation.expected_match_count, expectation.description


# An independent renovate --dry-run=extract JSON fixture, hand-written rather
# than derived from RENOVATE_MANAGER_EXPECTATIONS, so the parser/validator
# contract is not just the expectation table agreeing with itself. Renovate
# emits every custom.regex manager under the "regex" group and can repeat a
# dependency, so the fixture deliberately duplicates one entry.
_RENOVATE_EXTRACTION_FIXTURE = (
    json.dumps(
        {
            "msg": "Extracted dependencies",
            "packageFiles": {
                "regex": [
                    {
                        "packageFile": "azure.yaml",
                        "deps": [{"depName": "chaos-mesh", "currentValue": "2.8.3"}],
                    },
                    {
                        "packageFile": "azure.yaml",
                        "deps": [{"depName": "chaos-mesh", "currentValue": "2.8.3"}],
                    },
                    {
                        "packageFile": "scripts/tasks.py",
                        "deps": [
                            {"depName": "rhysd/actionlint", "currentValue": "1.7.12"}
                        ],
                    },
                    {
                        "packageFile": "scripts/tasks.py",
                        "deps": [
                            {
                                "depName": "ghcr.io/yannh/kubeconform",
                                "currentValue": "v0.7.0",
                            }
                        ],
                    },
                    {
                        "packageFile": "scripts/tasks.py",
                        "deps": [
                            {"depName": "renovate/renovate", "currentValue": "44.51.2"}
                        ],
                    },
                    {
                        "packageFile": ".github/workflows/ci.yml",
                        "deps": [{"depName": "Azure/bicep", "currentValue": "0.46.1"}],
                    },
                    {
                        "packageFile": "azure.yaml",
                        "deps": [
                            {
                                "depName": "Azure/azure-dev",
                                "currentValue": "1.28.1",
                            }
                        ],
                    },
                    {
                        "packageFile": "pyproject.toml",
                        "deps": [{"depName": "uv", "currentValue": "0.12.2"}],
                    },
                ]
            },
        }
    )
    + "\n"
).encode()

_RENOVATE_EXTRACTION_EXPECTED = {
    ("regex", "azure.yaml", "chaos-mesh", "2.8.3"),
    ("regex", "scripts/tasks.py", "rhysd/actionlint", "1.7.12"),
    ("regex", "scripts/tasks.py", "ghcr.io/yannh/kubeconform", "v0.7.0"),
    ("regex", "scripts/tasks.py", "renovate/renovate", "44.51.2"),
    ("regex", ".github/workflows/ci.yml", "Azure/bicep", "0.46.1"),
    ("regex", "azure.yaml", "Azure/azure-dev", "1.28.1"),
    ("regex", "pyproject.toml", "uv", "0.12.2"),
}


def test_parse_renovate_extraction_collapses_duplicates() -> None:
    parsed = renovate_contract.parse_renovate_extraction(_RENOVATE_EXTRACTION_FIXTURE)

    assert parsed == _RENOVATE_EXTRACTION_EXPECTED


def test_parse_renovate_extraction_raises_when_no_record_present() -> None:
    with pytest.raises(renovate_contract.RenovateExtractionError):
        renovate_contract.parse_renovate_extraction(b'{"msg": "some other log line"}\n')


def test_expected_renovate_extractions_covers_the_real_coordinates() -> None:
    expected = renovate_contract.expected_renovate_extractions()

    dep_names = {dep_name for _manager, _file, dep_name, _value in expected}
    assert dep_names == {
        "chaos-mesh",
        "rhysd/actionlint",
        "ghcr.io/yannh/kubeconform",
        "renovate/renovate",
        "Azure/bicep",
        "evilmartians/lefthook",
        "Azure/azure-dev",
        "uv",
    }
    assert all(manager == "regex" for manager, _file, _dep, _value in expected)


def test_check_renovate_config_stays_out_of_the_offline_review(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The official validator needs Docker, so no review target may call it."""
    assert "check-renovate-config" not in {
        check.target_name
        for check in (*review_repo.FAST_REVIEW_CHECKS, *review_repo.FULL_REVIEW_CHECKS)
    }
    monkeypatch.setattr(tasks.shutil, "which", lambda _command: None)

    with pytest.raises(SystemExit) as error:
        tasks.target_check_renovate_config()

    assert error.value.code == 1


def test_check_renovate_config_reports_an_extraction_mismatch(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        renovate_contract,
        "run_renovate_config_validator",
        lambda: "INFO: Config validated",
    )
    monkeypatch.setattr(renovate_contract, "run_renovate_extraction", lambda: b"")
    monkeypatch.setattr(
        renovate_contract, "parse_renovate_extraction", lambda _stdout: set()
    )

    with pytest.raises(SystemExit) as error:
        tasks.target_check_renovate_config()

    assert error.value.code == 1
    assert "--dry-run=extract result does not match" in capsys.readouterr().err


def _write_range_fixture(repository: Path, azd_range: str, bundle_version: str) -> None:
    (repository / renovate_contract.AZURE_YAML_PATH).parent.mkdir(
        parents=True, exist_ok=True
    )
    (repository / renovate_contract.AZURE_YAML_PATH).write_text(
        f"requiredVersions:\n  azd: '{azd_range}'\n", encoding="utf-8"
    )
    host_json_path = repository / renovate_contract.FUNCTIONS_HOST_JSON_PATH
    host_json_path.parent.mkdir(parents=True, exist_ok=True)
    host_json_path.write_text(
        json.dumps(
            {
                "extensionBundle": {
                    "id": "Microsoft.Azure.Functions.ExtensionBundle",
                    "version": bundle_version,
                }
            }
        ),
        encoding="utf-8",
    )


def test_fast_review_timeout_retains_diagnostics_and_next_check_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def handler(
        args: list[str] | tuple[str, ...],
        target: str,
    ) -> subprocess.CompletedProcess[bytes] | None:
        if target == "check-repo-health":
            raise subprocess.TimeoutExpired(
                args,
                tasks.REVIEW_CHECK_TIMEOUT_SECONDS,
                output=b"partial test results",
                stderr=b"last diagnostic",
            )
        return None

    monkeypatch.setattr(
        review_repo,
        "run_review_command",
        review_command_stub(calls, handler=handler),
    )

    results = review_repo.run_fast_review_checks()

    assert calls == list(FAST_TARGET_CALLS)
    assert [(result.name, result.execution) for result in results] == [
        ("repo-health", "timed-out"),
        ("uv-version", "exited"),
        ("public-lock", "exited"),
        ("publisher-requirements", "exited"),
        ("version-pins", "exited"),
    ]
    assert results[0].returncode is None
    assert results[0].stdout_tail == "partial test results"
    assert results[0].stderr_tail == "last diagnostic"
    assert review_repo.review_command_exit_code(results) == 0


def test_qa_app_cli_can_skip_publisher_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[bool] = []
    monkeypatch.setattr(
        tasks,
        "target_qa_app",
        lambda *, check_publisher_requirements=True: calls.append(
            check_publisher_requirements
        ),
    )

    result = tasks.main(["qa-app", "--skip-publisher-requirements"])

    assert result == 0
    assert calls == [False]


def test_review_repo_fast_runs_every_deterministic_target_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(review_repo, "run_review_command", review_command_stub(calls))

    tasks.target_review_repo_fast()

    assert calls == list(FAST_TARGET_CALLS)
    assert len(calls) == len(set(calls))


def test_review_repo_fast_records_not_started_targets_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        review_repo,
        "probe_review_tool",
        lambda command: f"{command} was not found" if command == "uv" else None,
    )
    monkeypatch.setattr(review_repo, "run_review_command", review_command_stub(calls))

    tasks.target_review_repo_fast()

    assert calls == [
        "check-repo-health",
        "check-public-lock",
        "check-publisher-requirements",
        "check-version-pins",
    ]
    output = capsys.readouterr()
    assert (
        "[exited] (process-exited) repo-health: process exited with code 0"
        in output.out
    )
    assert (
        "[not-started] (tool-preflight-failed) uv-version: "
        "required tool preflight failed: uv was not found" in output.err
    )
    assert (
        "[exited] (process-exited) public-lock: process exited with code 0"
        in output.out
    )
    assert "see execution records for limitations" in output.out
    assert "Fast repository review passed" not in output.out


def test_review_repo_fast_marks_real_failure_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[str] = []

    def handler(
        args: list[str] | tuple[str, ...],
        target: str,
    ) -> subprocess.CompletedProcess[bytes] | None:
        if target == "check-repo-health":
            return subprocess.CompletedProcess(
                args,
                7,
                stdout=b"",
                stderr=b"AssertionError: repository health failed",
            )
        return None

    monkeypatch.setattr(
        review_repo,
        "run_review_command",
        review_command_stub(calls, handler=handler),
    )

    with pytest.raises(SystemExit) as error:
        tasks.target_review_repo_fast()

    assert error.value.code == 1
    assert calls == list(FAST_TARGET_CALLS)
    assert (
        "[exited] (process-exited) repo-health: process exited with code 7"
        in capsys.readouterr().err
    )


def test_review_repo_fast_records_start_failure_and_continues(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[str] = []

    def handler(
        _args: list[str] | tuple[str, ...],
        target: str,
    ) -> subprocess.CompletedProcess[bytes] | None:
        if target == "check-repo-health":
            raise OSError("cannot execute")
        return None

    monkeypatch.setattr(
        review_repo,
        "run_review_command",
        review_command_stub(calls, handler=handler),
    )

    tasks.target_review_repo_fast()

    assert calls == list(FAST_TARGET_CALLS)
    assert (
        "[not-started] (check-start-failed) repo-health: "
        "check could not be started: cannot execute" in capsys.readouterr().err
    )


def test_review_repo_fast_propagates_keyboard_interrupt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        review_repo,
        "run_review_command",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(KeyboardInterrupt()),
    )

    with pytest.raises(KeyboardInterrupt):
        tasks.target_review_repo_fast()


def test_review_checks_preclassify_each_required_tool() -> None:
    fast_tools = {
        check.name: check.required_tools for check in review_repo.FAST_REVIEW_CHECKS
    }
    full_tools = {
        check.name: check.required_tools for check in review_repo.FULL_REVIEW_CHECKS
    }

    assert fast_tools == {
        "repo-health": ("git",),
        "uv-version": ("uv",),
        "public-lock": (),
        "publisher-requirements": (),
        "version-pins": (),
    }
    assert full_tools == {
        "qa-app": ("git", "uv"),
        "qa-scripts": ("git", "uv"),
        "test-hooks": ("git", "uv", "lefthook"),
        "build-bicep": ("git",),
        "lint-k8s": ("git", "docker"),
        "validate-helm-values": ("helm",),
        "lint-workflows": ("git", "docker"),
    }
    assert review_repo.FULL_REVIEW_CHECKS[0].target_arguments == (
        "--skip-publisher-requirements",
    )


def test_review_checks_do_not_select_or_forward_approved_index_configuration(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config_path = tmp_path / "uv.toml"
    config_path.write_text(
        '[[index]]\nname = "approved-index"\n'
        'url = "https://packages.example.test/simple"\ndefault = true\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("UV_INDEX_APPROVED_INDEX_USERNAME", "username")
    monkeypatch.setenv("UV_INDEX_APPROVED_INDEX_PASSWORD", "password")
    monkeypatch.setattr(
        tasks,
        "selected_approved_index_config",
        lambda: pytest.fail("review must not select or sync a package index"),
    )
    monkeypatch.setattr(
        review_repo, "classify_review_tools", lambda checks: (list(checks), [])
    )
    observed: dict[str, str] = {}

    def run_check(
        _args: list[str] | tuple[str, ...],
        *,
        env: dict[str, str],
        **_kwargs: object,
    ) -> subprocess.CompletedProcess[bytes]:
        observed.update(env)
        return subprocess.CompletedProcess([], 0)

    monkeypatch.setattr(review_repo, "run_review_command", run_check)

    review_repo.run_review_checks((review_repo.ReviewCheck("qa-app", "qa-app", ()),))

    assert observed == {}


def test_full_review_never_repeats_a_fast_check() -> None:
    fast_names = {check.name for check in review_repo.FAST_REVIEW_CHECKS}
    fast_targets = {check.target_name for check in review_repo.FAST_REVIEW_CHECKS}
    full_names = {check.name for check in review_repo.FULL_REVIEW_CHECKS}
    full_targets = {check.target_name for check in review_repo.FULL_REVIEW_CHECKS}

    assert fast_names.isdisjoint(full_names)
    assert fast_targets.isdisjoint(full_targets)


def test_review_results_json_retains_execution_without_assessment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    calls: list[str] = []

    def handler(
        args: list[str] | tuple[str, ...],
        target: str,
    ) -> subprocess.CompletedProcess[bytes] | None:
        if target == "check-version-pins":
            return subprocess.CompletedProcess(
                args,
                1,
                stdout=b"",
                stderr=b"error: renovate.json must not enable automerge",
            )
        return None

    monkeypatch.setattr(
        review_repo,
        "run_review_command",
        review_command_stub(calls, handler=handler),
    )
    results_path = tmp_path / "results.json"

    with pytest.raises(SystemExit):
        tasks.target_review_repo_fast(results_path)

    document = json.loads(results_path.read_text(encoding="utf-8"))
    assert document["schema_version"] == review_repo.REVIEW_RESULTS_SCHEMA_VERSION
    assert document["mode"] == "fast"
    assert document["schema_version"] == 2
    assert "status" not in document
    assert "completion" not in document
    assert document["command_exit_code"] == 1
    assert document["execution_summary"] == {
        "total": 5,
        "exited_zero": 4,
        "exited_nonzero": 1,
        "not_started": 0,
        "timed_out": 0,
    }
    assert [check["name"] for check in document["checks"]] == list(FAST_CHECK_NAMES)
    version_pins = next(
        check for check in document["checks"] if check["name"] == "version-pins"
    )
    assert version_pins["execution"] == "exited"
    assert version_pins["returncode"] == 1
    assert version_pins["reason_code"] == review_repo.REVIEW_REASON_PROCESS_EXITED
    assert (
        version_pins["stderr_tail"] == "error: renovate.json must not enable automerge"
    )
    assert "status" not in version_pins


def test_review_results_document_empty_input_makes_no_assessment() -> None:
    document = review_repo.review_results_document("fast", [])

    assert "status" not in document
    assert document["execution_summary"] == {
        "total": 0,
        "exited_zero": 0,
        "exited_nonzero": 0,
        "not_started": 0,
        "timed_out": 0,
    }


def test_review_result_rejects_unknown_execution() -> None:
    with pytest.raises(ValueError, match="unknown review execution"):
        review_repo.ReviewResult("check", "unknown", "detail", "reason")


def test_review_result_rejects_empty_reason_code() -> None:
    with pytest.raises(ValueError, match="reason_code must not be empty"):
        review_repo.ReviewResult("check", "exited", "detail", "", returncode=0)


@pytest.mark.parametrize(
    ("execution", "returncode"),
    [("exited", None), ("not-started", 0), ("timed-out", 1)],
)
def test_review_result_requires_returncode_only_for_exited_process(
    execution: str, returncode: int | None
) -> None:
    with pytest.raises(ValueError, match="returncode"):
        review_repo.ReviewResult(
            "check", execution, "detail", "reason", returncode=returncode
        )


def test_review_repo_cli_accepts_results_json_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    results_path = tmp_path / "results.json"
    calls: list[Path | None] = []
    monkeypatch.setattr(
        tasks,
        "target_review_repo_fast",
        lambda results_json=None: calls.append(results_json),
    )

    assert tasks.main(["review-repo-fast", "--results-json", str(results_path)]) == 0
    assert calls == [results_path]


def test_kubernetes_schema_exclusions_have_one_configuration_source() -> None:
    with (REPO_ROOT / ".github" / "repo-health.toml").open("rb") as config_file:
        config = tomllib.load(config_file)

    assert tuple(sorted(config["kubernetes_schema_excluded_kinds"])) == (
        tasks.KUBECONFORM_SKIP_KINDS
    )
    assert ",".join(tasks.KUBECONFORM_SKIP_KINDS) == tasks.KUBECONFORM_SKIP


def test_review_qa_app_skips_publisher_check_already_run_by_fast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    for target_name in (
        "target_format_check",
        "target_lint_check",
        "target_typecheck",
        "target_test",
        "target_check_publisher_requirements",
    ):
        monkeypatch.setattr(
            tasks,
            target_name,
            lambda name=target_name: calls.append(name),
        )

    tasks.target_qa_app(check_publisher_requirements=False)

    assert calls == [
        "target_format_check",
        "target_lint_check",
        "target_typecheck",
        "target_test",
    ]


def test_typecheck_checks_linux_and_win32_platforms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(tasks, "run_uv", lambda args: calls.append(list(args)))

    tasks.target_typecheck()

    assert calls == [
        ["ty", "check", "--python-platform", "linux", *tasks.LINT_PATHS],
        ["ty", "check", "--python-platform", "win32", *tasks.LINT_PATHS],
    ]


@pytest.mark.parametrize(
    "target", ["check-repo-health", "review-repo-fast", "review-repo-full"]
)
def test_review_cli_rejects_removed_inventory_option(
    target: str,
    tmp_path: Path,
) -> None:
    with pytest.raises(SystemExit) as error:
        tasks.main([target, "--inventory-json", str(tmp_path / "inventory.json")])
    assert error.value.code == 2


def test_check_repo_health_generates_and_renders_one_json_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, Path]] = []

    def generate(destination: Path) -> int:
        calls.append(("generate", destination))
        destination.write_text('{"schema_version": "3.0"}\n', encoding="utf-8")
        return 0

    monkeypatch.setattr(tasks, "generate_repo_health_check_json", generate)
    monkeypatch.setattr(
        tasks,
        "render_repo_health_check",
        lambda report: calls.append(("render", report)),
    )

    tasks.target_check_repo_health()

    assert [name for name, _path in calls] == ["generate", "render"]
    assert calls[0][1] == calls[1][1]
    assert not calls[0][1].exists()


def test_fast_review_preserves_repository_health_exclusion_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    health = review_repo.FAST_REVIEW_CHECKS[0]
    assert health.name == "repo-health"
    monkeypatch.setattr(
        review_repo, "classify_review_tools", lambda _checks: ([health], [])
    )
    detail = (
        "Excluded Kubernetes documents: 1\n"
        "[excluded] k8s/app.yaml:document:1 Kustomization: schema exclusion\n"
    )
    monkeypatch.setattr(
        review_repo,
        "run_review_command",
        lambda *_args, **_kwargs: subprocess.CompletedProcess(
            [], 0, stdout=detail.encode(), stderr=b""
        ),
    )

    results = review_repo.run_fast_review_checks()

    assert results[0].execution == "exited"
    assert results[0].returncode == 0
    assert results[0].stdout_tail == detail


def test_review_repo_fast_skips_only_uv_version_when_uv_probe_fails(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(tasks.shutil, "which", lambda command: f"mock-{command}")

    def version_probe(
        args: list[str] | tuple[str, ...],
        *,
        cwd: Path,
        env: dict[str, str],
        timeout: float,
    ) -> subprocess.CompletedProcess[bytes]:
        del cwd, env, timeout
        if tuple(args) == review_repo.REVIEW_TOOL_VERSION_COMMANDS["uv"]:
            return subprocess.CompletedProcess(args, 1)
        if tuple(args) == review_repo.REVIEW_TOOL_VERSION_COMMANDS["git"]:
            return subprocess.CompletedProcess(args, 0)
        calls.append(args[2])
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(review_repo, "run_review_command", version_probe)
    monkeypatch.setattr(review_repo, "probe_review_tool", real_probe_review_tool)
    tasks.target_review_repo_fast()

    assert calls == [
        "check-repo-health",
        "check-public-lock",
        "check-publisher-requirements",
        "check-version-pins",
    ]
    output = capsys.readouterr()
    for name in ("repo-health", "public-lock", "publisher-requirements"):
        assert (
            f"[exited] (process-exited) {name}: process exited with code 0"
            in output.out
        )
    assert (
        "[not-started] (tool-preflight-failed) uv-version: "
        "required tool preflight failed: "
        "uv --version exited with code 1 during preflight"
    ) in output.err
    assert "see execution records for limitations" in output.out


@pytest.mark.parametrize(
    ("failure", "expected_detail"),
    [
        (
            subprocess.TimeoutExpired(("git", "--version"), 1),
            "git --version timed out during preflight",
        ),
        (
            OSError("cannot execute"),
            "git could not be started during preflight: cannot execute",
        ),
    ],
)
def test_review_tool_probe_failure_records_target_not_started(
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    expected_detail: str,
) -> None:
    monkeypatch.setattr(tasks.shutil, "which", lambda command: f"mock-{command}")
    monkeypatch.setattr(review_repo, "probe_review_tool", real_probe_review_tool)

    def fail_probe(*_args: object, **_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(review_repo, "run_review_command", fail_probe)

    runnable, results = review_repo.classify_review_tools(
        (review_repo.ReviewCheck("check", "check", ("git",)),)
    )

    assert runnable == []
    assert [(result.execution, result.detail) for result in results] == [
        ("not-started", f"required tool preflight failed: {expected_detail}")
    ]


def test_timed_out_process_tree_releases_isolation(tmp_path: Path) -> None:
    isolation = tmp_path / "isolation"
    isolation.mkdir()
    child_code = (
        "import subprocess, sys, time; "
        "subprocess.Popen([sys.executable, '-c', "
        "'import time; time.sleep(60)']); "
        "time.sleep(60)"
    )

    with pytest.raises(subprocess.TimeoutExpired):
        review_repo.run_review_command(
            [sys.executable, "-c", child_code],
            cwd=isolation,
            env={},
            timeout=0.5,
        )

    isolation.rmdir()
    assert not isolation.exists()


def test_isolated_command_streams_output_and_keeps_only_bounded_tail(
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
) -> None:
    output = b"prefix-" + (b"x" * (review_repo.REVIEW_LOG_TAIL_BYTES + 1024))
    code = (
        "import sys; sys.stdout.buffer.write("
        f"b'prefix-' + b'x' * {review_repo.REVIEW_LOG_TAIL_BYTES + 1024})"
    )

    completed = review_repo.run_review_command(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        env={},
        timeout=10,
    )

    assert completed.returncode == 0
    assert completed.stdout == output[-review_repo.REVIEW_LOG_TAIL_BYTES :]
    assert len(completed.stdout) == review_repo.REVIEW_LOG_TAIL_BYTES
    assert capsysbinary.readouterr().out == output


@pytest.mark.parametrize(
    ("log", "reason"),
    [
        ("Cannot connect to the Docker daemon. Is it running?", "Docker daemon"),
        (
            "Error pulling image: failed to pull image ghcr.io/example/test",
            "image pull",
        ),
        ("dial tcp: lookup ghcr.io: no such host", "DNS resolution"),
        ("SSL certificate problem: unable to get local issuer certificate", "TLS"),
        ("Failed to fetch package index: connection timed out", "package index"),
        ("Connection refused while contacting registry.example", "network connection"),
        ("Unable to download Bicep CLI", "Azure CLI"),
    ],
)
def test_environment_nonzero_exit_retains_evidence_and_existing_gate_policy(
    log: str,
    reason: str,
) -> None:
    completed = subprocess.CompletedProcess(
        ["check"],
        1,
        stdout=b"",
        stderr=log.encode(),
    )

    result = review_repo.review_process_result(
        review_repo.ReviewCheck("check", "check", ()),
        completed,
    )

    assert result.execution == "exited"
    assert result.returncode == 1
    assert result.stderr_tail == log
    assert review_repo.review_command_exit_code([result]) == 0


def test_pytest_assertion_diagnostics_retain_existing_gate_policy() -> None:
    completed = subprocess.CompletedProcess(
        ["check"],
        1,
        stdout=b"",
        stderr=(
            b"FAILED scripts/tests/test_lefthook.py::test_first - AssertionError\n"
            b"FAILED scripts/tests/test_lefthook.py::test_second - AssertionError\n"
            b"FAILED scripts/tests/test_lefthook.py::test_third - AssertionError\n"
            b"FAILED scripts/tests/test_uv_workflow.py::test_fourth - AssertionError\n"
            b"E       assert 4 == 0\n"
            b"4 failed, 106 passed\n"
        ),
    )

    result = review_repo.review_process_result(
        review_repo.ReviewCheck("test-hooks", "test-hooks", ()),
        completed,
    )

    assert result.execution == "exited"
    assert result.returncode == 1
    assert result.stderr_tail == completed.stderr.decode()
    assert review_repo.review_command_exit_code([result]) == 1


@pytest.mark.parametrize("returncode", [0, 7, -9])
def test_process_exit_does_not_infer_findings_or_confirmation(
    returncode: int,
) -> None:
    result = review_repo.review_process_result(
        review_repo.ReviewCheck("check", "check", ()),
        subprocess.CompletedProcess(
            ["check"],
            returncode,
            stdout=b"partial result",
            stderr=b"unknown diagnostic",
        ),
    )
    document = review_repo.review_results_document("fast", [result])
    record = document["checks"][0]

    assert record["execution"] == "exited"
    assert record["returncode"] == returncode
    assert record["stdout_tail"] == "partial result"
    assert record["stderr_tail"] == "unknown diagnostic"
    for key in ("status", "verification", "findings", "completion"):
        assert key not in record
        assert key not in document
    assert document["command_exit_code"] == (0 if returncode == 0 else 1)


def test_full_target_timeout_keeps_partial_results() -> None:
    check = review_repo.ReviewCheck("check", "check", ())
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(
            review_repo, "classify_review_tools", lambda _: ([check], [])
        )

        def timeout(*_args: object, **_kwargs: object) -> None:
            raise subprocess.TimeoutExpired(
                ["check"], 1, output=b"finished subtest", stderr=b"partial diagnostic"
            )

        monkeypatch.setattr(review_repo, "run_review_command", timeout)
        results = review_repo.run_review_checks([check])

    assert results[0].execution == "timed-out"
    assert results[0].returncode is None
    assert results[0].stdout_tail == "finished subtest"
    assert results[0].stderr_tail == "partial diagnostic"


def test_execution_summary_counts_partial_run_without_global_status() -> None:
    results = [
        review_repo.ReviewResult(
            "test", "exited", "test output", "process-exited", returncode=1
        ),
        review_repo.ReviewResult(
            "build", "exited", "build output", "process-exited", returncode=0
        ),
        review_repo.ReviewResult(
            "lint", "not-started", "tool missing", "tool-preflight-failed"
        ),
        review_repo.ReviewResult(
            "next", "timed-out", "partial output", "check-timeout"
        ),
    ]

    document = review_repo.review_results_document("full", results)

    assert document["execution_summary"] == {
        "total": 4,
        "exited_zero": 1,
        "exited_nonzero": 1,
        "not_started": 1,
        "timed_out": 1,
    }
    assert document["command_exit_code"] == 1
    assert "status" not in document
    assert len(document["checks"]) == 4


def test_repository_diagnostic_still_blocks_gate_with_environment_diagnostic() -> None:
    result = review_repo.review_process_result(
        review_repo.ReviewCheck("test", "test", ()),
        subprocess.CompletedProcess(
            ["test"],
            1,
            stdout=b"AssertionError: expected 2",
            stderr=b"Cannot connect to the Docker daemon",
        ),
    )

    assert review_repo.review_command_exit_code([result]) == 1
    assert result.stdout_tail == "AssertionError: expected 2"
    assert result.stderr_tail == "Cannot connect to the Docker daemon"


def test_command_nul_output_preserves_git_path_whitespace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stdout = b" leading.txt\0trailing.txt \0line\nbreak.txt\0"

    def completed_run(
        *_args: object, **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(["git"], 0, stdout=stdout, stderr=b"")

    monkeypatch.setattr(tasks.subprocess, "run", completed_run)

    assert tasks.command_nul_output(["git", "ls-files", "-z"]) == [
        " leading.txt",
        "trailing.txt ",
        "line\nbreak.txt",
    ]


def frontmatter_and_body(path: Path) -> tuple[dict[str, str], str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n")
    _, raw_frontmatter, body = text.split("---", 2)
    frontmatter = {}
    for line in raw_frontmatter.strip().splitlines():
        key, value = line.split(":", 1)
        frontmatter[key.strip()] = value.strip()
    return frontmatter, body


def test_review_repo_agent_contract() -> None:
    frontmatter, body = frontmatter_and_body(
        REPO_ROOT / ".github" / "agents" / "review-repo.agent.md"
    )

    assert frontmatter["name"] == "review-repo"
    assert "標準はfast（taskのみ）" in frontmatter["description"]
    assert "review-repo-fast" in body
    assert "review-repo-full" in body
    assert "FAST_REVIEW_CHECKS" in body
    assert "FULL_REVIEW_CHECKS" in body
    assert "`verify-coverage`" in body
    assert "同梱の`scripts/`・`references/`" in body
    assert "専用worktree" in body
    assert "task内部で別のcopyや一時Git repositoryを作成しない" in body
    assert "review-workspace" not in body
    assert "review-fingerprint" not in body
    assert "repository-freshness-checker" in body
    assert "bicep-api-version-updater" in body
    assert "ファイルの自動更新、commit、push、Pull Request作成を行わない" in body
    assert "理由が記録された対象外を問題へ再分類しない" in body
    assert "`execution`、`returncode`、`reason_code`" in body
    assert "非ゼロ終了だけで対象に不具合があると断定しない" in body
    assert "理由付きの除外が設定および契約と一致する場合" in body
    assert "指摘事項、懸念、要確認事項へ含めない" in body
    assert "各結果には、現在行うべき対処を併記する" in body
    assert "対処が不要な結果には、その旨を記載する" in body
    assert "今回判断できる内容を将来へ先送りしない" in body
    assert "根拠が将来の変更可能性だけの場合は指摘から削除する" in body


def test_repository_freshness_skill_contract() -> None:
    skill_path = (
        REPO_ROOT / ".github" / "skills" / "repository-freshness-checker" / "SKILL.md"
    )
    frontmatter, body = frontmatter_and_body(skill_path)

    assert frontmatter["name"] == "repository-freshness-checker"
    assert "公開Markdownリンク" in frontmatter["description"]
    assert "check-only" in body
    assert "事前の機械検査や対象抽出JSONは不要" in body
    assert "review-repo" not in body
    assert "通常のversion更新候補は確認範囲に含めない" in body
    assert "Azure Functions extension bundle" in body
    assert "Docker base imageのEOLは確認しない" in body
    for confirmation in ("verified", "unverified", "excluded"):
        assert confirmation in body
    assert "利用可能な公開文書の検索、取得手段" in body
    assert (
        "https://learn.microsoft.com/azure/azure-functions/"
        "extension-bundles#bundle-versions" in body
    )
    assert "functions-bindings-register#extension-bundles" not in body
    assert "`404`と`410`は到達性の確認状況を`verified`" in body
    assert "指摘があって未確認の事項も残る場合は両方を保持する" in body
    assert "ファイルの編集、自動更新" in body
    assert "Azure subscription" in body


def test_bicep_api_version_skill_exposes_non_editing_check_only_mode() -> None:
    _, body = frontmatter_and_body(
        REPO_ROOT / ".github" / "skills" / "bicep-api-version-updater" / "SKILL.md"
    )
    check_only = body.split("## check-onlyモード", 1)[1].split("## updateモード", 1)[0]

    assert "Azure認証を行わない" in check_only
    assert "review-repo" not in body
    assert "bicep-api-version-check" not in body
    assert "事前の検査結果や対象抽出JSONは不要" in body
    assert "subscriptionを照会しない" in check_only
    assert "Microsoft Learnの公開APIリファレンス" in check_only
    assert "Azure/azure-rest-api-specs" in check_only
    assert "どちらからも公開情報を取得できない対象は`unverified`" in check_only
    assert "az provider show" not in check_only
    assert "`edit`" not in check_only
    assert "ファイルを更新" not in check_only
    assert "## updateモード" in body
    assert "ユーザーの明示承認" in body
    assert "az provider show" in body.split("## updateモード", 1)[1]


def test_review_separates_confirmation_findings_and_execution() -> None:
    _, skill = frontmatter_and_body(
        REPO_ROOT / ".github/skills/bicep-api-version-updater/SKILL.md"
    )
    _, agent = frontmatter_and_body(REPO_ROOT / ".github/agents/review-repo.agent.md")
    documentation = (REPO_ROOT / "docs/dependency-management.md").read_text(
        encoding="utf-8"
    )

    assert "同じ宣言に指摘と更新候補の両方があってよい" in skill
    assert "未確認の事項が残っていても、確認できた指摘や更新候補は保持" in skill
    assert "更新候補を問題へ再分類しない" in agent
    assert "アプリとテストのどちらが誤っているかまでは断定しない" in agent
    for body in (agent, documentation):
        assert "全体statusや合否を付けない" in body
    assert "未確認の事項が残っていても確認できた内容は保持" in documentation
    assert "終了コード0を全対象の確認完了と扱わない" in documentation


@pytest.mark.parametrize(
    ("skill_name", "script_name"),
    [
        ("bicep-api-version-updater", "bicep_api_inventory.py"),
        ("repository-freshness-checker", "freshness_inventory.py"),
    ],
)
def test_specialist_skills_define_scope_and_incomplete_results(
    skill_name: str,
    script_name: str,
) -> None:
    skill_dir = REPO_ROOT / ".github" / "skills" / skill_name
    _, body = frontmatter_and_body(skill_dir / "SKILL.md")
    for reason in (
        "not-processed",
        "target-unresolved",
        "evidence-unavailable",
        "assessment-incomplete",
    ):
        assert f"`unverified`（`{reason}`）" in body
    assert "`unverified`、未読ファイル、未確定の対象範囲があれば「確認未完了」" in body
    assert "全体statusや合否は付けず" in body
    assert "未処理打ち切りの禁止" in body
    assert "外部制約" in body
    assert (skill_dir / "scripts" / script_name).is_file()
    assert (skill_dir / "scripts" / "tests" / f"test_{script_name}").is_file()
    for obsolete in ("`fail`", "`pass`", "`update-available`", "needs-fix"):
        assert obsolete not in body
    for caller_dependency in (
        "review-repo",
        "RUNNER_TEMP",
        "pre-agent",
        "--inventory-json",
    ):
        assert caller_dependency not in body


def test_skill_scripts_and_tests_are_wired_into_repository_qa() -> None:
    assert ".github/skills" in tasks.LINT_PATHS
    discovered = set(tasks.skill_test_paths())
    assert {
        ".github/skills/bicep-api-version-updater/scripts/tests",
        ".github/skills/bicep-what-if-analysis/scripts/tests",
        ".github/skills/repository-freshness-checker/scripts/tests",
    }.issubset(discovered)


def test_each_skill_directory_contains_skill_document() -> None:
    skills_directory = REPO_ROOT / ".github" / "skills"
    missing = sorted(
        path.name
        for path in skills_directory.iterdir()
        if path.is_dir() and not (path / "SKILL.md").is_file()
    )

    assert missing == []


ONLINE_TARGET_NAMES = ("check-renovate-config",)


def test_fast_review_runs_no_online_target() -> None:
    """Fast is offline by contract, so it may not call an external evaluator."""
    fast_targets = {check.target_name for check in review_repo.FAST_REVIEW_CHECKS}

    assert fast_targets.isdisjoint(ONLINE_TARGET_NAMES)
    assert fast_targets == {
        "check-repo-health",
        "check-uv-version",
        "check-public-lock",
        "check-publisher-requirements",
        "check-version-pins",
    }
    assert all(
        "docker" not in check.required_tools for check in review_repo.FAST_REVIEW_CHECKS
    )


def test_check_version_pins_touches_no_network_or_container_runtime(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The offline invariant check must reach its verdict from files alone."""

    def forbidden(*_args: object, **_kwargs: object) -> object:
        pytest.fail("check-version-pins must not perform an external lookup")

    monkeypatch.setattr(tasks.urllib.request, "urlopen", forbidden)
    monkeypatch.setattr(tasks, "open_github_url", forbidden)
    monkeypatch.setattr(tasks.subprocess, "run", forbidden)
    monkeypatch.setattr(tasks.shutil, "which", forbidden)

    tasks.target_check_version_pins()


def _version_pin_repository(tmp_path: Path) -> Path:
    """Copy every coordinate check-version-pins reads into a scratch tree."""
    repository = tmp_path / "repository"
    for relative in (
        ".github/renovate.json",
        ".github/workflows/ci.yml",
        "azure.yaml",
        "src/external-sli-publisher/host.json",
        "scripts/tasks.py",
        "pyproject.toml",
        "src/api/pyproject.toml",
        "src/external-sli-publisher/pyproject.toml",
        "src/api/Dockerfile",
        "infra/modules/functions/external-sli-publisher.bicep",
    ):
        source = REPO_ROOT / relative
        destination = repository / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(source.read_bytes())
    for source in (REPO_ROOT / ".github/workflows").iterdir():
        if source.suffix in {".yml", ".yaml", ".md"}:
            (repository / ".github/workflows" / source.name).write_bytes(
                source.read_bytes()
            )
    return repository


def test_check_version_pins_rejects_a_partial_python_runtime_update(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    repository = _version_pin_repository(tmp_path)
    minimum = tomllib.loads(
        (repository / "pyproject.toml").read_text(encoding="utf-8")
    )["project"]["requires-python"]
    expected_version = minimum.removeprefix(">=")
    inconsistent_version = f"{expected_version}-mismatch"
    workflow = repository / ".github/workflows/ci.yml"
    text = workflow.read_text(encoding="utf-8")
    expected_declaration = f'python-version: "{expected_version}"'
    assert expected_declaration in text
    workflow.write_text(
        text.replace(
            expected_declaration, f'python-version: "{inconsistent_version}"', 1
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(renovate_contract, "ROOT", repository)
    assert any(
        ".github/workflows/ci.yml" in violation
        for violation in renovate_contract.python_version_violations()
    )


def _run_version_pins(
    monkeypatch: pytest.MonkeyPatch, repository: Path
) -> int | str | None:
    monkeypatch.setattr(renovate_contract, "ROOT", repository)
    with pytest.raises(SystemExit) as error:
        tasks.target_check_version_pins()
    return error.value.code


def test_check_version_pins_rejects_a_returning_dependabot_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repository = _version_pin_repository(tmp_path)
    (repository / ".github" / "dependabot.yml").write_text(
        "version: 2\nupdates: []\n", encoding="utf-8"
    )

    assert _run_version_pins(monkeypatch, repository) == 1
    assert "Dependabot version updates must stay disabled" in capsys.readouterr().err


def test_check_version_pins_rejects_renovate_automerge(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repository = _version_pin_repository(tmp_path)
    config_path = repository / ".github" / "renovate.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    config["automerge"] = True
    config_path.write_text(json.dumps(config), encoding="utf-8")

    assert _run_version_pins(monkeypatch, repository) == 1
    assert "must not enable automerge" in capsys.readouterr().err


def test_check_version_pins_rejects_an_exact_pin_where_a_range_belongs(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """azd and the Functions bundle are ranges, never latest-comparable pins."""
    repository = _version_pin_repository(tmp_path)
    azure_yaml = repository / "azure.yaml"
    text = azure_yaml.read_text(encoding="utf-8", newline="")
    azure_yaml.write_text(
        tasks.re.sub(r"azd: *['\"]?>= *", "azd: ", text),
        encoding="utf-8",
        newline="",
    )

    assert _run_version_pins(monkeypatch, repository) == 1
    assert "requiredVersions.azd range" in capsys.readouterr().err


def test_check_version_pins_rejects_a_malformed_functions_bundle_range(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    repository = _version_pin_repository(tmp_path)
    host_json = repository / "src" / "external-sli-publisher" / "host.json"
    document = json.loads(host_json.read_text(encoding="utf-8"))
    document["extensionBundle"]["version"] = "4.0.0"
    host_json.write_text(json.dumps(document), encoding="utf-8")

    assert _run_version_pins(monkeypatch, repository) == 1
    assert "support range" in capsys.readouterr().err


def test_version_ranges_are_never_compared_against_a_latest_release() -> None:
    """No evaluator may treat azd or the Functions bundle as an exact pin."""
    assert renovate_contract.azd_minimum_version_range().startswith(">= ")
    assert renovate_contract.functions_bundle_support_range().startswith("[")
    assert "exact pin" in (renovate_contract.azd_minimum_version_range.__doc__ or "")
    renovate_targets = {
        item.target_path for item in renovate_contract.RENOVATE_MANAGER_EXPECTATIONS
    }
    assert "azure.yaml" in renovate_targets
    assert "src/external-sli-publisher/host.json" not in renovate_targets


@pytest.mark.parametrize(
    "image",
    [
        "renovate/renovate:45.45.2",
        "renovate/renovate:45.45.2-full",
    ],
)
def test_read_renovate_validator_image_accepts_contract_tags(
    tmp_path: Path,
    image: str,
) -> None:
    tasks_file = tmp_path / "tasks.py"
    tasks_file.write_text(
        f'RENOVATE_VALIDATOR_IMAGE = "{image}"\n',
        encoding="utf-8",
    )
    assert renovate_contract.read_renovate_validator_image(tasks_file) == image


def test_read_renovate_validator_image_rejects_unpinned_tag(tmp_path: Path) -> None:
    tasks_file = tmp_path / "tasks.py"
    tasks_file.write_text(
        'RENOVATE_VALIDATOR_IMAGE = "renovate/renovate:latest"\n',
        encoding="utf-8",
    )
    with pytest.raises(SystemExit):
        renovate_contract.read_renovate_validator_image(tasks_file)
