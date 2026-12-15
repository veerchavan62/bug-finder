"""Run the required Python and frontend verification commands."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile


def main() -> int:
    commands = [
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-m", "not docker"],
        [sys.executable, "-m", "ruff", "check", "--no-cache", "src", "tests"],
        [sys.executable, "-m", "mypy", "--cache-dir",
         os.path.join(tempfile.gettempdir(), "repo-agent-mypy-cache"), "--no-incremental", "src"],
        ["npm", "--prefix", "frontend", "test"],
        ["npm", "--prefix", "frontend", "run", "build"],
    ]
    failed = False
    for command in commands:
        print(f"\n> {' '.join(command)}", flush=True)
        environment = os.environ.copy()
        if command[2] == "pytest":
            environment.setdefault("REPO_AGENT_DATABASE", "sqlite:///:memory:")
        try:
            result = subprocess.run(command, check=False, env=environment)
        except FileNotFoundError as error:
            print(f"Could not run check: {error}", flush=True)
            failed = True
            continue
        failed = failed or result.returncode != 0
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

