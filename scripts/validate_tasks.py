"""Validate benchmark tasks against their evaluator-only gold patches."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from repo_agent.models import Task
from repo_agent.sandbox.runner import (apply_patch, cleanup_workspace, collect_tests,
                                       install_dependencies, prepare_workspace, run_tests)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("tasks", type=Path)
    parser.add_argument("gold", type=Path)
    args = parser.parse_args()
    gold = {int(item["task_index"]): item
            for item in map(json.loads, args.gold.read_text(encoding="utf-8").splitlines())}
    kept: list[str] = []
    for index, line in enumerate(args.tasks.read_text(encoding="utf-8").splitlines()):
        task = Task.model_validate_json(line)
        workspace = prepare_workspace(task)
        try:
            install_dependencies(workspace)
            if not apply_patch(workspace, gold[index]["test_patch"]):
                continue
            before = run_tests(workspace, task.fail_tests)
            fail_paths = [item.replace("\\", "/").rstrip("/") for item in task.fail_tests]
            pass_candidates = [test for test in collect_tests(workspace)
                               if not any(test == path or test.startswith(path + "::")
                                           for path in fail_paths)][:25]
            pass_result = run_tests(workspace, pass_candidates) if pass_candidates else None
            failed_passes = set(pass_result.failed) if pass_result else set(pass_candidates)
            passed_ids = [test for test in pass_candidates if test not in failed_passes]
            reproduced = not before.passed and bool(passed_ids) and apply_patch(workspace, gold[index]["gold_patch"])
            after = run_tests(workspace, task.fail_tests + passed_ids) if reproduced else None
            if reproduced and after and after.passed:
                kept.append(task.model_copy(update={"pass_tests": passed_ids}).model_dump_json())
        finally:
            cleanup_workspace(workspace)
    args.tasks.with_suffix(".validated.jsonl").write_text("\n".join(kept) + "\n", encoding="utf-8")
    print(f"Validated {len(kept)} of {len(gold)} candidate tasks")


if __name__ == "__main__":
    main()
