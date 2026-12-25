from __future__ import annotations

import codecs
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, TextIO, cast

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from aks_connection import WindowsProcessJob  # noqa: E402
from task_runtime import (  # noqa: E402
    ROOT,
    child_env,
    print_step,
    print_success,
    require_unsandboxed_docker_socket,
    resolve_command,
)

REVIEW_CHECK_TIMEOUT_SECONDS = 300
REVIEW_TOOL_PREFLIGHT_TIMEOUT_SECONDS = 10
REVIEW_RESULTS_SCHEMA_VERSION = 2
REVIEW_LOG_TAIL_BYTES = 64 * 1024
REVIEW_LOG_STREAM_CHUNK_BYTES = 64 * 1024
REVIEW_TOOL_VERSION_COMMANDS: dict[str, tuple[str, ...]] = {
    "uv": ("uv", "--version"),
    "git": ("git", "--version"),
    "docker": ("docker", "--version"),
    "az": ("az", "version"),
    "gh": ("gh", "--version"),
    "helm": ("helm", "version", "--short"),
    "lefthook": ("lefthook", "version"),
}


@dataclass(frozen=True)
class ReviewCheck:
    name: str
    target_name: str
    required_tools: tuple[str, ...]
    timeout_seconds: int = REVIEW_CHECK_TIMEOUT_SECONDS
    target_arguments: tuple[str, ...] = ()


@dataclass(frozen=True)
class ReviewResult:
    name: str
    execution: str
    detail: str
    reason_code: str
    returncode: int | None = None
    stdout_tail: str = ""
    stderr_tail: str = ""

    def __post_init__(self) -> None:
        if self.execution not in REVIEW_EXECUTIONS:
            raise ValueError(f"unknown review execution: {self.execution}")
        if (self.execution == "exited") != (self.returncode is not None):
            raise ValueError("only exited executions must have a returncode")
        if not self.reason_code:
            raise ValueError("review result reason_code must not be empty")


REVIEW_EXECUTIONS = frozenset({"exited", "not-started", "timed-out"})
REVIEW_REASON_PROCESS_EXITED = "process-exited"
REVIEW_REASON_TOOL_PREFLIGHT_FAILED = "tool-preflight-failed"
REVIEW_REASON_CHECK_TIMEOUT = "check-timeout"
REVIEW_REASON_CHECK_START_FAILED = "check-start-failed"


# The fast review is offline by contract. Every check here reaches its verdict
# from repository content alone, so it never queries a release API, a registry,
# or the Docker daemon, and it never re-discovers an update candidate that the
# update automation owns. Detecting newer versions belongs to Renovate or an
# explicit maintenance operation; fast verifies only the repository invariants
# those update procedures depend on.
FAST_REVIEW_CHECKS = (
    ReviewCheck("repo-health", "check-repo-health", ("git",)),
    ReviewCheck("uv-version", "check-uv-version", ("uv",)),
    ReviewCheck("public-lock", "check-public-lock", ()),
    ReviewCheck(
        "publisher-requirements",
        "check-publisher-requirements",
        (),
    ),
    ReviewCheck("version-pins", "check-version-pins", ()),
)

# The full review adds deterministic checks that need optional local tools. It
# runs in a caller-provided worktree and never repeats a fast check.
FULL_REVIEW_CHECKS = (
    ReviewCheck(
        "qa-app",
        "qa-app",
        ("git", "uv"),
        target_arguments=("--skip-publisher-requirements",),
    ),
    ReviewCheck("qa-scripts", "qa-scripts", ("git", "uv")),
    ReviewCheck("test-hooks", "test-hooks", ("git", "uv", "lefthook")),
    ReviewCheck("build-bicep", "build-bicep", ("git",)),
    ReviewCheck("lint-k8s", "lint-k8s", ("git", "docker")),
    ReviewCheck(
        "validate-helm-values",
        "validate-helm-values",
        ("helm",),
    ),
    ReviewCheck("lint-workflows", "lint-workflows", ("git", "docker")),
)


def print_review_result(result: ReviewResult) -> None:
    stream = sys.stdout if result.returncode == 0 else sys.stderr
    print(
        f"[{result.execution}] ({result.reason_code}) {result.name}: {result.detail}",
        file=stream,
    )


def review_log_text(output: str | bytes | None) -> str:
    if isinstance(output, bytes):
        return output.decode(errors="replace")
    return output or ""


def review_process_result(
    check: ReviewCheck, completed: subprocess.CompletedProcess[bytes]
) -> ReviewResult:
    return ReviewResult(
        check.name,
        "exited",
        f"process exited with code {completed.returncode}",
        REVIEW_REASON_PROCESS_EXITED,
        returncode=completed.returncode,
        stdout_tail=review_log_text(completed.stdout),
        stderr_tail=review_log_text(completed.stderr),
    )


def probe_review_tool(tool: str) -> str | None:
    if shutil.which(tool) is None:
        return f"{tool} was not found"
    command = REVIEW_TOOL_VERSION_COMMANDS.get(tool)
    if command is None:
        return f"{tool} has no configured non-interactive version probe"
    try:
        completed = run_review_command(
            command,
            cwd=ROOT,
            env={},
            timeout=REVIEW_TOOL_PREFLIGHT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        return f"{' '.join(command)} timed out during preflight"
    except OSError as error:
        return f"{tool} could not be started during preflight: {error}"
    if completed.returncode != 0:
        return (
            f"{' '.join(command)} exited with code {completed.returncode} "
            "during preflight"
        )
    return None


def classify_review_tools(
    checks: Sequence[ReviewCheck],
) -> tuple[list[ReviewCheck], list[ReviewResult]]:
    runnable: list[ReviewCheck] = []
    results: list[ReviewResult] = []
    probe_failures: dict[str, str | None] = {}
    for check in checks:
        unavailable: list[str] = []
        for tool in check.required_tools:
            if tool not in probe_failures:
                probe_failures[tool] = probe_review_tool(tool)
            failure = probe_failures[tool]
            if failure is not None:
                unavailable.append(failure)
        if unavailable:
            result = ReviewResult(
                check.name,
                "not-started",
                "required tool preflight failed: " + "; ".join(unavailable),
                REVIEW_REASON_TOOL_PREFLIGHT_FAILED,
            )
            print_review_result(result)
            results.append(result)
            continue
        runnable.append(check)
    return runnable, results


def run_fast_review_checks() -> list[ReviewResult]:
    """Run each offline target once and retain its execution evidence."""
    runnable, results = classify_review_tools(FAST_REVIEW_CHECKS)
    for check in runnable:
        arguments = [
            sys.executable,
            str(ROOT / "scripts" / "tasks.py"),
            check.target_name,
        ]
        try:
            completed = run_review_command(
                arguments,
                cwd=ROOT,
                env={},
                timeout=check.timeout_seconds,
            )
        except subprocess.TimeoutExpired as error:
            result = ReviewResult(
                check.name,
                "timed-out",
                f"check exceeded the {check.timeout_seconds}-second limit",
                REVIEW_REASON_CHECK_TIMEOUT,
                stdout_tail=review_log_text(error.output),
                stderr_tail=review_log_text(error.stderr),
            )
        except OSError as error:
            result = ReviewResult(
                check.name,
                "not-started",
                f"check could not be started: {error}",
                REVIEW_REASON_CHECK_START_FAILED,
            )
        else:
            result = review_process_result(check, completed)
        print_review_result(result)
        results.append(result)
    return results


def review_results_document(
    mode: str, results: Sequence[ReviewResult]
) -> dict[str, Any]:
    """Record target execution, not repository assessment or review completion."""
    return {
        "schema_version": REVIEW_RESULTS_SCHEMA_VERSION,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "mode": mode,
        "command_exit_code": review_command_exit_code(results),
        "execution_summary": {
            "total": len(results),
            "exited_zero": sum(result.returncode == 0 for result in results),
            "exited_nonzero": sum(
                result.returncode is not None and result.returncode != 0
                for result in results
            ),
            "not_started": sum(result.execution == "not-started" for result in results),
            "timed_out": sum(result.execution == "timed-out" for result in results),
        },
        "checks": [
            {
                "name": result.name,
                "execution": result.execution,
                "returncode": result.returncode,
                "reason_code": result.reason_code,
                "detail": result.detail,
                "stdout_tail": result.stdout_tail,
                "stderr_tail": result.stderr_tail,
            }
            for result in results
        ],
    }


def write_review_results(
    mode: str, results: Sequence[ReviewResult], output: Path | None
) -> None:
    if output is None:
        return
    document = review_results_document(mode, results)
    output.write_text(
        json.dumps(document, ensure_ascii=True, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def finish_review(results: Sequence[ReviewResult], success_message: str) -> None:
    exit_code = review_command_exit_code(results)
    if exit_code:
        raise SystemExit(exit_code)
    if not results or any(result.returncode != 0 for result in results):
        print("Review target execution finished; see execution records for limitations")
        return
    print_success(success_message)


def stop_review_process_tree(
    process: subprocess.Popen[bytes],
    job: WindowsProcessJob | None = None,
) -> None:
    if job is not None:
        job.terminate()
    elif os.name != "nt":
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
    if process.poll() is None:
        with suppress(OSError):
            process.kill()
    process.wait()


def run_review_command(
    args: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[bytes]:
    with (
        tempfile.TemporaryFile() as stdout_log,
        tempfile.TemporaryFile() as stderr_log,
    ):
        stdout_file = cast(BinaryIO, stdout_log)
        stderr_file = cast(BinaryIO, stderr_log)
        command = resolve_command(args)
        job = WindowsProcessJob() if os.name == "nt" else None
        if job is not None:
            command = [
                sys.executable,
                "-c",
                "import subprocess,sys; "
                "sys.stdin.buffer.read(1) == b'\\n' or sys.exit(125); "
                "sys.exit(subprocess.call(sys.argv[1:], stdin=subprocess.DEVNULL))",
                *command,
            ]
        process: subprocess.Popen[bytes] | None = None
        timed_out = False
        try:
            process = subprocess.Popen(
                command,
                cwd=cwd,
                env=child_env(env),
                stdin=subprocess.PIPE if job is not None else subprocess.DEVNULL,
                stdout=stdout_file,
                stderr=stderr_file,
                start_new_session=job is None,
            )
            if job is not None:
                job.assign(process.pid)
                if process.stdin is not None:
                    with suppress(OSError):
                        process.stdin.write(b"\n")
                        process.stdin.close()
            try:
                return_code = process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                stop_review_process_tree(process, job)
                timed_out = True
                return_code = process.returncode
            except KeyboardInterrupt:
                stop_review_process_tree(process, job)
                raise
        except Exception:
            if process is not None:
                stop_review_process_tree(process, job)
            raise
        finally:
            if job is not None:
                job.close()

        stdout_tail = read_review_log_tail(stdout_file)
        stderr_tail = read_review_log_tail(stderr_file)
        stream_review_log(stdout_file, sys.stdout)
        stream_review_log(stderr_file, sys.stderr)

    if timed_out:
        raise subprocess.TimeoutExpired(
            args,
            timeout,
            output=stdout_tail,
            stderr=stderr_tail,
        )
    return subprocess.CompletedProcess(
        args,
        return_code,
        stdout=stdout_tail,
        stderr=stderr_tail,
    )


def read_review_log_tail(
    log: BinaryIO,
    limit: int = REVIEW_LOG_TAIL_BYTES,
) -> bytes:
    log.flush()
    size = log.seek(0, os.SEEK_END)
    log.seek(max(0, size - limit))
    return log.read(limit)


def stream_review_log(log: BinaryIO, stream: TextIO) -> None:
    log.seek(0)
    decoder = codecs.getincrementaldecoder(stream.encoding or "utf-8")(errors="replace")
    while chunk := log.read(REVIEW_LOG_STREAM_CHUNK_BYTES):
        stream.write(decoder.decode(chunk))
    stream.write(decoder.decode(b"", final=True))
    stream.flush()


REVIEW_REPOSITORY_FAILURE_PATTERNS = (
    r"\bassertionerror\b",
    r"(?m)^e\s+assert\b",
    r"(?m)^failed\s+.+::",
    r"short test summary info",
    r"\bsyntaxerror\b",
    r"\binvalid syntax\b",
    r"\bwould reformat\b",
    r"\bfound \d+ errors?\b",
    r"\berror bcp\d{3}\b",
    r"generated artifacts changed",
    r"lock(?:file| file|\.yml).*(?:changed|out of date)",
)

REVIEW_ENVIRONMENT_FAILURE_PATTERNS = (
    (
        "Docker daemon is unavailable",
        (
            r"cannot connect to the docker daemon",
            r"is the docker daemon running",
            r"error during connect:.*(?:docker_engine|docker daemon)",
            r"open //\./pipe/docker_engine",
        ),
    ),
    (
        "container image pull failed",
        (
            r"failed to pull image",
            r"image pull (?:failed|error)",
            r"error pulling image",
        ),
    ),
    (
        "DNS resolution failed",
        (
            r"temporary failure in name resolution",
            r"could not resolve host",
            r"name or service not known",
            r"\bno such host\b",
            r"getaddrinfo (?:failed|error)",
            r"dial tcp: lookup .+?:",
        ),
    ),
    (
        "TLS or certificate validation failed",
        (
            r"certificate verify failed",
            r"ssl certificate problem",
            r"unable to get local issuer certificate",
            r"\bx509: certificate",
            r"tls handshake (?:timeout|error|failed)",
        ),
    ),
    (
        "package index is unreachable",
        (
            r"(?:package|python) index.*(?:unreachable|unavailable|timed out)",
            r"failed to (?:fetch|query).*(?:package|python) index",
            r"failed to fetch.*(?:pypi|simple/)",
        ),
    ),
    (
        "network connection timed out or was refused",
        (
            r"\bconnection (?:timed out|timeout|refused)\b",
            r"\bconnect(?:ion)? timeout\b",
            r"\betimedout\b",
            r"\beconnrefused\b",
        ),
    ),
    (
        "Azure CLI could not acquire Bicep",
        (
            r"(?:failed|unable) to (?:download|install|retrieve).*\bbicep\b",
            r"error while (?:downloading|installing|retrieving).*\bbicep\b",
            r"\bbicep\b.*(?:download|install|retrieval) failed",
        ),
    ),
    (
        "Helm chart repository is unreachable",
        (
            r"failed to fetch .+chaos-mesh",
            r"looks like .+ is not a valid chart repository",
            r"could not download .+chaos-mesh",
        ),
    ),
    (
        "review subprocess exceeded its execution limit",
        (r"exceeded the \d+-second (?:isolation )?limit",),
    ),
)


def review_command_exit_code(results: Sequence[ReviewResult]) -> int:
    """Preserve the command's exit policy without assigning assessment results."""
    for result in results:
        if result.returncode is None or result.returncode == 0:
            continue
        log_tail = (result.stdout_tail + "\n" + result.stderr_tail).lower()
        repository_diagnostic = any(
            re.search(pattern, log_tail)
            for pattern in REVIEW_REPOSITORY_FAILURE_PATTERNS
        )
        environment_diagnostic = any(
            re.search(pattern, log_tail)
            for _reason, patterns in REVIEW_ENVIRONMENT_FAILURE_PATTERNS
            for pattern in patterns
        )
        if repository_diagnostic or not environment_diagnostic:
            return 1
    return 0


def target_review_repo_fast(
    results_json: Path | None = None,
) -> None:
    print_step("Running fast repository review")
    results = run_fast_review_checks()
    write_review_results("fast", results, results_json)
    finish_review(
        results,
        "Fast review targets exited with code 0",
    )


def run_review_checks(checks: Sequence[ReviewCheck]) -> list[ReviewResult]:
    """Run review targets in the current dedicated worktree."""
    runnable, results = classify_review_tools(checks)
    for check in runnable:
        try:
            completed = run_review_command(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "tasks.py"),
                    check.target_name,
                    *check.target_arguments,
                ],
                cwd=ROOT,
                env={},
                timeout=check.timeout_seconds,
            )
        except subprocess.TimeoutExpired as error:
            result = ReviewResult(
                check.name,
                "timed-out",
                f"check exceeded the {check.timeout_seconds}-second limit",
                REVIEW_REASON_CHECK_TIMEOUT,
                stdout_tail=review_log_text(error.output),
                stderr_tail=review_log_text(error.stderr),
            )
        except OSError as error:
            result = ReviewResult(
                check.name,
                "not-started",
                f"check could not be started: {error}",
                REVIEW_REASON_CHECK_START_FAILED,
            )
        else:
            result = review_process_result(check, completed)
        print_review_result(result)
        results.append(result)
    return results


def target_review_repo_full(
    results_json: Path | None = None,
) -> None:
    """Run the fast deterministic layer, then only what it cannot cover.

    The caller runs this target in a dedicated worktree and uses these
    structured results for semantic evaluation
    instead of repeating any check.
    """
    require_unsandboxed_docker_socket()
    print_step("Running full repository review")
    results = run_fast_review_checks()
    results.extend(run_review_checks(FULL_REVIEW_CHECKS))
    write_review_results("full", results, results_json)
    finish_review(results, "Full review targets exited with code 0")
