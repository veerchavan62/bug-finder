from pathlib import Path

import pytest

from repo_agent.agents.patcher import validate_patch
from repo_agent.models import Patch


def test_patch_rejects_tests_and_accepts_source(tmp_path: Path) -> None:
    source_patch = Patch(diff="--- a/src/a.py\n+++ b/src/a.py\n@@ -1 +1 @@\n-a\n+b\n", files=["src/a.py"])
    test_patch = Patch(diff="--- a/tests/test_a.py\n+++ b/tests/test_a.py\n@@ -1 +1 @@\n-a\n+b\n", files=["tests/test_a.py"])

    validate_patch(tmp_path, source_patch)
    with pytest.raises(ValueError, match="test files"):
        validate_patch(tmp_path, test_patch)
