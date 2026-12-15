"""Patch validation at the agent boundary."""

from __future__ import annotations

import re
from pathlib import Path

from repo_agent.models import Patch

DIFF_FILE = re.compile(r"^(?:\+\+\+|---) [ab]/(.+)$", re.M)


def validate_patch(workspace: Path, patch: Patch, max_bytes: int = 100_000) -> None:
    """Reject malformed, oversized, test-modifying, or escaping diffs."""
    if len(patch.diff.encode()) > max_bytes:
        raise ValueError("Patch exceeds size limit")
    paths = {match for match in DIFF_FILE.findall(patch.diff) if match != "/dev/null"}
    if not paths:
        raise ValueError("Patch does not contain file headers")
    for path in paths:
        if path.replace("\\", "/").split("/")[0] == "..":
            raise ValueError("Patch path escapes workspace")
        parts = path.replace("\\", "/").lower().split("/")
        name = parts[-1]
        test_path = any(part in {"test", "tests", "testing"} for part in parts[:-1])
        test_file = name.startswith("test_") or name.endswith("_test.py")
        if test_path or test_file:
            raise ValueError("Patch may not modify test files")
        if not (workspace / path).resolve().is_relative_to(workspace.resolve()):
            raise ValueError("Patch path escapes workspace")
    if patch.files and set(patch.files) != paths:
        raise ValueError("Patch file list does not match diff headers")
