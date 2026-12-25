#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.14"
# dependencies = []
# ///
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Any

OPT_IN_STACK_FLAGS: tuple[tuple[str, str], ...] = (
    ("enableSreAgent", "AZURE_SRE_AGENT_ENABLED"),
    (
        "enableSreAgentAzureMonitorIncidentIntegration",
        "AZURE_SRE_AGENT_AZURE_MONITOR_INCIDENTS_ENABLED",
    ),
)
ALLOW_FEATURE_DISABLE_ENV = "AKS_CHAOS_LAB_ALLOW_STACK_FEATURE_DISABLE"


def parse_bool_env(name: str, *, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or not value.strip():
        return default
    normalized = value.strip().lower()
    if normalized in {"true", "1", "t"}:
        return True
    if normalized in {"false", "0", "f"}:
        return False
    raise RuntimeError(f"{name} must be true or false")


def enabled() -> bool:
    for name in (
        "AZD_ALPHA_ENABLE_DEPLOYMENT.STACKS",
        "AZD_ALPHA_ENABLE_DEPLOYMENT_STACKS",
    ):
        value = os.environ.get(name)
        if value is not None:
            return parse_bool_env(name)
    executable = shutil.which("azd")
    if not executable:
        raise RuntimeError("azd is required")
    result = subprocess.run(
        [executable, "config", "show"], capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise RuntimeError(f"azd config show failed: {result.stderr.strip()}")
    try:
        config: Any = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError("azd config show returned invalid JSON") from error
    if not isinstance(config, dict) or not isinstance(config.get("alpha", {}), dict):
        raise RuntimeError("invalid azd alpha configuration")
    alpha = config.get("alpha", {})
    return alpha.get("all") == "on" or (
        isinstance(alpha.get("deployment"), dict)
        and alpha["deployment"].get("stacks") == "on"
    )


def _stack_not_found(stderr: str) -> bool:
    lowered = stderr.lower()
    return (
        "deploymentstacknotfound" in lowered
        or "resourcenotfound" in lowered
        or "could not be found" in lowered
    )


def previous_base_deployment_parameters(
    env_name: str, subscription_id: str
) -> dict[str, Any] | None:
    az_executable = shutil.which("az")
    if not az_executable:
        return None
    stack_name = f"azd-stack-{env_name}-base"
    stack_result = subprocess.run(
        [
            az_executable,
            "stack",
            "sub",
            "show",
            "--name",
            stack_name,
            "--subscription",
            subscription_id,
            "--query",
            "deploymentId",
            "--output",
            "tsv",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if stack_result.returncode:
        if _stack_not_found(stack_result.stderr):
            return None
        raise RuntimeError(
            f"failed to inspect existing stack {stack_name}: {stack_result.stderr.strip()}"
        )
    deployment_id = stack_result.stdout.strip()
    if not deployment_id:
        return None
    deployment_name = deployment_id.rsplit("/", 1)[-1]
    deployment_result = subprocess.run(
        [
            az_executable,
            "deployment",
            "sub",
            "show",
            "--name",
            deployment_name,
            "--subscription",
            subscription_id,
            "--query",
            "properties.parameters",
            "--output",
            "json",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if deployment_result.returncode:
        raise RuntimeError(
            f"failed to inspect previous deployment {deployment_name}: "
            f"{deployment_result.stderr.strip()}"
        )
    try:
        raw_params: Any = json.loads(deployment_result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(
            f"invalid JSON returned for deployment {deployment_name}"
        ) from error
    if not isinstance(raw_params, dict):
        return None
    return {
        key: item.get("value")
        for key, item in raw_params.items()
        if isinstance(item, dict)
    }


def guard_opt_in_feature_downgrade() -> None:
    if parse_bool_env(ALLOW_FEATURE_DISABLE_ENV, default=False):
        return
    env_name = os.environ.get("AZURE_ENV_NAME", "").strip()
    subscription_id = os.environ.get("AZURE_SUBSCRIPTION_ID", "").strip()
    if not env_name or not subscription_id:
        return
    previous_params = previous_base_deployment_parameters(env_name, subscription_id)
    if not previous_params:
        return
    downgraded = [
        f"{env_var} ({param_name}: true -> false)"
        for param_name, env_var in OPT_IN_STACK_FLAGS
        if previous_params.get(param_name) is True
        and not parse_bool_env(env_var, default=False)
    ]
    if downgraded:
        items = ", ".join(downgraded)
        raise RuntimeError(
            f"Opt-in feature downgrade detected against existing stack azd-stack-{env_name}-base: "
            f"{items}. With Deployment Stacks (actionOnUnmanage=delete), this would delete existing resources. "
            f"Run `azd env refresh -e {env_name}` to sync .azure/{env_name}/.env from Azure, "
            f"or set {ALLOW_FEATURE_DISABLE_ENV}=true if you intentionally want to disable and delete these resources."
        )


def main() -> int:
    try:
        if not enabled():
            raise RuntimeError(
                "Deployment Stacks is disabled. Run `azd config set alpha.deployment.stacks on` "
                "or set AZD_ALPHA_ENABLE_DEPLOYMENT_STACKS=true before provisioning."
            )
        guard_opt_in_feature_downgrade()
        return 0
    except (RuntimeError, OSError) as error:
        print(f"[deployment-stacks] {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
