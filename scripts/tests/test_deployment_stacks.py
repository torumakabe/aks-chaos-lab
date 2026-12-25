from __future__ import annotations

import json
import subprocess

import pytest
from scripts import deployment_stacks


@pytest.mark.parametrize("value,expected", [("true", True), ("false", False)])
def test_alpha_environment_overrides_config(
    monkeypatch: pytest.MonkeyPatch, value: str, expected: bool
) -> None:
    monkeypatch.delenv("AZD_ALPHA_ENABLE_DEPLOYMENT.STACKS", raising=False)
    monkeypatch.setenv("AZD_ALPHA_ENABLE_DEPLOYMENT_STACKS", value)
    monkeypatch.setattr(deployment_stacks.shutil, "which", lambda _: None)
    assert deployment_stacks.enabled() is expected


@pytest.mark.parametrize(
    "alpha,expected",
    [({}, False), ({"deployment": {"stacks": "on"}}, True), ({"all": "on"}, True)],
)
def test_alpha_config(
    monkeypatch: pytest.MonkeyPatch, alpha: dict[str, object], expected: bool
) -> None:
    for name in (
        "AZD_ALPHA_ENABLE_DEPLOYMENT.STACKS",
        "AZD_ALPHA_ENABLE_DEPLOYMENT_STACKS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(deployment_stacks.shutil, "which", lambda _: "azd")
    monkeypatch.setattr(
        deployment_stacks.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args, 0, json.dumps({"alpha": alpha}), ""
        ),
    )
    assert deployment_stacks.enabled() is expected


def test_disabled_guard_fails_without_changing_configuration(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(deployment_stacks, "enabled", lambda: False)
    assert deployment_stacks.main() == 1
    assert "azd config set alpha.deployment.stacks on" in capsys.readouterr().err


def test_opt_in_feature_downgrade_guard_blocks_missing_env_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(deployment_stacks, "enabled", lambda: True)
    monkeypatch.setenv("AZURE_ENV_NAME", "eval")
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.delenv("AZURE_SRE_AGENT_ENABLED", raising=False)
    monkeypatch.delenv("AZURE_SRE_AGENT_AZURE_MONITOR_INCIDENTS_ENABLED", raising=False)
    monkeypatch.delenv(deployment_stacks.ALLOW_FEATURE_DISABLE_ENV, raising=False)
    monkeypatch.setattr(
        deployment_stacks,
        "previous_base_deployment_parameters",
        lambda _env, _sub: {
            "enableSreAgent": True,
            "enableSreAgentAzureMonitorIncidentIntegration": True,
        },
    )

    assert deployment_stacks.main() == 1
    err = capsys.readouterr().err
    assert "AZURE_SRE_AGENT_ENABLED" in err
    assert "azd env refresh -e eval" in err
    assert deployment_stacks.ALLOW_FEATURE_DISABLE_ENV in err


def test_opt_in_feature_downgrade_guard_passes_when_matching_or_explicitly_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(deployment_stacks, "enabled", lambda: True)
    monkeypatch.setenv("AZURE_ENV_NAME", "eval")
    monkeypatch.setenv("AZURE_SUBSCRIPTION_ID", "00000000-0000-0000-0000-000000000000")
    monkeypatch.setattr(
        deployment_stacks,
        "previous_base_deployment_parameters",
        lambda _env, _sub: {
            "enableSreAgent": True,
            "enableSreAgentAzureMonitorIncidentIntegration": False,
        },
    )

    monkeypatch.setenv("AZURE_SRE_AGENT_ENABLED", "true")
    monkeypatch.delenv(deployment_stacks.ALLOW_FEATURE_DISABLE_ENV, raising=False)
    assert deployment_stacks.main() == 0

    monkeypatch.setenv("AZURE_SRE_AGENT_ENABLED", "false")
    monkeypatch.setenv(deployment_stacks.ALLOW_FEATURE_DISABLE_ENV, "true")
    assert deployment_stacks.main() == 0


def test_previous_base_deployment_parameters_returns_none_when_stack_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(deployment_stacks.shutil, "which", lambda _: "az")
    monkeypatch.setattr(
        deployment_stacks.subprocess,
        "run",
        lambda *args, **kwargs: subprocess.CompletedProcess(
            args,
            3,
            "",
            "(DeploymentStackNotFound) The deployment stack 'azd-stack-new-base' could not be found.",
        ),
    )

    assert (
        deployment_stacks.previous_base_deployment_parameters(
            "new", "00000000-0000-0000-0000-000000000000"
        )
        is None
    )
