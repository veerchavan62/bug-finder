from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest

from repo_agent.agents import discovery
from repo_agent.agents.graph import run_task
from repo_agent.agents.state import AgentState
from repo_agent.llm.client import Budget, Completion, FakeLLM, LLMClient, Message, Provider
from repo_agent.models import Patch, Task
from repo_agent.models import TestResult as AgentTestResult


def make_repo(root: Path, *, supported: bool = True) -> Path:
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.email", "test@example.com"], check=True)
    subprocess.run(["git", "-C", str(root), "config", "user.name", "Test"], check=True)
    if supported:
        (root / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='0.1.0'\n", encoding="utf-8")
        (root / "src").mkdir()
        (root / "src" / "bug.py").write_text("def value():\n    return 0\n", encoding="utf-8")
        (root / "tests").mkdir()
        (root / "tests" / "test_bug.py").write_text(
            "from src.bug import value\n\ndef test_value():\n    assert value() == 1\n", encoding="utf-8")
    else:
        (root / "README.md").write_text("not a supported project\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(root), "add", "."], check=True)
    subprocess.run(["git", "-C", str(root), "commit", "-qm", "fixture"], check=True)
    return root


_fixture_source: Path | None = None


def copy_fixture_repo(repo_url: str, ref: str | None, target: Path, timeout: int) -> str:
    del repo_url, ref, timeout
    source = _fixture_source
    assert source is not None
    shutil.copytree(source, target)
    return subprocess.run(["git", "-C", str(source), "rev-parse", "HEAD"], check=True,
                          capture_output=True, text=True).stdout.strip()


def fake_agent_runner(task: Task, *, max_attempts: int, run_root: Path,
                      provider: Provider, budget: Budget) -> Path:
    run_root.mkdir(parents=True, exist_ok=True)
    client = LLMClient(provider, run_root, budget=budget)

    def localize(state: AgentState) -> AgentState:
        state.hypotheses = [client.complete([Message("user", task.issue_text)]).content]
        return state

    def patcher(state: AgentState) -> Patch:
        del state
        diff = client.complete([Message("user", "Return the one-line fix as a diff")]).content
        return Patch(diff=diff, files=["src/bug.py"])

    def tester(patch: Patch) -> AgentTestResult:
        passed = "+    return 1" in patch.diff
        return AgentTestResult(passed=passed, failed=[] if passed else task.fail_tests,
                               output="1 passed" if passed else "AssertionError")

    report = run_task(task, localize, patcher, tester, lambda state, result: "retry",
                      max_attempts=max_attempts)
    (run_root / "trace.json").write_text(json.dumps({"trace": report.model_dump(mode="json")}),
                                         encoding="utf-8")
    return run_root


@pytest.fixture
def repo_root(tmp_path: Path):
    root = tmp_path.parents[2] / f"repo-agent-{uuid4().hex[:8]}"
    root.mkdir()
    yield root
    shutil.rmtree(root, ignore_errors=True)


def test_url_only_discovers_and_verifies_known_fix(repo_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repository = make_repo(repo_root / "repo")
    global _fixture_source
    _fixture_source = repository

    monkeypatch.setattr(discovery, "install_dependencies", lambda workspace, timeout=900: None)
    monkeypatch.setattr(discovery, "run_ruff_f821", lambda workspace, timeout=120: [])

    diff = ("diff --git a/src/bug.py b/src/bug.py\n--- a/src/bug.py\n+++ b/src/bug.py\n"
            "@@ -1,2 +1,2 @@\n def value():\n-    return 0\n+    return 1\n")
    fake_llm = FakeLLM([Completion(content="The return value is incorrect.", tokens=5),
                        Completion(content=diff, tokens=5)])
    cases = [{"classname": "tests.test_bug", "name": "test_value", "failure_type": "AssertionError",
              "failure": 'File "/workspace/src/bug.py", line 2, in value\nAssertionError: expected 1'}]

    result = discovery.run_discovery(repository.as_uri(), workspace_root=repo_root / "analyses",
                                     baseline_runner=lambda root: {"passed": False, "cases": cases,
                                                                   "output": "AssertionError"},
                                     provider=fake_llm, agent_runner=fake_agent_runner,
                                     clone_fn=copy_fixture_repo)

    assert result["status"] == "completed", result
    assert fake_llm.calls >= 2
    finding = result["findings"][0]
    assert finding["status"] == "fixed"
    assert "return 1" in finding["diff"]
    assert finding["before_tests"]["failed"] == ["tests/test_bug.py::test_value"]
    assert finding["after_tests"]["passed"] is True


def test_no_failures_reports_empty_result(repo_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repository = make_repo(repo_root / "repo")
    global _fixture_source
    _fixture_source = repository
    monkeypatch.setattr(discovery, "install_dependencies", lambda workspace, timeout=900: None)
    monkeypatch.setattr(discovery, "run_ruff_f821", lambda workspace, timeout=120: [])
    cases = [{"classname": "tests.test_bug", "name": "test_value", "failure_type": "", "failure": ""}]

    result = discovery.run_discovery(repository.as_uri(), workspace_root=repo_root / "analyses",
                                     baseline_runner=lambda root: {"passed": True, "cases": cases},
                                     clone_fn=copy_fixture_repo)

    assert result["status"] == "completed", result
    assert result["findings"] == []
    assert result["message"] == "No failing tests or detectable bugs found."


def test_unsupported_repository_is_reported(repo_root: Path) -> None:
    repository = make_repo(repo_root / "repo", supported=False)
    global _fixture_source
    _fixture_source = repository

    result = discovery.run_discovery(repository.as_uri(), workspace_root=repo_root / "analyses",
                                     clone_fn=copy_fixture_repo)

    assert result["status"] == "unsupported", result
    assert "not a supported Python project" in result["message"]

