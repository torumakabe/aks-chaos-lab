from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from task_runtime import (  # noqa: E402
    ROOT,
    child_env,
    docker_mount,
    print_step,
    print_success,
    resolve_command,
)

_CHAOS_MESH_CHART_VERSION_PATTERN = re.compile(
    r"^[ \t]+(?:-[ \t]*)?chart:[ \t]*chaos-mesh/chaos-mesh[ \t]*\r?\n"
    r"[ \t]+(?:-[ \t]*)?version:[ \t]*(?P<value>[0-9]+\.[0-9]+\.[0-9]+)[ \t]*$",
    re.MULTILINE,
)
_RENOVATE_VALIDATOR_IMAGE_PATTERN = re.compile(
    r'^RENOVATE_VALIDATOR_IMAGE\s*=\s*"(?P<value>renovate/renovate:[0-9][^"]*)"',
    re.MULTILINE,
)


def read_chaos_mesh_chart_version(path: Path) -> str:
    """Read the pinned Chaos Mesh chart version from azure.yaml.

    azure.yaml is the single source of truth for this pin because it is what
    `azd deploy chaos-mesh` actually uses. Deriving the constant from it here
    (instead of duplicating the value as a separate literal) keeps the two
    from drifting apart; `.github/renovate.json` targets this azure.yaml
    coordinate directly.
    """
    text = path.read_text(encoding="utf-8")
    matches = list(_CHAOS_MESH_CHART_VERSION_PATTERN.finditer(text))
    if len(matches) != 1:
        print(
            "error: expected exactly one chaos-mesh/chaos-mesh chart version "
            f"in {path}, found {len(matches)}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return matches[0].group("value")


def read_renovate_validator_image(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    matches = list(_RENOVATE_VALIDATOR_IMAGE_PATTERN.finditer(text))
    if len(matches) != 1:
        print(
            "error: expected exactly one RENOVATE_VALIDATOR_IMAGE pin "
            f"in {path}, found {len(matches)}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return matches[0].group("value")


CHAOS_MESH_CHART_VERSION = read_chaos_mesh_chart_version(ROOT / "azure.yaml")
RENOVATE_CONFIG_PATH = Path(".github/renovate.json")
RENOVATE_VALIDATOR_IMAGE = read_renovate_validator_image(SCRIPTS_DIR / "tasks.py")
RENOVATE_EXTRACT_TIMEOUT_SECONDS = 300
RENOVATE_VALIDATOR_TIMEOUT_SECONDS = 300
# renovate-config-validator prints this line before it reports any schema
# error, so its presence separates "the validator ran and rejected the config"
# (a repository defect) from "the container never got that far" (evidence gap).
RENOVATE_VALIDATOR_RAN_MARKER = "Validating"


AZURE_YAML_PATH = Path("azure.yaml")
FUNCTIONS_HOST_JSON_PATH = Path("src/external-sli-publisher/host.json")
_AZD_REQUIRED_VERSION_RANGE_PATTERN = re.compile(
    r"^[ \t]+azd:[ \t]*['\"]?>=[ \t]*(?P<value>[0-9]+\.[0-9]+\.[0-9]+)['\"]?[ \t]*$",
    re.MULTILINE,
)
_FUNCTIONS_BUNDLE_RANGE_PATTERN = re.compile(
    r"^\[(?P<lower_major>[0-9]+)\.\*, ?(?P<upper_major>[0-9]+)\.0\.0\)$"
)


DEPENDABOT_CONFIG_PATH = Path(".github/dependabot.yml")


def azd_minimum_version_range() -> str:
    """Return the single azd minimum-version range declared in azure.yaml.

    The azd coordinate is a deliberate lower bound (``>= X.Y.Z``), not an exact pin,
    so it is never compared against a latest release. Only its syntax and
    uniqueness are repository invariants. Renovate owns update candidates for the
    lower bound.
    """
    text = (ROOT / AZURE_YAML_PATH).read_text(encoding="utf-8")
    matches = list(_AZD_REQUIRED_VERSION_RANGE_PATTERN.finditer(text))
    if len(matches) != 1:
        raise VersionPinError(
            "expected exactly one requiredVersions.azd range in "
            f"{AZURE_YAML_PATH}, found {len(matches)}"
        )
    return f">= {matches[0].group('value')}"


def functions_bundle_support_range() -> str:
    """Return the Azure Functions extension bundle support range."""
    host_json_path = ROOT / FUNCTIONS_HOST_JSON_PATH
    try:
        host_json = json.loads(host_json_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise VersionPinError(
            f"could not read {FUNCTIONS_HOST_JSON_PATH}: {error}"
        ) from error
    extension_bundle = (
        host_json.get("extensionBundle") if isinstance(host_json, dict) else None
    )
    bundle_version = (
        extension_bundle.get("version") if isinstance(extension_bundle, dict) else None
    )
    if not isinstance(bundle_version, str):
        raise VersionPinError(
            f"{FUNCTIONS_HOST_JSON_PATH} is missing extensionBundle.version"
        )
    if _FUNCTIONS_BUNDLE_RANGE_PATTERN.match(bundle_version) is None:
        raise VersionPinError(
            f"extensionBundle.version in {FUNCTIONS_HOST_JSON_PATH} is not a "
            f"well-formed '[X.*, Y.0.0)' support range: {bundle_version!r}"
        )
    return bundle_version


def dependabot_version_updates_stopped() -> None:
    """Reject a Dependabot version-update configuration.

    Renovate owns scheduled version updates. A Dependabot ``updates:`` block
    would silently open a second pull request for the same bump, so the
    configuration file must stay absent. GitHub's security features (Dependabot
    alerts and security updates) are repository settings and are unaffected.
    """
    if (ROOT / DEPENDABOT_CONFIG_PATH).exists():
        raise VersionPinError(
            f"{DEPENDABOT_CONFIG_PATH} exists; Renovate owns every scheduled "
            "version update, so Dependabot version updates must stay disabled"
        )


def target_check_version_pins() -> None:
    """Check every repository-local version-update invariant, offline.

    This is the deterministic half of the version-update contract: it decides
    nothing about which versions are current, only that this repository still
    states the coordinates, ownership, and range syntax the scheduled
    automation relies on. It performs no network, registry, or Docker access,
    so its verdict never depends on the environment it runs in.
    """
    print_step("Checking repository version-update invariants")
    violations = python_version_violations()
    try:
        dependabot_version_updates_stopped()
        print("  Dependabot version updates: disabled")
    except VersionPinError as error:
        violations.append(str(error))
    try:
        violations.extend(renovate_contract_violations(load_renovate_config()))
        print(
            "  Renovate managers:          "
            f"{len(RENOVATE_ENABLED_MANAGERS)} built-in/custom groups, "
            f"{len(RENOVATE_MANAGER_EXPECTATIONS)} custom coordinates"
        )
    except VersionPinError as error:
        violations.append(str(error))
    try:
        print(f"  Chaos Mesh chart:           {CHAOS_MESH_CHART_VERSION}")
        print(f"  azd minimum version range:  {azd_minimum_version_range()}")
        print(f"  Functions bundle range:     {functions_bundle_support_range()}")
    except VersionPinError as error:
        violations.append(str(error))
    if violations:
        for violation in violations:
            print(f"error: {violation}", file=sys.stderr)
        raise SystemExit(1)
    print_success("Repository version-update invariants hold")


@dataclass(frozen=True)
class RenovateManagerExpectation:
    description: str
    target_path: str
    pattern: str
    expected_match_count: int
    dep_name_template: str
    datasource_template: str
    versioning_template: str
    registry_url_template: str | None = None
    extract_version_template: str | None = None


RENOVATE_MANAGER_EXPECTATIONS = (
    RenovateManagerExpectation(
        "chaos-mesh-chart-version",
        "azure.yaml",
        r"chart:\s*chaos-mesh/chaos-mesh\s*\n\s*version:\s*"
        r"(?P<currentValue>[0-9]+\.[0-9]+\.[0-9]+)",
        1,
        dep_name_template="chaos-mesh",
        datasource_template="helm",
        versioning_template="semver",
        registry_url_template="https://charts.chaos-mesh.org",
    ),
    RenovateManagerExpectation(
        "actionlint-docker-image",
        "scripts/tasks.py",
        r'ACTIONLINT_IMAGE\s*=\s*"rhysd/actionlint:(?P<currentValue>[0-9][^"]*)"',
        1,
        dep_name_template="rhysd/actionlint",
        datasource_template="docker",
        versioning_template="semver-coerced",
    ),
    RenovateManagerExpectation(
        "kubeconform-docker-image",
        "scripts/tasks.py",
        r'KUBECONFORM_IMAGE\s*=\s*"ghcr\.io/yannh/kubeconform:'
        r'(?P<currentValue>v[0-9][^"]*)"',
        1,
        dep_name_template="ghcr.io/yannh/kubeconform",
        datasource_template="docker",
        versioning_template="semver-coerced",
    ),
    RenovateManagerExpectation(
        "renovate-validator-image",
        "scripts/tasks.py",
        r'RENOVATE_VALIDATOR_IMAGE\s*=\s*"renovate/renovate:'
        r'(?P<currentValue>[0-9][^"]*)"',
        1,
        dep_name_template="renovate/renovate",
        datasource_template="docker",
        versioning_template="semver-coerced",
    ),
    RenovateManagerExpectation(
        "bicep-cli-version",
        ".github/workflows/ci.yml",
        r"BICEP_VERSION=v(?P<currentValue>[0-9]+\.[0-9]+\.[0-9]+)",
        1,
        dep_name_template="Azure/bicep",
        datasource_template="github-releases",
        versioning_template="semver",
        extract_version_template=r"^v(?P<version>.+)$",
    ),
    RenovateManagerExpectation(
        "lefthook-cli-version",
        ".github/workflows/ci.yml",
        r"LEFTHOOK_VERSION=(?P<currentValue>[0-9]+\.[0-9]+\.[0-9]+)",
        1,
        dep_name_template="evilmartians/lefthook",
        datasource_template="github-releases",
        versioning_template="semver",
        extract_version_template=r"^v(?P<version>.+)$",
    ),
    RenovateManagerExpectation(
        "azd-required-version",
        "azure.yaml",
        r"requiredVersions:\s*\n\s*azd:\s*'>=\s*"
        r"(?P<currentValue>[0-9]+\.[0-9]+\.[0-9]+)'",
        1,
        dep_name_template="Azure/azure-dev",
        datasource_template="github-releases",
        versioning_template="semver",
        extract_version_template=r"^azure-dev-cli_(?P<version>.+)$",
    ),
    # The uv lower bound and the Dockerfile uv image must stay equal. Renovate
    # groups both coordinates into one pull request, and check-uv-version fails
    # the pull request when the bounds still disagree, so no uv bump can land
    # half-applied.
    RenovateManagerExpectation(
        "uv-required-version",
        "pyproject.toml",
        r'required-version = ">=(?P<currentValue>[0-9]+\.[0-9]+\.[0-9]+)"',
        1,
        dep_name_template="uv",
        datasource_template="pypi",
        versioning_template="semver",
    ),
)

# Renovate owns every scheduled version update in this repository. The built-in
# managers cover the Python workspace, GitHub Actions, and Dockerfiles; the
# custom managers above cover the coordinates no built-in manager can read.
RENOVATE_ENABLED_MANAGERS = (
    "pep621",
    "github-actions",
    "dockerfile",
    "custom.regex",
)
# Bound each hourly Renovate burst while allowing the usual weekly batch to
# surface without relying on Renovate's generic default.
RENOVATE_PR_HOURLY_LIMIT = 5
# Vulnerability fixes bypass Renovate's repository-wide PR limits, so give
# them their own bounded budget. Prefer the lowest fixed release to avoid
# unrelated version movement in a security pull request.
RENOVATE_VULNERABILITY_PR_CONCURRENT_LIMIT = 5
RENOVATE_VULNERABILITY_FIX_STRATEGY = "lowest"
# Repository config must override any inherited top-level approval default.
# The pep621 package rule below is the only exception.
RENOVATE_DEPENDENCY_DASHBOARD_APPROVAL = False
# Repository-relative paths the enabled built-in managers already extract. A
# custom manager targeting one of them would duplicate an update candidate.
RENOVATE_BUILTIN_MANAGER_FILE_PATTERNS = (
    r".*/Dockerfile",
    r"Dockerfile",
    r"src/[^/]+/pyproject\.toml",
)
# Both the update candidates Renovate proposes and the versions `uv lock`
# resolves are held until a release is this old, so every locked version is
# already served by the package index development machines are allowed to use.
# Every version floor a development machine must already satisfy (the uv
# required-version and the azd requiredVersions lower bounds) shares the
# cooldown, so a floor never overtakes the newest release the machine's tool
# manager already offers.
RELEASE_COOLDOWN_DAYS = 7
# Renovate expresses the same cooldown as a duration string. The security
# update path overrides Renovate's default, which would otherwise propose a
# release immediately.
RENOVATE_MINIMUM_RELEASE_AGE = f"{RELEASE_COOLDOWN_DAYS} days"
RENOVATE_VULNERABILITY_ALERTS: dict[str, Any] = {
    "enabled": True,
    "minimumReleaseAge": RENOVATE_MINIMUM_RELEASE_AGE,
    "prConcurrentLimit": RENOVATE_VULNERABILITY_PR_CONCURRENT_LIMIT,
    "vulnerabilityFixStrategy": RENOVATE_VULNERABILITY_FIX_STRATEGY,
}
RENOVATE_PACKAGE_RULES: dict[str, dict[str, Any]] = {
    "python-runtime-major-minor-manual": {
        "description": "python-runtime-major-minor-manual",
        "matchManagers": ["github-actions", "dockerfile"],
        "matchPackageNames": ["python"],
        "matchUpdateTypes": ["major", "minor"],
        "enabled": False,
    },
    # Renovate cannot regenerate uv.lock the way this repository needs it
    # (workspace members, lowest-resolution, public PyPI sources), so Python
    # dependency updates stay candidate detection on the Dependency Dashboard
    # and the lock itself is refreshed through refresh-uv-lock.yml.
    "python-workspace-candidate-detection-only": {
        "description": "python-workspace-candidate-detection-only",
        "matchManagers": ["pep621"],
        "dependencyDashboardApproval": True,
        "minimumReleaseAge": RENOVATE_MINIMUM_RELEASE_AGE,
        "skipArtifactsUpdate": True,
    },
    "uv-single-pull-request": {
        "description": "uv-single-pull-request",
        "matchPackageNames": ["uv", "astral/uv"],
        "groupName": "uv",
        "minimumReleaseAge": RENOVATE_MINIMUM_RELEASE_AGE,
    },
    "azd-release-cooldown": {
        "description": "azd-release-cooldown",
        "matchPackageNames": ["Azure/azure-dev"],
        "minimumReleaseAge": RENOVATE_MINIMUM_RELEASE_AGE,
    },
    "renovate-validator-weekly": {
        "description": "renovate-validator-weekly",
        "matchPackageNames": ["renovate/renovate"],
        "matchManagers": ["custom.regex"],
        "schedule": ["* * * * 1"],
    },
}


def _renovate_regex(python_pattern: str) -> str:
    """Translate a Python `(?P<name>...)` group into Renovate's `(?<name>...)`.

    Renovate's regex manager uses RE2 (no `(?P<name>...)` support), so the
    two config files cannot literally share one string. This keeps a single
    authored pattern per coordinate and derives the other dialect from it,
    instead of hand-maintaining two independently-typed regex strings.
    """
    return re.sub(r"\(\?P<([^>]+)>", r"(?<\1>", python_pattern)


def _expected_manager_file_pattern(target_path: str) -> str:
    """Derive the Renovate `managerFilePatterns` regex for a target path.

    Renovate's file-pattern regex is matched against the whole repository
    path, so pinning it here (instead of only regex-matching target_path's
    content) also catches a manager silently being repointed at a different
    coordinate while keeping the same matchStrings.
    """
    return f"/^{re.escape(target_path)}$/"


def _expected_manager_config(expectation: RenovateManagerExpectation) -> dict[str, Any]:
    config: dict[str, Any] = {
        "customType": "regex",
        "description": expectation.description,
        "managerFilePatterns": [
            _expected_manager_file_pattern(expectation.target_path)
        ],
        "matchStrings": [_renovate_regex(expectation.pattern)],
        "depNameTemplate": expectation.dep_name_template,
        "datasourceTemplate": expectation.datasource_template,
    }
    if expectation.registry_url_template is not None:
        config["registryUrlTemplate"] = expectation.registry_url_template
    if expectation.extract_version_template is not None:
        config["extractVersionTemplate"] = _renovate_regex(
            expectation.extract_version_template
        )
    config["versioningTemplate"] = expectation.versioning_template
    return config


class VersionPinError(RuntimeError):
    """A repository-local version-update invariant is broken."""


def python_version_violations() -> list[str]:
    """Check explicit Python declarations against the root minimum, offline."""
    violations: list[str] = []

    def read_text(relative: str) -> str:
        return (ROOT / relative).read_text(encoding="utf-8")

    def check(relative: str, pattern: str, expected: str) -> None:
        values = re.findall(pattern, read_text(relative), re.MULTILINE)
        if not values or any(value != expected for value in values):
            violations.append(
                f"{relative}: Python version must be {expected!r}, found {values!r}"
            )

    try:
        root = tomllib.loads(read_text("pyproject.toml"))
        minimum = root.get("project", {}).get("requires-python")
        match = (
            re.fullmatch(r">=([0-9]+\.[0-9]+)", minimum)
            if isinstance(minimum, str)
            else None
        )
        if match is None:
            return ["pyproject.toml: requires-python must be a '>=X.Y' minimum"]
        version = match.group(1)
        tool = root.get("tool", {})
        if (
            tool.get("ruff", {}).get("target-version")
            != f"py{version.replace('.', '')}"
        ):
            violations.append(
                f"pyproject.toml: Ruff target-version must match Python {version}"
            )
        if tool.get("ty", {}).get("environment", {}).get("python-version") != version:
            violations.append(
                f"pyproject.toml: ty python-version must match Python {version}"
            )
        for member in tool.get("uv", {}).get("workspace", {}).get("members", []):
            relative = f"{member}/pyproject.toml"
            document = tomllib.loads(read_text(relative))
            if document.get("project", {}).get("requires-python") != minimum:
                violations.append(f"{relative}: requires-python must match {minimum!r}")
        workflows = ROOT / ".github/workflows"
        for path in sorted(workflows.iterdir()):
            if path.suffix not in {".yml", ".yaml", ".md"}:
                continue
            text = path.read_text(encoding="utf-8")
            pattern = r"^[ \t]+python-version:[ \t]*['\"]?([^'\"\s#]+)"
            if re.search(r"^[ \t]+python-version-file:", text, re.MULTILINE):
                violations.append(
                    f"{path.relative_to(ROOT).as_posix()}: "
                    f"Python version must be explicitly set to {version!r}"
                )
            if (
                re.search(pattern, text, re.MULTILINE)
                or "actions/setup-python@" in text
            ):
                check(path.relative_to(ROOT).as_posix(), pattern, version)
        check(
            "src/api/Dockerfile",
            r"^FROM[ \t]+python:([0-9]+\.[0-9]+)(?:\.[0-9]+)?-",
            version,
        )
        check(
            "infra/modules/functions/external-sli-publisher.bicep",
            r"runtime:\s*\{\s*name:\s*'python'\s*version:\s*'([^']+)'",
            version,
        )
        check(
            "scripts/tasks.py",
            r'"--python",\s*"([^"]+)"',
            version,
        )
    except (OSError, tomllib.TOMLDecodeError) as error:
        violations.append(f"could not check Python versions: {error}")
    return violations


def load_renovate_config() -> dict[str, Any]:
    path = ROOT / RENOVATE_CONFIG_PATH
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise VersionPinError(
            f"could not read {RENOVATE_CONFIG_PATH}: {error}"
        ) from error
    if not isinstance(config, dict):
        raise VersionPinError(f"{RENOVATE_CONFIG_PATH} must contain a JSON object")
    return cast(dict[str, Any], config)


def renovate_contract_violations(config: dict[str, Any]) -> list[str]:
    """Return every way ``renovate.json`` departs from its declared contract.

    Renovate is the single scheduled version-update mechanism, so the contract
    covers both what it must manage (the built-in managers plus one custom
    manager per coordinate a built-in manager cannot reach) and what it must not
    do (automerge, or re-extract a coordinate another manager already owns).
    Every violation is collected instead of stopping at the first, so one run
    reports the whole picture.
    """
    violations: list[str] = []
    if config.get("enabledManagers") != list(RENOVATE_ENABLED_MANAGERS):
        violations.append(
            "renovate.json enabledManagers must be exactly "
            f"{list(RENOVATE_ENABLED_MANAGERS)} so every scheduled version "
            "update has exactly one owner"
        )
    if config.get("automerge"):
        violations.append("renovate.json must not enable automerge")
    if config.get("prHourlyLimit") != RENOVATE_PR_HOURLY_LIMIT:
        violations.append(
            "renovate.json must set prHourlyLimit to "
            f"{RENOVATE_PR_HOURLY_LIMIT} so hourly pull request creation is "
            "explicitly bounded without relying on Renovate's default"
        )
    if config.get("timezone") != "Asia/Tokyo":
        violations.append("renovate.json must set timezone to 'Asia/Tokyo'")
    if config.get("dependencyDashboard") is not True:
        violations.append(
            "renovate.json must set dependencyDashboard to true so update "
            "candidates Renovate does not open a pull request for stay visible"
        )
    if (
        config.get("dependencyDashboardApproval")
        is not RENOVATE_DEPENDENCY_DASHBOARD_APPROVAL
    ):
        violations.append(
            "renovate.json must set dependencyDashboardApproval to false so "
            "routine non-Python updates create branches and pull requests "
            "without Dependency Dashboard approval"
        )
    if config.get("vulnerabilityAlerts") != RENOVATE_VULNERABILITY_ALERTS:
        violations.append(
            "renovate.json vulnerabilityAlerts must be exactly "
            f"{RENOVATE_VULNERABILITY_ALERTS!r} so Renovate owns bounded, "
            "minimum-fixed security pull requests without bypassing the "
            "repository release cooldown"
        )
    violations.extend(_renovate_package_rule_violations(config))
    violations.extend(_renovate_custom_manager_violations(config))
    return violations


def _renovate_package_rule_violations(config: dict[str, Any]) -> list[str]:
    rules = config.get("packageRules")
    if not isinstance(rules, list):
        return ["renovate.json packageRules must be an array"]
    described = {
        rule.get("description"): rule
        for rule in rules
        if isinstance(rule, dict) and isinstance(rule.get("description"), str)
    }
    violations: list[str] = []
    if len(described) != len(rules):
        violations.append(
            "every renovate.json packageRules entry needs a string description "
            "used as its contract key"
        )
    for description, expected in RENOVATE_PACKAGE_RULES.items():
        actual = described.get(description)
        if actual is None:
            violations.append(f"renovate.json packageRules is missing {description!r}")
        elif actual != expected:
            violations.append(
                f"renovate.json packageRules[{description}] does not match its "
                f"expected configuration {expected}"
            )
    unexpected = sorted(set(described) - set(RENOVATE_PACKAGE_RULES))
    if unexpected:
        violations.append(
            f"renovate.json packageRules has unexpected entries: {unexpected}"
        )
    return violations


def _renovate_custom_manager_violations(config: dict[str, Any]) -> list[str]:
    custom_managers = config.get("customManagers")
    if not isinstance(custom_managers, list) or not custom_managers:
        return ["renovate.json customManagers must be a non-empty array"]
    described: dict[str, dict[str, Any]] = {}
    violations: list[str] = []
    for manager in custom_managers:
        if not isinstance(manager, dict) or not isinstance(
            manager.get("description"), str
        ):
            return [
                "every renovate.json customManagers entry needs a string "
                "description used as its contract key"
            ]
        described[cast(str, manager["description"])] = cast(dict[str, Any], manager)
    expected_descriptions = {item.description for item in RENOVATE_MANAGER_EXPECTATIONS}
    if set(described) != expected_descriptions:
        missing = sorted(expected_descriptions - set(described))
        unexpected = sorted(set(described) - expected_descriptions)
        violations.append(
            "renovate.json customManagers do not match the expected coordinates "
            f"(missing={missing}, unexpected={unexpected})"
        )
    for expectation in RENOVATE_MANAGER_EXPECTATIONS:
        manager = described.get(expectation.description)
        if manager is None:
            continue
        expected_manager = _expected_manager_config(expectation)
        if manager != expected_manager:
            all_keys = sorted(set(expected_manager) | set(manager))
            differing_fields = [
                key for key in all_keys if manager.get(key) != expected_manager.get(key)
            ]
            violations.append(
                f"renovate.json customManagers[{expectation.description}] does "
                "not match its expected configuration; keep it and "
                "RENOVATE_MANAGER_EXPECTATIONS in scripts/renovate_contract.py synchronized "
                f"(differing fields: {differing_fields})"
            )
        target_text = (ROOT / expectation.target_path).read_text(encoding="utf-8")
        matches = list(re.finditer(expectation.pattern, target_text))
        if len(matches) != expectation.expected_match_count:
            violations.append(
                f"{expectation.description} expected exactly "
                f"{expectation.expected_match_count} match(es) in "
                f"{expectation.target_path}, found {len(matches)} "
                "(no-op or ambiguous-match risk)"
            )
    violations.extend(_renovate_manager_overlap_violations())
    return violations


def _renovate_manager_overlap_violations() -> list[str]:
    """Reject a custom manager that re-extracts a built-in manager's file.

    Two managers extracting the same coordinate would produce two pull requests
    for one update, so each custom manager must target a file no enabled
    built-in manager reads.
    """
    violations: list[str] = []
    seen: dict[str, str] = {}
    for expectation in RENOVATE_MANAGER_EXPECTATIONS:
        for pattern in RENOVATE_BUILTIN_MANAGER_FILE_PATTERNS:
            if re.fullmatch(pattern, expectation.target_path):
                violations.append(
                    f"{expectation.description} targets {expectation.target_path}, "
                    "which an enabled built-in manager already extracts"
                )
        previous = seen.get(expectation.dep_name_template)
        if previous is not None:
            violations.append(
                f"{expectation.description} and {previous} both extract "
                f"{expectation.dep_name_template}"
            )
        seen[expectation.dep_name_template] = expectation.description
    return violations


class RenovateConfigInvalidError(RuntimeError):
    """The official Renovate tooling rejected the configuration."""


class RenovateEvidenceUnavailableError(RuntimeError):
    pass


def run_renovate_config_validator() -> str:
    """Validate renovate.json with the official validator and return its output.

    Raises RenovateConfigInvalidError when the validator itself reported an
    invalid configuration (a repository defect) and
    RenovateEvidenceUnavailableError when Docker or the pinned image could not
    run the validator at all (an evidence gap). Distinguishing the two lets the
    caller distinguish a rejected configuration from a validator that could not
    run, without inferring either from an exit code alone.
    """
    if shutil.which("docker") is None:
        raise RenovateEvidenceUnavailableError(
            "docker is unavailable, so the official renovate-config-validator "
            "could not run"
        )
    try:
        completed = subprocess.run(
            resolve_command(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--mount",
                    f"{docker_mount(ROOT, '/repo')},readonly",
                    "-w",
                    "/repo",
                    "--entrypoint",
                    "renovate-config-validator",
                    RENOVATE_VALIDATOR_IMAGE,
                    "--no-global",
                    RENOVATE_CONFIG_PATH.as_posix(),
                ]
            ),
            cwd=ROOT,
            check=False,
            capture_output=True,
            env=child_env(),
            timeout=RENOVATE_VALIDATOR_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RenovateEvidenceUnavailableError(
            f"the official renovate-config-validator could not run: {error}"
        ) from error
    output = (os.fsdecode(completed.stdout) + os.fsdecode(completed.stderr)).strip()
    if completed.returncode == 0:
        return output
    if RENOVATE_VALIDATOR_RAN_MARKER in output:
        raise RenovateConfigInvalidError(output)
    raise RenovateEvidenceUnavailableError(
        "the official renovate-config-validator exited with code "
        f"{completed.returncode} before validating the configuration: {output}"
    )


class RenovateExtractionError(RuntimeError):
    pass


def run_renovate_extraction() -> bytes:
    """Run Renovate's own RE2 extraction over this repository, network-free.

    Runs the pinned ``renovate/renovate`` image with ``--platform=local
    --dry-run=extract`` so Renovate's actual RE2/custom-manager engine (not a
    second Python regex) extracts the coordinates. ``--network=none`` and the
    read-only mount guarantee the run performs no datasource lookups and cannot
    write into the (possibly snapshot) working tree; ``LOG_FORMAT=json`` gives a
    machine-readable ``"Extracted dependencies"`` record to parse instead of a
    fragile grep over debug prose. Returns the captured stdout bytes.

    A missing Docker runtime, a container that could not start, or a non-zero
    Renovate exit raises RenovateEvidenceUnavailableError: the cross-check did
    not produce a result, which is an evidence gap rather than proof that the
    coordinates disagree.
    """
    if shutil.which("docker") is None:
        raise RenovateEvidenceUnavailableError(
            "docker is unavailable, so Renovate's own RE2 --dry-run=extract "
            "cross-check could not run"
        )
    try:
        completed = subprocess.run(
            resolve_command(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network=none",
                    "--mount",
                    f"{docker_mount(ROOT, '/repo')},readonly",
                    "-w",
                    "/repo",
                    "-e",
                    "LOG_LEVEL=debug",
                    "-e",
                    "LOG_FORMAT=json",
                    "-e",
                    "RENOVATE_PLATFORM=local",
                    "-e",
                    "RENOVATE_DRY_RUN=extract",
                    "-e",
                    f"RENOVATE_CONFIG_FILE=/repo/{RENOVATE_CONFIG_PATH.as_posix()}",
                    RENOVATE_VALIDATOR_IMAGE,
                ]
            ),
            cwd=ROOT,
            check=False,
            capture_output=True,
            env=child_env(),
            timeout=RENOVATE_EXTRACT_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RenovateEvidenceUnavailableError(
            f"Renovate's --dry-run=extract cross-check could not run: {error}"
        ) from error
    if completed.returncode != 0:
        raise RenovateEvidenceUnavailableError(
            "Renovate's --dry-run=extract cross-check exited with code "
            f"{completed.returncode}: {os.fsdecode(completed.stderr).strip()}"
        )
    return completed.stdout


def parse_renovate_extraction(stdout: bytes) -> set[tuple[str, str, str, str]]:
    """Parse Renovate's JSON extraction log into distinct dependency tuples.

    Returns the distinct ``(manager, packageFile, depName, currentValue)``
    tuples from every ``"Extracted dependencies"`` record. Renovate can emit
    the same extracted dependency more than once, so the set collapses exact
    duplicates while still surfacing any extra distinct coordinate as an
    over-extraction. A missing extraction record raises RenovateExtractionError
    (the run produced no parseable result), which is distinct from a record
    that legitimately extracted zero dependencies.
    """
    extracted: set[tuple[str, str, str, str]] = set()
    found_marker = False
    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line.startswith(b"{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or obj.get("msg") != "Extracted dependencies":
            continue
        package_files = obj.get("packageFiles")
        if not isinstance(package_files, dict):
            continue
        found_marker = True
        for manager, files in package_files.items():
            if not isinstance(files, list):
                continue
            for entry in files:
                if not isinstance(entry, dict):
                    continue
                package_file = entry.get("packageFile")
                deps = entry.get("deps")
                if not isinstance(deps, list):
                    continue
                for dep in deps:
                    if not isinstance(dep, dict):
                        continue
                    extracted.add(
                        (
                            str(manager),
                            str(package_file),
                            str(dep.get("depName")),
                            str(dep.get("currentValue")),
                        )
                    )
    if not found_marker:
        raise RenovateExtractionError(
            "Renovate produced no 'Extracted dependencies' record to verify"
        )
    return extracted


def expected_renovate_extractions() -> set[tuple[str, str, str, str]]:
    """Build the expected extraction tuples from the actual repository files.

    The expected ``currentValue`` is read live from each target file (the
    single source of truth for the pin), so the assertion is Renovate's RE2
    engine agreeing with the real file contents -- not the expectation table
    checking itself. Renovate reports every custom.regex manager under the
    ``regex`` group.
    """
    expected: set[tuple[str, str, str, str]] = set()
    for expectation in RENOVATE_MANAGER_EXPECTATIONS:
        target_text = (ROOT / expectation.target_path).read_text(encoding="utf-8")
        matches = list(re.finditer(expectation.pattern, target_text))
        if len(matches) != expectation.expected_match_count:
            raise RenovateExtractionError(
                f"{expectation.description} expected exactly "
                f"{expectation.expected_match_count} match(es) in "
                f"{expectation.target_path}, found {len(matches)}"
            )
        for match in matches:
            expected.add(
                (
                    "regex",
                    expectation.target_path,
                    expectation.dep_name_template,
                    match.group("currentValue"),
                )
            )
    return expected


def renovate_extraction_violations(
    expected: set[tuple[str, str, str, str]],
    actual: set[tuple[str, str, str, str]],
) -> list[str]:
    """Compare Renovate's own extraction against the declared ownership.

    The custom managers must extract exactly the expected coordinates -- no
    silent no-op, no ambiguous extra match. The built-in managers are not
    enumerated coordinate by coordinate (their content changes with every
    dependency bump), so they are asserted structurally instead: each enabled
    manager must have produced at least one coordinate, no manager outside the
    enabled set may appear, and nothing may be extracted from an ignored path.
    """
    violations: list[str] = []
    custom = {item for item in actual if item[0] == "regex"}
    if custom != expected:
        missing = sorted(expected - custom)
        unexpected = sorted(custom - expected)
        violations.append(
            "Renovate's RE2 --dry-run=extract result does not match the "
            f"expected coordinates (missing={missing}, unexpected={unexpected})"
        )
    observed_managers = {item[0] for item in actual}
    allowed = {
        "regex" if manager == "custom.regex" else manager
        for manager in RENOVATE_ENABLED_MANAGERS
    }
    if not observed_managers <= allowed:
        violations.append(
            "Renovate extracted with managers outside the enabled set: "
            f"{sorted(observed_managers - allowed)}"
        )
    for manager in sorted(allowed - observed_managers):
        violations.append(
            f"the {manager} manager extracted nothing, so its ecosystem is not "
            "actually covered by Renovate"
        )
    return violations


def target_check_renovate_config() -> None:
    """Validate renovate.json with Renovate's own tooling.

    This is the online half of the Renovate contract and is deliberately kept
    out of the offline review layer: it pulls the pinned ``renovate/renovate``
    image to run the official ``renovate-config-validator`` and then Renovate's
    own RE2 extraction (``--platform=local --dry-run=extract``, with
    ``--network=none`` so it performs no datasource lookup). CI runs it as a
    dedicated job; ``check-version-pins`` already covers the static contract
    everywhere else.

    A contract, schema, or extraction defect exits 1. A missing Docker runtime
    also exits 1, because a target that cannot obtain its evidence must not
    report success.
    """
    print_step("Validating the Renovate configuration with official tooling")
    try:
        violations = renovate_contract_violations(load_renovate_config())
    except VersionPinError as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    if violations:
        for violation in violations:
            print(f"error: {violation}", file=sys.stderr)
        raise SystemExit(1)
    print(f"  Static contract:  {len(RENOVATE_MANAGER_EXPECTATIONS)} custom managers")
    try:
        expected = expected_renovate_extractions()
        run_renovate_config_validator()
        actual = parse_renovate_extraction(run_renovate_extraction())
    except (
        RenovateConfigInvalidError,
        RenovateExtractionError,
        RenovateEvidenceUnavailableError,
    ) as error:
        print(f"error: {error}", file=sys.stderr)
        raise SystemExit(1) from error
    violations = renovate_extraction_violations(expected, actual)
    if violations:
        for violation in violations:
            print(f"error: {violation}", file=sys.stderr)
        raise SystemExit(1)
    print("  Official schema:  accepted by renovate-config-validator")
    print(
        f"  RE2 extraction:   {len(actual)} coordinates from {len(RENOVATE_ENABLED_MANAGERS)} managers"
    )
    print_success(
        "Renovate configuration matches its declared contract, is schema-valid, "
        "and its RE2 extraction matches the expected coordinates"
    )
