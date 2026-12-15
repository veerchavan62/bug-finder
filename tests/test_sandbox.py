from pathlib import Path

import pytest

from repo_agent.models import Task
from repo_agent.sandbox.runner import (apply_patch, cleanup_workspace, install_dependencies,
                                       prepare_workspace, run_tests)


@pytest.mark.docker
def test_fixture_fails_before_and_passes_after_gold_patch(tmp_path: Path) -> None:
    repo = tmp_path / "fixture"
    repo.mkdir()
    (repo / "src.py").write_text("def value():\n    return 0\n", encoding="utf-8")
    (repo / "test_src.py").write_text("from src import value\ndef test_value():\n    assert value() == 1\n", encoding="utf-8")
    import subprocess
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=Fixture", "-c", "user.email=fixture@example.com",
                    "commit", "-m", "fixture"], check=True, capture_output=True)
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
                            text=True, capture_output=True).stdout.strip()
    task = Task(repo_url=repo.as_uri(), base_commit=commit, issue_text="Return one")
    workspace = prepare_workspace(task, tmp_path)
    try:
        install_dependencies(workspace)
        assert not run_tests(workspace, ["test_src.py"]).passed
        patch = "--- a/src.py\n+++ b/src.py\n@@ -1,2 +1,2 @@\n def value():\n-    return 0\n+    return 1\n"
        assert apply_patch(workspace, patch)
        assert run_tests(workspace, ["test_src.py"]).passed
    finally:
        cleanup_workspace(workspace)
