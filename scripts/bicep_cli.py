"""Resolve the standalone Bicep CLI pinned in ci.yml.

build-bicep installs this CLI and the post-edit hook reuses it, so both read
the version, install path and runtime environment from this module.
"""

from __future__ import annotations

import platform
import re
from pathlib import Path

BICEP_CI_WORKFLOW = Path(".github") / "workflows" / "ci.yml"
BICEP_TOOL_DIRECTORY = Path(".tools") / "bicep"
_BICEP_VERSION_PATTERN = re.compile(
    r"^[ \t]*BICEP_VERSION=v(?P<value>[0-9]+\.[0-9]+\.[0-9]+)[ \t]*\r?$",
    re.MULTILINE,
)


class BicepCliUnavailableError(RuntimeError):
    pass


def pinned_bicep_version(root: Path) -> str:
    try:
        text = (root / BICEP_CI_WORKFLOW).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise BicepCliUnavailableError(
            f"could not read {BICEP_CI_WORKFLOW.as_posix()}: {error}"
        ) from error
    matches = list(_BICEP_VERSION_PATTERN.finditer(text))
    if len(matches) != 1:
        raise BicepCliUnavailableError(
            f"expected exactly one BICEP_VERSION= in {BICEP_CI_WORKFLOW.as_posix()}, "
            f"found {len(matches)}"
        )
    return matches[0].group("value")


def bicep_executable(root: Path, version: str) -> Path:
    name = "bicep.exe" if platform.system() == "Windows" else "bicep"
    return root / BICEP_TOOL_DIRECTORY / version / name


def bicep_runtime_env(executable: Path) -> dict[str, str]:
    # The single-file Bicep CLI extracts its runtime under HOME by default,
    # which a sandboxed agent shell cannot write.
    return {"DOTNET_BUNDLE_EXTRACT_BASE_DIR": str(executable.parent / "extract")}
