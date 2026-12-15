"""Git and Docker utilities for isolated benchmark execution."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import threading
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import BinaryIO

from repo_agent.models import Task, TestResult

IMAGE = "python:3.11.11-slim-bookworm"


def _run(args: list[str], *, timeout: int = 300, check: bool = False,
         output_limit: int = 20_000) -> subprocess.CompletedProcess[str]:
    """Run a tool while draining its output and keeping only a bounded tail."""
    process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    buffers = {"stdout": bytearray(), "stderr": bytearray()}
    truncated = {"stdout": False, "stderr": False}

    def drain(name: str, pipe: BinaryIO) -> None:
        while chunk := pipe.read(4096):
            buffers[name].extend(chunk)
            if len(buffers[name]) > output_limit:
                del buffers[name][:-output_limit]
                truncated[name] = True

    assert process.stdout is not None and process.stderr is not None
    threads = [threading.Thread(target=drain, args=("stdout", process.stdout), daemon=True),
               threading.Thread(target=drain, args=("stderr", process.stderr), daemon=True)]
    for thread in threads:
        thread.start()
    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()
        for thread in threads:
            thread.join()
        stdout = bytes(buffers["stdout"]).decode(errors="replace")
        stderr = bytes(buffers["stderr"]).decode(errors="replace")
        raise subprocess.TimeoutExpired(args, timeout, output=stdout, stderr=stderr) from None
    for thread in threads:
        thread.join()
    stdout = bytes(buffers["stdout"]).decode(errors="replace")
    stderr = bytes(buffers["stderr"]).decode(errors="replace")
    if truncated["stdout"]:
        stdout = "[output truncated]\n" + stdout
    if truncated["stderr"]:
        stderr = "[output truncated]\n" + stderr
    completed = subprocess.CompletedProcess(args, return_code, stdout, stderr)
    if check and return_code:
        raise subprocess.CalledProcessError(return_code, args, output=stdout, stderr=stderr)
    return completed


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
         ". /opt/venv/bin/activate && pip install pytest ruff && "
         "set -- requirements*.txt; if [ -f \"$1\" ]; then "
         "for requirement in requirements*.txt; do pip install -r \"$requirement\"; done; "
         "elif [ -f pyproject.toml ]; then pip install \".[test]\" || pip install . || exit 1; fi; "
         "pip freeze > /opt/venv/requirements-lock.txt; fi'"],
        timeout=timeout + 30,
    )
    if result.returncode:
        raise RuntimeError((result.stdout + result.stderr)[-20_000:])


def run_full_test_suite(workspace: Path, timeout: int = 900) -> dict[str, object]:
    """Run the entire pytest suite offline and parse its bounded JUnit report."""
    report = workspace / ".repo-agent-junit.xml"
    report.unlink(missing_ok=True)
    result = _run(
        ["docker", "run", "--rm", "--network", "none", "--memory", "4g", "--cpus", "2",
         "--pids-limit", "256", "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
         "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=512m",
         "-v", f"{workspace.resolve()}:/workspace:rw", "-v",
         f"{dependency_volume(workspace)}:/opt/venv:ro", "-w", "/workspace", IMAGE, "sh", "-lc",
         "export PATH=/opt/venv/bin:$PATH; exec timeout --kill-after=10s "
         f"{timeout}s python -m pytest -q --junitxml=/workspace/.repo-agent-junit.xml"],
        timeout=timeout + 30,
    )
    output = (result.stdout + result.stderr)[-20_000:]
    cases: list[dict[str, str]] = []
    if report.is_file() and report.stat().st_size <= 5_000_000:
        try:
            root = ET.parse(report).getroot()
            for case in root.iter("testcase"):
                node_id = f"{case.get('classname', '')}::{case.get('name', '')}".strip(":")
                failure = case.find("failure")
                if failure is None:
                    failure = case.find("error")
                cases.append({"node_id": node_id, "name": case.get("name", ""),
                              "classname": case.get("classname", ""),
                              "failure_type": failure.get("type", "") if failure is not None else "",
                              "failure": ((failure.text or "")[-8_000:] if failure is not None else "")})
        except (ET.ParseError, OSError):
            output += "\nJUnit report could not be parsed."
    elif report.is_file():
        output += "\nJUnit report exceeded the 5 MB parsing limit."
    return {"passed": result.returncode == 0, "returncode": result.returncode,
            "output": output, "cases": cases, "report": str(report)}


def run_ruff_f821(workspace: Path, timeout: int = 120) -> list[dict[str, object]]:
    """Find only undefined-name errors with Ruff in the network-isolated sandbox."""
    result = _run(
        ["docker", "run", "--rm", "--network", "none", "--memory", "2g", "--cpus", "1",
         "--pids-limit", "128", "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
         "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=256m",
         "-v", f"{workspace.resolve()}:/workspace:ro", "-v",
         f"{dependency_volume(workspace)}:/opt/venv:ro", "-w", "/workspace", IMAGE, "sh", "-lc",
         f"export PATH=/opt/venv/bin:$PATH; exec timeout --kill-after=5s {timeout}s ruff check --select F821 --output-format json ."],
        timeout=timeout + 10,
    )
    try:
        data = json.loads(result.stdout or "[]")
    except json.JSONDecodeError:
        return []
    return [item for item in data if isinstance(item, dict)]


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

