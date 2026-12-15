"""Build reproducible issue tasks from GitHub issue and pull request history."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from repo_agent.models import Task

API = "https://api.github.com"
TEST_PATH = re.compile(r"(^|/)(tests?|testing)(/|$)|(^|/)test_[^/]+\.py$|(^|/)[^/]+_test\.py$")
ISSUE_REF = re.compile(r"(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s+#(\d+)", re.I)


def split_patch(patch: str) -> tuple[str, str]:
    """Split GitHub's unified patch into test-only and implementation diffs."""
    sections = re.split(r"(?=^diff --git )", patch, flags=re.M)
    test_sections, source_sections = [], []
    for section in sections:
        if not section.strip():
            continue
        header = re.search(r"^diff --git a/(.+?) b/(.+?)$", section, re.M)
        path = header.group(2) if header else ""
        (test_sections if TEST_PATH.search(path) else source_sections).append(section)
    return "".join(test_sections), "".join(source_sections)


class GitHubClient:
    """Small cached REST client with retry handling for rate limits."""

    def __init__(self, cache_dir: Path, token: str | None = None) -> None:
        self.cache_dir = cache_dir
        self.token = token or os.getenv("GITHUB_TOKEN")
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def get(self, endpoint: str) -> Any:
        cache_path = self.cache_dir / (hashlib.sha256(endpoint.encode()).hexdigest() + ".json")
        if cache_path.exists():
            return json.loads(cache_path.read_text(encoding="utf-8"))
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "repo-agent-eval"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        for attempt in range(4):
            try:
                with urlopen(Request(API + endpoint, headers=headers), timeout=30) as response:
                    data = json.loads(response.read())
                cache_path.write_text(json.dumps(data), encoding="utf-8")
                return data
            except HTTPError as error:
                if error.code not in {403, 429, 500, 502, 503} or attempt == 3:
                    raise
                time.sleep(min(2**attempt, 30))
        raise RuntimeError("GitHub API retries exhausted")

    def get_pages(self, endpoint: str) -> list[Any]:
        result: list[Any] = []
        page = 1
        while True:
            separator = "&" if "?" in endpoint else "?"
            items = self.get(f"{endpoint}{separator}per_page=100&page={page}")
            if not items:
                break
            result.extend(items)
            page += 1
        return result

    def get_patch(self, endpoint: str) -> str:
        cache_path = self.cache_dir / (hashlib.sha256((endpoint + ".patch").encode()).hexdigest() + ".patch")
        if cache_path.exists():
            return cache_path.read_text(encoding="utf-8")
        headers = {"Accept": "application/vnd.github.v3.patch", "User-Agent": "repo-agent-eval"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        with urlopen(Request(API + endpoint, headers=headers), timeout=30) as response:
            patch = response.read().decode("utf-8")
        cache_path.write_text(patch, encoding="utf-8")
        return patch


def build_tasks(owner_repo: str, limit: int, cache_dir: Path, output_dir: Path) -> int:
    """Write agent-visible tasks and evaluator-only gold patches; return task count."""
    client = GitHubClient(cache_dir)
    owner, repo = owner_repo.split("/", maxsplit=1)
    issues = client.get_pages(f"/repos/{owner}/{repo}/issues?state=closed")
    tasks: list[Task] = []
    gold: list[dict[str, str]] = []
    for issue in issues:
        if "pull_request" in issue or not issue.get("body"):
            continue
        refs = [int(value) for value in ISSUE_REF.findall(issue["body"] + "\n" + issue["title"])]
        for event in client.get(f"/repos/{owner}/{repo}/issues/{issue['number']}/timeline"):
            source_issue = event.get("source", {}).get("issue", {})
            if source_issue.get("pull_request"):
                refs.append(int(source_issue["number"]))
        refs = list(dict.fromkeys(refs))
        for pr_number in refs:
            pr = client.get(f"/repos/{owner}/{repo}/pulls/{pr_number}")
            if not pr.get("merged_at"):
                continue
            files = client.get_pages(f"/repos/{owner}/{repo}/pulls/{pr_number}/files")
            test_files = [f["filename"] for f in files if TEST_PATH.search(f["filename"])]
            source_files = [f["filename"] for f in files if not TEST_PATH.search(f["filename"])]
            if not test_files or len(source_files) >= 5:
                continue
            patch = client.get_patch(f"/repos/{owner}/{repo}/pulls/{pr_number}")
            test_patch, gold_patch = split_patch(patch)
            if not test_patch or not gold_patch:
                continue
            task = Task(
                task_id=f"{owner}-{repo}-issue-{issue['number']}-pr-{pr_number}",
                repo_url=f"https://github.com/{owner}/{repo}",
                base_commit=pr["base"]["sha"],
                issue_text=f"{issue['title']}\n\n{issue['body']}",
                fail_tests=test_files,
            )
            tasks.append(task)
            gold.append({"task_index": str(len(tasks) - 1), "task_id": task.task_id,
                         "test_patch": test_patch, "gold_patch": gold_patch})
            break
        if len(tasks) >= limit:
            break
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = owner_repo.replace("/", "-")
    (output_dir / f"{stem}.jsonl").write_text(
        "".join(task.model_dump_json() + "\n" for task in tasks), encoding="utf-8"
    )
    gold_path = output_dir / f"{stem}.gold.jsonl"
    gold_path.write_text("".join(json.dumps(item) + "\n" for item in gold), encoding="utf-8")
    return len(tasks)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo", required=True, help="GitHub owner/repository")
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--cache", type=Path, default=Path(".cache/github"))
    parser.add_argument("--output", type=Path, default=Path("data/tasks"))
    args = parser.parse_args()
    print(f"Wrote {build_tasks(args.repo, args.limit, args.cache, args.output)} tasks")


if __name__ == "__main__":
    main()
