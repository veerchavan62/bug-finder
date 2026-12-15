"""Shared, validated data contracts for tasks and agent runs."""

from pathlib import PurePosixPath, PureWindowsPath

from pydantic import AnyUrl, BaseModel, ConfigDict, Field, field_validator


class Task(BaseModel):
    """A reproducible bug-fixing task at a pinned repository revision."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    task_id: str | None = None
    repo_url: AnyUrl
    base_commit: str = Field(min_length=7)
    issue_text: str = Field(min_length=1)
    fail_tests: list[str] = Field(default_factory=list)
    pass_tests: list[str] = Field(default_factory=list)

    @field_validator("repo_url")
    @classmethod
    def supported_repository_scheme(cls, value: AnyUrl) -> AnyUrl:
        if value.scheme not in {"https", "http", "file"}:
            raise ValueError("Repository URL must use HTTP(S) or file for local fixtures")
        if value.username or value.password:
            raise ValueError("Repository URLs may not contain embedded credentials")
        if value.query or value.fragment:
            raise ValueError("Repository URLs may not contain query strings or fragments")
        return value

    @field_validator("fail_tests", "pass_tests")
    @classmethod
    def safe_test_ids(cls, value: list[str]) -> list[str]:
        for item in value:
            if not item.strip() or item.startswith("-") or any(char in item for char in "\r\n\0"):
                raise ValueError("Test IDs must be non-empty pytest node IDs, not command options")
            path = item.split("::", maxsplit=1)[0]
            posix_path, windows_path = PurePosixPath(path), PureWindowsPath(path)
            if (".." in posix_path.parts or ".." in windows_path.parts
                    or posix_path.is_absolute() or windows_path.is_absolute() or windows_path.drive):
                raise ValueError("Test IDs may not escape the repository")
        return value


class Patch(BaseModel):
    """A unified diff and the workspace-relative paths it touches."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    diff: str
    files: list[str] = Field(default_factory=list)


class TestResult(BaseModel):
    """Outcome of running a selected test set."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    passed: bool
    failed: list[str] = Field(default_factory=list)
    output: str = ""


class RunReport(BaseModel):
    """User-facing summary of one agent run."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str = Field(min_length=1)
    task: Task
    status: str = Field(pattern=r"^(completed|failed)$")
    attempts: int = Field(ge=0)
    patch: Patch | None = None
    test_result: TestResult | None = None
    explanation: str = ""
    trace: list[dict[str, object]] = Field(default_factory=list)
