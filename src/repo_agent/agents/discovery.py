"""Automatic repository triage and bounded, regression-tested patch discovery."""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from repo_agent.llm.client import Budget, Provider
from repo_agent.sandbox.runner import (
    collect_tests,
    install_dependencies,
    run_full_test_suite,
    run_ruff_f821,
    run_tests,
)

STAGES = ["cloning", "detecting environment", "installing dependencies",
          "indexing and building graph", "running tests", "triaging failures", "localizing",
          "patching", "verifying", "reporting"]
MAX_OUTPUT = 20_000


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    token = env.get("GITHUB_TOKEN", "")
    if token:
        encoded = base64.b64encode(("x-access-token:" + token).encode()).decode()
        env.update({"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraHeader",
                    "GIT_CONFIG_VALUE_0": f"AUTHORIZATION: basic {encoded}"})
    return env


def _check_remote_size(repo_url: str) -> None:
    match = re.fullmatch(r"https://(?:www\.)?github\.com/([^/]+)/([^/#?]+?)(?:\.git)?/?", repo_url)
    if not match:
        return
    owner, name = match.groups()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "repo-agent"}
    if token := os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    try:
        request = urllib.request.Request(f"https://api.github.com/repos/{owner}/{name}", headers=headers)
        with urllib.request.urlopen(request, timeout=10) as response:
            metadata = json.loads(response.read(64_000))
        max_size_mb = int(os.getenv("ANALYSIS_MAX_REPO_MB", "250"))
        if int(metadata.get("size", 0)) > max_size_mb * 1024:
            raise ValueError(f"Repository exceeds the {max_size_mb} MB size limit")
    except urllib.error.HTTPError as error:
        if error.code in {401, 404} or (error.code == 403 and os.getenv("GITHUB_TOKEN")):
            raise ValueError("Could not access this repository. Check that it is public or configure server-side GitHub access.") from error
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        # The clone and post-clone byte limit remain authoritative if GitHub metadata is unavailable.
        return


def _clone(repo_url: str, ref: str | None, target: Path, timeout: int) -> str:
    target.parent.mkdir(parents=True, exist_ok=True)
    args = ["git", "clone", "--depth", "1"]
    if ref:
        args.extend(["--branch", ref])
    args.extend([repo_url, str(target)])
    subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout, env=_git_env())
    size_limit = int(os.getenv("ANALYSIS_MAX_REPO_MB", "250")) * 1024 * 1024
    size = 0
    for item in target.rglob("*"):
        if item.is_symlink() or not item.is_file():
            continue
        size += item.stat().st_size
        if size > size_limit:
            raise ValueError(f"Repository exceeds the {size_limit // (1024 * 1024)} MB size limit")
    return subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True, timeout=30).stdout.strip()


def _detect_project(root: Path) -> dict[str, Any]:
    descriptors = [root / "pyproject.toml", root / "setup.py", root / "setup.cfg"]
    descriptors.extend(root.glob("requirements*.txt"))
    if not any(path.is_file() for path in descriptors):
        return {"supported": False, "reason": "This repository is not a supported Python project."}
    tests = [path for path in root.rglob("test_*.py") if not any(part.startswith(".") for part in path.parts)]
    tests.extend(path for path in root.rglob("*_test.py") if path not in tests)
    return {"supported": True, "test_command": "pytest" if tests else None,
            "tests_found": len(tests), "has_tests": bool(tests)}


def _test_id(root: Path, case: dict[str, str]) -> str:
    classname = case.get("classname", "")
    name = case.get("name", "")
    module = classname.replace(".", "/")
    candidates = [root / f"{module}.py", root / "tests" / f"{module}.py"]
    for candidate in candidates:
        if candidate.is_file():
            try:
                relative = candidate.relative_to(root).as_posix()
                return f"{relative}::{name}"
            except ValueError:
                pass
    leaf = module.rsplit("/", maxsplit=1)[-1]
    matches = list(root.rglob(f"{leaf}.py"))
    if matches:
        return f"{matches[0].relative_to(root).as_posix()}::{name}"
    return f"{classname}::{name}".strip(":")


def _failure_groups(root: Path, cases: list[dict[str, str]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, str]]] = defaultdict(list)
    frame_re = re.compile(r'File ["\'](.+?\.py)["\'], line \d+, in ([\w<>.]+)')
    for case in cases:
        if not case.get("failure_type"):
            continue
        frames = frame_re.findall(case.get("failure", ""))
        project_frame = next(((path, func) for path, func in frames
                              if "/site-packages/" not in path and not path.startswith("/usr/")),
                             ("", ""))
        path, function = project_frame
        try:
            file = Path(path).relative_to(root).as_posix() if path.startswith(str(root)) else path
        except ValueError:
            file = path
        key = (case["failure_type"], f"{file}:{function}")
        groups[key].append(case)
    findings: list[dict[str, Any]] = []
    for (exception, frame), grouped in groups.items():
        test_ids = [_test_id(root, case) for case in grouped]
        trace = "\n".join(case.get("failure", "") for case in grouped)[:MAX_OUTPUT]
        test_sources: list[str] = []
        for test_id in test_ids[:5]:
            path = root / test_id.split("::", maxsplit=1)[0]
            if path.is_file():
                test_sources.append(f"### {path.relative_to(root).as_posix()}\n" +
                                    path.read_text(encoding="utf-8", errors="replace")[:4_000])
        findings.append({"finding_id": str(uuid4()), "title": f"{exception} in {frame or 'test suite'}",
                         "root_cause": "Automatically grouped failing tests by exception and project frame.\n\n"
                                       f"Exception: {exception}\nProject frame: {frame or 'not identified'}\n\n"
                                       f"Traceback:\n{trace}\n\nTest source:\n" + "\n".join(test_sources),
                         "files_touched": [], "diff": "", "before_tests": {"passed": False,
                         "failed": test_ids, "output": trace, "scope": "full suite"},
                         "after_tests": None, "status": "could not fix", "confidence": 0.82,
                         "fail_tests": test_ids, "traceback": trace})
    return findings


def _github_issues(repo_url: str, limit: int = 5) -> list[dict[str, Any]]:
    match = re.fullmatch(r"https://(?:www\.)?github\.com/([^/]+)/([^/#?]+?)(?:\.git)?/?", repo_url)
    if not match:
        return []
    owner, name = match.groups()
    url = f"https://api.github.com/repos/{owner}/{name}/issues?state=open&labels=bug&per_page={min(limit, 10)}"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "repo-agent"}
    if token := os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            items = json.loads(response.read(256_000))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return []
    return [{"number": item.get("number"), "title": item.get("title", ""),
             "body": str(item.get("body") or "")[:4_000]} for item in items
            if isinstance(item, dict) and "pull_request" not in item][:limit]


def _issue_context(repo_url: str, issue_number: int | None) -> str:
    if not issue_number:
        return ""
    match = re.fullmatch(r"https://(?:www\.)?github\.com/([^/]+)/([^/#?]+?)(?:\.git)?/?", repo_url)
    if not match:
        return ""
    owner, name = match.groups()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "repo-agent"}
    if token := os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"https://api.github.com/repos/{owner}/{name}/issues/{issue_number}",
                                     headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            item = json.loads(response.read(64_000))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
        return ""
    return f"GitHub issue #{issue_number}: {item.get('title', '')}\n{str(item.get('body') or '')[:4_000]}"


def _static_findings(root: Path) -> list[dict[str, Any]]:
    try:
        issues = run_ruff_f821(root, timeout=int(os.getenv("ANALYSIS_STATIC_TIMEOUT", "120")))
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return []
    findings: list[dict[str, Any]] = []
    for issue in issues[:10]:
        location = issue.get("location")
        if not isinstance(location, dict):
            location = {}
        path = str(issue.get("filename", ""))
        findings.append({"finding_id": str(uuid4()), "title": str(issue.get("message", "Undefined name")),
                         "root_cause": f"Ruff reported {issue.get('code', 'F821')} at "
                                       f"{path}:{location.get('row', '?')}.",
                         "files_touched": [], "diff": "", "before_tests": None, "after_tests": None,
                         "status": "could not fix", "confidence": 0.65, "fail_tests": [],
                         "traceback": ""})
    return findings


def _read_run_report(run_dir: Path) -> dict[str, Any]:
    try:
        result = json.loads((run_dir / "trace.json").read_text(encoding="utf-8"))
        return result if isinstance(result, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def run_discovery(repo_url: str, ref: str | None = None, issue_number: int | None = None,
                  focus_text: str | None = None, *, workspace_root: Path = Path("data/analyses"),
                  on_update: Callable[[str, str, list[dict[str, Any]], str | None], None] | None = None,
                  provider: Provider | None = None, agent_runner: Callable[..., Path] | None = None,
                  baseline_runner: Callable[[Path], dict[str, object]] | None = None,
                  clone_fn: Callable[[str, str | None, Path, int], str] | None = None) -> dict[str, Any]:
    """Discover failures, localize likely causes, and accept only verified patches."""
    analysis_id = str(uuid4())
    worktree = workspace_root / analysis_id / "repo"
    findings: list[dict[str, Any]] = []
    stage_index = -1
    def update(stage: str, status: str = "running", message: str | None = None) -> None:
        nonlocal stage_index
        stage_index = max(stage_index, STAGES.index(stage))
        if on_update:
            on_update(stage, status, findings.copy(), message)
    timeout = int(os.getenv("ANALYSIS_STAGE_TIMEOUT", "900"))
    max_findings = max(1, min(10, int(os.getenv("ANALYSIS_MAX_FINDINGS", "3"))))
    max_attempts = max(1, min(3, int(os.getenv("ANALYSIS_MAX_ATTEMPTS", "3"))))
    budget = Budget(max_tokens=int(os.getenv("LLM_MAX_TOKENS", "20000")),
                    max_cost_usd=float(os.getenv("LLM_MAX_COST_USD", "2")), max_seconds=timeout)
    try:
        update("cloning")
        _check_remote_size(repo_url)
        clone_timeout = min(timeout, int(os.getenv("ANALYSIS_CLONE_TIMEOUT", "300")))
        if clone_fn:
            commit = clone_fn(repo_url, ref, worktree, clone_timeout)
        else:
            commit = _clone(repo_url, ref, worktree, timeout=clone_timeout)
        update("detecting environment")
        project = _detect_project(worktree)
        if not project["supported"]:
            findings = [{"finding_id": str(uuid4()), "title": "Unsupported project",
                         "root_cause": project["reason"], "files_touched": [], "diff": "",
                         "before_tests": None, "after_tests": None, "status": "could not fix",
                         "confidence": 1.0}]
            update("reporting", "unsupported", project["reason"])
            return {"analysis_id": analysis_id, "status": "unsupported", "stage": "reporting",
                    "commit": commit, "findings": findings, "message": project["reason"]}
        update("installing dependencies")
        install_dependencies(worktree, timeout=min(timeout, int(os.getenv("ANALYSIS_INSTALL_TIMEOUT", "900"))))
        update("indexing and building graph")
        from repo_agent.graph.builder import build_graph
        build_graph(worktree)
        update("running tests")
        if not project["has_tests"]:
            baseline = {"passed": True, "cases": [], "output": "No tests found", "scope": "no tests found"}
        else:
            try:
                baseline = (baseline_runner or (lambda root: run_full_test_suite(
                    root, timeout=min(timeout, int(os.getenv("ANALYSIS_TEST_TIMEOUT", "900"))))))(worktree)
                baseline["scope"] = baseline.get("scope", "full suite")
            except subprocess.TimeoutExpired:
                selected = collect_tests(worktree, timeout=min(timeout, 300))[:100]
                subset = run_tests(worktree, selected, timeout=min(timeout, 300))
                baseline = {"passed": subset.passed, "output": subset.output, "scope":
                            f"related subset ({len(selected)} of collected tests)", "cases": [
                                {"node_id": test_id, "classname": "", "name": test_id,
                                 "failure_type": "TestFailure", "failure": subset.output}
                                for test_id in subset.failed]}
        cases = baseline.get("cases", [])
        cases = cases if isinstance(cases, list) else []
        update("triaging failures")
        findings = _failure_groups(worktree, [case for case in cases if isinstance(case, dict)])
        for finding in findings:
            finding["before_tests"]["scope"] = str(baseline.get("scope", "full suite"))
            finding["before_tests"]["passed_count"] = sum(
                1 for case in cases if isinstance(case, dict) and not case.get("failure_type"))
        baseline_pass_ids = [_test_id(worktree, case) for case in cases
                             if isinstance(case, dict) and not case.get("failure_type")]
        issue_context = _issue_context(repo_url, issue_number)
        if not findings:
            if issue_number and issue_context:
                findings.append({"finding_id": str(uuid4()), "title": f"GitHub issue #{issue_number}",
                                 "root_cause": issue_context, "files_touched": [], "diff": "",
                                 "before_tests": None, "after_tests": None, "status": "could not fix",
                                 "confidence": 0.5, "fail_tests": []})
            issue_limit = max(1, min(10, int(os.getenv("ANALYSIS_GITHUB_ISSUE_LIMIT", "5"))))
            for issue in _github_issues(repo_url, issue_limit):
                if issue_number and issue["number"] != issue_number:
                    continue
                findings.append({"finding_id": str(uuid4()),
                                 "title": f"Open bug #{issue['number']}: {issue['title']}",
                                 "root_cause": str(issue["body"]) or issue["title"], "files_touched": [],
                                 "diff": "", "before_tests": None, "after_tests": None,
                                 "status": "could not fix", "confidence": 0.45, "fail_tests": []})
            findings.sort(key=lambda finding: float(finding.get("confidence", 0)), reverse=True)
            findings.extend(_static_findings(worktree))
        if focus_text:
            issue_context = f"{issue_context}\n{focus_text}".strip()
        if not findings:
            message = "No failing tests or detectable bugs found."
            update("reporting", "completed", message)
            return {"analysis_id": analysis_id, "status": "completed", "stage": "reporting",
                    "commit": commit, "findings": [], "message": message,
                    "low_confidence_leads": []}
        update("localizing")
        candidates = findings[:max_findings]
        if candidates:
            update("patching")
            from repo_agent.models import Task
            from repo_agent.run import run_one
            runner = agent_runner or run_one
            for finding in candidates:
                failing_tests = finding.get("fail_tests", [])
                if not failing_tests and not baseline_pass_ids:
                    finding["root_cause"] += (
                        "\n\nNo automated tests are available to verify a patch for this lead."
                    )
                    finding["status"] = "could not fix"
                    continue
                issue = finding["root_cause"]
                if issue_context:
                    issue += f"\n\nAdditional focus:\n{issue_context}"
                task = Task(repo_url=repo_url, base_commit=commit, issue_text=issue,
                            fail_tests=failing_tests, pass_tests=baseline_pass_ids)
                try:
                    run_dir = runner(
                        task, max_attempts=max_attempts,
                        run_root=workspace_root / analysis_id / "runs", provider=provider, budget=budget
                    )
                except Exception as error:
                    finding["root_cause"] += f"\n\nCould not produce a verified patch: {str(error)[-1_000:]}"
                    finding["status"] = "could not fix"
                    finding["confidence"] = min(float(finding.get("confidence", 0.5)), 0.35)
                    continue
                report = _read_run_report(run_dir).get("trace", {})
                patch_data = report.get("patch") if isinstance(report, dict) else None
                patch = patch_data.get("diff", "") if isinstance(patch_data, dict) else ""
                test_result = report.get("test_result") if isinstance(report, dict) else None
                passed = bool(test_result and test_result.get("passed"))
                finding["diff"] = patch
                finding["files_touched"] = sorted(set(re.findall(r"^(?:\+\+\+|---) [ab]/(.+)$", patch, re.M)))
                finding["after_tests"] = {"passed": passed,
                                           "failed": (test_result or {}).get("failed", []),
                                           "output": (test_result or {}).get("output", ""),
                                           "scope": (
                                               "failing tests and all baseline-passing tests"
                                               if failing_tests else
                                               "all baseline-passing tests; no failing test reproduced"
                                           )}
                if failing_tests:
                    finding["status"] = (
                        "fixed" if passed else "partially fixed" if patch else "could not fix"
                    )
                    finding["confidence"] = 0.95 if passed else 0.55 if patch else 0.35
                else:
                    finding["status"] = "could not fix"
                    finding["confidence"] = 0.55 if patch and passed else 0.35
                    finding["root_cause"] += (
                        "\n\nNo failing test reproduced this lead; the patch was not marked fixed."
                    )
                if not passed:
                    finding["root_cause"] += "\n\nThe proposed patch did not pass the required verification tests."
                run_trace = report.get("trace", []) if isinstance(report, dict) else []
                for entry in run_trace if isinstance(run_trace, list) else []:
                    if not isinstance(entry, dict) or entry.get("stage") != "localize":
                        continue
                    hypotheses = entry.get("hypotheses", [])
                    if isinstance(hypotheses, list) and hypotheses:
                        finding["root_cause"] = (
                            "Likely root cause: " + "; ".join(map(str, hypotheses[:3])) +
                            "\n\n" + finding["root_cause"]
                        )
                        break
                if on_update:
                    on_update("verifying", "running", findings.copy(), None)
        # Hints without a baseline failing test are leads, never claimed as fixed.
        for finding in findings:
            finding.pop("fail_tests", None)
            finding.pop("traceback", None)
        update("reporting", "completed")
        return {"analysis_id": analysis_id, "status": "completed", "stage": "reporting",
                "commit": commit, "findings": findings[:max_findings],
                "message": "Analysis complete."}
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as error:
        detail = (error.stderr or error.stdout or str(error)) if isinstance(error, subprocess.CalledProcessError) else "The operation exceeded its time limit."
        message = str(detail)[-4_000:]
        status = "failed"
        if "Authentication failed" in message or "Repository not found" in message:
            message = "Could not access this repository. Check that it is public or configure server-side GitHub access."
        elif "budget" in message.lower():
            message = "Analysis budget exceeded. Reduce the finding or time budget and try again."
        update("reporting", status, message)
        return {"analysis_id": analysis_id, "status": status, "stage": "reporting",
                "findings": findings, "message": message}
    except Exception as error:
        message = str(error)[-4_000:]
        if "budget" in message.lower():
            message = "Analysis budget exceeded. Reduce the finding or time budget and try again."
        update("reporting", "failed", message)
        return {"analysis_id": analysis_id, "status": "failed", "stage": "reporting",
                "findings": findings, "message": message}
    finally:
        shutil.rmtree(workspace_root / analysis_id / "repo", ignore_errors=True)


def parse_junit_report(path: Path) -> list[dict[str, str]]:
    """Parse a pytest JUnit report into bounded normalized case records."""
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return []
    cases = []
    for case in root.iter("testcase"):
        failure = case.find("failure")
        if failure is None:
            failure = case.find("error")
        cases.append({"name": case.get("name", ""), "classname": case.get("classname", ""),
                      "failure_type": failure.get("type", "") if failure is not None else "",
                      "failure": ((failure.text or "")[-8_000:] if failure is not None else "")})
    return cases

