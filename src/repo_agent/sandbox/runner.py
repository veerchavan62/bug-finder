"""Git and Docker utilities for isolated benchmark execution."""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from repo_agent.models import Task, TestResult

IMAGE = "python:3.11.11-slim-bookworm"


def _run(args: list[str], *, timeout: int = 300, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout, check=check)


def dependency_volume(workspace: Path) -> str:
    remote = _run(["git", "-C", str(workspace), "config", "--get", "remote.origin.url"]).stdout.strip()
    commit = _run(["git", "-C", str(workspace), "rev-parse", "HEAD"]).stdout.strip()
    return "repo-agent-deps-" + hashlib.sha256(f"{remote}@{commit}".encode()).hexdigest()[:16]


def prepare_workspace(task: Task, root: Path | None = None) -> Path:
    """Clone the task repository and check out its pinned base commit."""
    workspace = Path(tempfile.mkdtemp(prefix="repo-agent-", dir=root))
    try:
        _run(["git", "clone", "--filter=blob:none", "--no-checkout", str(task.repo_url), str(workspace)])
        _run(["git", "-C", str(workspace), "checkout", "--detach", task.base_commit], check=True)
    except Exception:
        shutil.rmtree(workspace, ignore_errors=True)
        raise
    return workspace


def apply_patch(workspace: Path, diff: str) -> bool:
    """Check and apply a unified diff in the workspace."""
    patch_path = workspace / ".repo-agent.patch"
    patch_path.write_text(diff, encoding="utf-8")
    try:
        check = _run(["git", "-C", str(workspace), "apply", "--check", str(patch_path)])
        if check.returncode:
            return False
        return _run(["git", "-C", str(workspace), "apply", str(patch_path)]).returncode == 0
    finally:
        patch_path.unlink(missing_ok=True)


def install_dependencies(workspace: Path, timeout: int = 900) -> None:
    """Install repository dependencies in a separate network-enabled container."""
    volume = dependency_volume(workspace)
    _run(["docker", "volume", "create", volume], timeout=30)
    result = _run(
        ["docker", "run", "--rm", "--network", "bridge", "--memory", "4g", "--cpus", "2",
         "--pids-limit", "256", "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
         "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=1g",
         "-e", "PIP_NO_CACHE_DIR=1", "-e", "PIP_DISABLE_PIP_VERSION_CHECK=1",
         "-v", f"{workspace.resolve()}:/workspace:ro", "-v", f"{volume}:/opt/venv", "-w", "/workspace", IMAGE,
         "sh", "-lc", f"timeout --kill-after=10s {timeout}s sh -lc 'set -e; if [ ! -f /opt/venv/requirements-lock.txt ]; then "
         "if [ ! -x /opt/venv/bin/python ]; then python -m venv /opt/venv; fi; "
         ". /opt/venv/bin/activate && pip install pytest && "
         "if [ -f requirements.txt ]; then pip install -r requirements.txt; "
         "elif [ -f pyproject.toml ]; then pip install \".[test]\" || pip install . || exit 1; fi; "
         "pip freeze > /opt/venv/requirements-lock.txt; fi'"],
        timeout=timeout + 30,
    )
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)


def run_tests(workspace: Path, test_ids: list[str], timeout: int = 300) -> TestResult:
    """Run pytest with networking disabled and bounded container resources."""
    if not test_ids:
        return TestResult(passed=True, output="No tests selected")
    result = _run(
        ["docker", "run", "--rm", "--network", "none", "--memory", "4g", "--cpus", "2",
         "--pids-limit", "256", "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
         "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=512m",
         "-v", f"{workspace.resolve()}:/workspace:rw", "-v",
         f"{dependency_volume(workspace)}:/opt/venv:ro",
         "-w", "/workspace", IMAGE, "sh", "-lc",
         'export PATH=/opt/venv/bin:$PATH; exec timeout --kill-after=10s '
         f'{timeout}s python -m pytest -q "$@"', "sh", *test_ids],
        timeout=timeout + 30,
    )
    output = (result.stdout + result.stderr)[-20_000:]
    failed = re.findall(r"^(?:FAILED|ERROR) (.+?)(?:\s+-\s+.*)?$", output, flags=re.M)
    return TestResult(passed=result.returncode == 0,
                      failed=[] if result.returncode == 0 else failed or test_ids,
                      output=output)


def collect_tests(workspace: Path, timeout: int = 300) -> list[str]:
    """Collect pytest node IDs inside the network-isolated task container."""
    result = _run(
        ["docker", "run", "--rm", "--network", "none", "--memory", "4g", "--cpus", "2",
         "--pids-limit", "256", "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
         "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=512m",
         "-v", f"{workspace.resolve()}:/workspace:rw", "-v", f"{dependency_volume(workspace)}:/opt/venv:ro",
         "-w", "/workspace", IMAGE, "sh", "-lc",
         f"export PATH=/opt/venv/bin:$PATH; exec timeout --kill-after=10s {timeout}s python -m pytest --collect-only -q"],
        timeout=timeout + 30)
    if result.returncode:
        return []
    return [line.strip() for line in result.stdout.splitlines()
            if "::" in line and not line.startswith("<")]


def cleanup_workspace(workspace: Path) -> None:
    """Remove the temporary checkout and its private dependency volume."""
    remote = _run(["git", "-C", str(workspace), "config", "--get", "remote.origin.url"]).stdout.strip()
    if remote.startswith("file://"):
        _run(["docker", "volume", "rm", dependency_volume(workspace)])
    shutil.rmtree(workspace, ignore_errors=True)
