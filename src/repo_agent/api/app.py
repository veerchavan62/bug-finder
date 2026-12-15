"""FastAPI service for repository indexing, queued runs, and result streaming."""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, HttpUrl, field_validator
from sqlalchemy import DateTime, Engine, String, Text, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


class RepoRecord(Base):
    __tablename__ = "repos"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    url: Mapped[str] = mapped_column(String, unique=True)
    status: Mapped[str] = mapped_column(String, default="queued")
    commit: Mapped[str | None] = mapped_column(String, nullable=True)
    local_path: Mapped[str | None] = mapped_column(String, nullable=True)


class RunRecord(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    repo_id: Mapped[str] = mapped_column(String)
    issue_text: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String, default="queued")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=lambda: datetime.now(timezone.utc))
    report: Mapped[str] = mapped_column(Text, default="{}")


class AnalysisRecord(Base):
    __tablename__ = "analyses"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    repo_url: Mapped[str] = mapped_column(String)
    ref: Mapped[str | None] = mapped_column(String, nullable=True)
    issue_number: Mapped[int | None] = mapped_column(nullable=True)
    focus_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String, default="queued")
    stage: Mapped[str] = mapped_column(String, default="queued")
    stages: Mapped[str] = mapped_column(Text, default="[]")
    findings: Mapped[str] = mapped_column(Text, default="[]")
    commit: Mapped[str | None] = mapped_column(String, nullable=True)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnalyzeRequest(BaseModel):
    repo_url: HttpUrl
    ref: str | None = Field(default=None, max_length=256)
    issue_number: int | None = Field(default=None, ge=1)
    focus_text: str | None = Field(default=None, max_length=4_000)

    @field_validator("repo_url")
    @classmethod
    def github_only(cls, value: HttpUrl) -> HttpUrl:
        if value.scheme != "https" or value.host not in {"github.com", "www.github.com"}:
            raise ValueError("Enter a valid GitHub repository URL")
        if value.username or value.password or value.query or value.fragment:
            raise ValueError("Repository URLs may not contain credentials, query strings, or fragments")
        if len(value.path.strip("/").split("/")) != 2:
            raise ValueError("Use a repository URL in the form https://github.com/owner/repository")
        return value

    @field_validator("ref")
    @classmethod
    def safe_ref(cls, value: str | None) -> str | None:
        if value and (value.startswith("-") or any(char in value for char in "\r\n\0")):
            raise ValueError("Enter a valid branch or ref")
        return value


class AddRepo(BaseModel):
    url: HttpUrl

    @field_validator("url")
    @classmethod
    def github_only(cls, value: HttpUrl) -> HttpUrl:
        if value.host not in {"github.com", "www.github.com"}:
            raise ValueError("Only GitHub repository URLs are supported")
        if value.username or value.password:
            raise ValueError("Repository URLs may not contain embedded credentials")
        if value.query or value.fragment:
            raise ValueError("Repository URLs may not contain query strings or fragments")
        return value


class Ask(BaseModel):
    issue_text: str = Field(min_length=1)
    fail_tests: list[str] = Field(min_length=1)
    pass_tests: list[str] = Field(default_factory=list)


def create_app(database_url: str | None = None) -> FastAPI:
    app = FastAPI(title="repo-agent API")
    allowed_origins = [origin.strip() for origin in os.getenv("REPO_AGENT_CORS_ORIGINS", "").split(",") if origin.strip()]
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type"],
        )
    db_url = database_url or os.environ.get("REPO_AGENT_DATABASE") or "sqlite:///./repo_agent.db"
    engine = create_engine(db_url, connect_args={"check_same_thread": False} if db_url.startswith("sqlite") else {})
    Base.metadata.create_all(engine)
    data_root = Path(os.getenv("REPO_AGENT_DATA", "data"))

    def session() -> Session:
        return Session(engine)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/analyses", status_code=202)
    def create_analysis(body: AnalyzeRequest, background: BackgroundTasks) -> dict[str, str]:
        analysis_id = str(uuid4())
        with session() as db:
            db.add(AnalysisRecord(id=analysis_id, repo_url=str(body.repo_url).rstrip("/"),
                                  ref=body.ref, issue_number=body.issue_number,
                                  focus_text=body.focus_text, status="queued", stage="queued"))
            db.commit()
        background.add_task(_run_analysis, engine, analysis_id, data_root)
        return {"analysis_id": analysis_id}

    @app.get("/analyses/{analysis_id}")
    def get_analysis(analysis_id: str) -> dict[str, object]:
        with session() as db:
            record = db.get(AnalysisRecord, analysis_id)
            if not record:
                raise HTTPException(404, "Analysis not found")
            return _analysis_payload(record)

    @app.get("/analyses/{analysis_id}/events")
    def analysis_events(analysis_id: str) -> StreamingResponse:
        with session() as db:
            if not db.get(AnalysisRecord, analysis_id):
                raise HTTPException(404, "Analysis not found")

        def stream() -> Iterator[str]:
            while True:
                with session() as db:
                    record = db.get(AnalysisRecord, analysis_id)
                    if not record:
                        break
                    yield f"data: {json.dumps(_analysis_payload(record))}\n\n"
                    if record.status in {"completed", "unsupported", "failed"}:
                        break
                time.sleep(1)

        return StreamingResponse(stream(), media_type="text/event-stream")

    @app.post("/repos", status_code=202)
    def add_repo(body: AddRepo, background: BackgroundTasks) -> dict[str, str]:
        with session() as db:
            found = db.scalar(select(RepoRecord).where(RepoRecord.url == str(body.url)))
            if found:
                if found.status != "failed":
                    return {"id": found.id, "status": found.status}
                repo_id = found.id
                found.status = "indexing"
                found.commit = None
                found.local_path = None
            else:
                repo_id = str(uuid4())
                db.add(RepoRecord(id=repo_id, url=str(body.url), status="indexing"))
            db.commit()
        background.add_task(_index_repository, engine, repo_id, data_root)
        return {"id": repo_id, "status": "indexing"}

    @app.get("/repos/{repo_id}/status")
    def repo_status(repo_id: str) -> dict[str, str]:
        with session() as db:
            record = db.get(RepoRecord, repo_id)
            if not record:
                raise HTTPException(404, "Repository not found")
            return {"id": record.id, "status": record.status}

    @app.post("/repos/{repo_id}/ask", status_code=202)
    def ask(repo_id: str, body: Ask, background: BackgroundTasks) -> dict[str, str]:
        with session() as db:
            repo = db.get(RepoRecord, repo_id)
            if not repo:
                raise HTTPException(404, "Repository not found")
            if repo.status != "ready" or not repo.commit:
                raise HTTPException(409, "Repository indexing is not complete")
            run = RunRecord(id=str(uuid4()), repo_id=repo_id, issue_text=body.issue_text)
            db.add(run)
            db.commit()
            params = (run.id, repo.commit, repo.url, body.issue_text, body.fail_tests, body.pass_tests)
        background.add_task(_run_agent, engine, params, data_root)
        return {"run_id": params[0], "status": "queued"}

    @app.get("/runs/{run_id}")
    def get_run(run_id: str) -> dict[str, object]:
        with session() as db:
            run = db.get(RunRecord, run_id)
            if not run:
                raise HTTPException(404, "Run not found")
            return {"run_id": run.id, "status": run.status, "issue_text": run.issue_text,
                    "report": json.loads(run.report)}

    @app.get("/runs/{run_id}/events")
    def run_events(run_id: str) -> StreamingResponse:
        with session() as db:
            if not db.get(RunRecord, run_id):
                raise HTTPException(404, "Run not found")

        def stream() -> Iterator[str]:
            while True:
                with session() as db:
                    run = db.get(RunRecord, run_id)
                    if not run:
                        break
                    yield f"data: {json.dumps({'run_id': run_id, 'status': run.status})}\n\n"
                    if run.status in {"completed", "failed"}:
                        break
                time.sleep(1)

        return StreamingResponse(stream(), media_type="text/event-stream")

    return app


def _index_repository(engine: Engine, repo_id: str, data_root: Path) -> None:
    """Clone source, build local indexes, and record indexing outcome."""
    from repo_agent.graph.builder import build_graph
    from repo_agent.graph.store import GraphStore
    from repo_agent.retrieval.chunker import chunk_repository
    from repo_agent.retrieval.embed_index import ChromaIndex

    with Session(engine) as db:
        record = db.get(RepoRecord, repo_id)
        if not record:
            return
        repo_url = record.url
    target = data_root / "repos" / repo_id
    commit: str | None = None
    error: str | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            shutil.rmtree(target)
        subprocess.run(["git", "clone", "--depth", "1", repo_url, str(target)],
                       check=True, capture_output=True, text=True, timeout=300)
        commit = subprocess.run(["git", "-C", str(target), "rev-parse", "HEAD"],
                                check=True, capture_output=True, text=True, timeout=30).stdout.strip()
        graph = build_graph(target)
        GraphStore(data_root / "graphs").save(repo_url, commit, graph)
        ChromaIndex(data_root / "vectors" / repo_id).add(chunk_repository(target))
        status = "ready"
    except Exception as failure:
        logger.exception("Repository indexing failed for %s", repo_id)
        if isinstance(failure, subprocess.CalledProcessError):
            logger.error("Indexing command output: %s", failure.stderr or failure.stdout)
        status = "failed"
        error = str(failure)[:4000]
    with Session(engine) as db:
        record = db.get(RepoRecord, repo_id)
        if record:
            record.status = status
            record.commit = commit if status == "ready" else None
            record.local_path = str(target) if status == "ready" else None
            db.commit()
    if error:
        (data_root / "index-errors").mkdir(parents=True, exist_ok=True)
        (data_root / "index-errors" / f"{repo_id}.txt").write_text(error, encoding="utf-8")


def _analysis_payload(record: AnalysisRecord) -> dict[str, object]:
    return {"analysis_id": record.id, "repo_url": record.repo_url, "ref": record.ref,
            "status": record.status, "stage": record.stage,
            "stages": json.loads(record.stages), "findings": json.loads(record.findings),
            "commit": record.commit, "message": record.message}


def _run_analysis(engine: Engine, analysis_id: str, data_root: Path) -> None:
    from repo_agent.agents.discovery import run_discovery

    with Session(engine) as db:
        record = db.get(AnalysisRecord, analysis_id)
        if not record:
            return
        args = (record.repo_url, record.ref, record.issue_number, record.focus_text)

    def persist(stage: str, status: str, findings: list[dict[str, Any]],
                message: str | None) -> None:
        with Session(engine) as db:
            record = db.get(AnalysisRecord, analysis_id)
            if not record:
                return
            history = json.loads(record.stages)
            if not history or history[-1].get("name") != stage:
                if history and history[-1].get("status") == "running":
                    history[-1]["status"] = "complete"
                history.append({"name": stage, "status": "running" if status == "running" else status})
            elif status != "running":
                history[-1]["status"] = status
            record.stage = stage
            record.status = "running" if status == "running" else status
            record.stages = json.dumps(history)
            record.findings = json.dumps(findings)
            record.message = message
            db.commit()

    try:
        result = run_discovery(*args, workspace_root=data_root / "analyses", on_update=persist)
        with Session(engine) as db:
            record = db.get(AnalysisRecord, analysis_id)
            if record:
                record.status = str(result.get("status", "failed"))
                record.stage = str(result.get("stage", "reporting"))
                record.findings = json.dumps(result.get("findings", []))
                record.commit = result.get("commit")
                record.message = result.get("message")
                db.commit()
    except Exception as error:
        logger.exception("Analysis failed for %s", analysis_id)
        persist("reporting", "failed", [], str(error)[-4_000:])


def _run_agent(engine: Engine, params: tuple[str, str, str, str, list[str], list[str]], data_root: Path) -> None:
    run_id, commit, repo_url, issue_text, fail_tests, pass_tests = params
    with Session(engine) as db:
        record = db.get(RunRecord, run_id)
        if not record:
            return
        record.status = "running"
        db.commit()
    try:
        from repo_agent.models import Task
        from repo_agent.run import run_one
        task = Task(repo_url=repo_url, base_commit=commit, issue_text=issue_text,
                    fail_tests=fail_tests, pass_tests=pass_tests)
        run_dir = run_one(task, run_root=data_root / "runs")
        details: dict[str, Any] = {"patch": (run_dir / "patch.diff").read_text(encoding="utf-8"),
                   "trace": json.loads((run_dir / "trace.json").read_text(encoding="utf-8")),
                   "report": (run_dir / "report.md").read_text(encoding="utf-8")}
        status = "completed" if details["trace"]["trace"]["status"] == "completed" else "failed"
    except Exception as error:
        details = {"error": str(error)}
        status = "failed"
    with Session(engine) as db:
        record = db.get(RunRecord, run_id)
        if record:
            record.status = status
            record.report = json.dumps(details)
            db.commit()


app = create_app()

