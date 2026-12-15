from fastapi.testclient import TestClient

from repo_agent.api import app as api_module
from repo_agent.api.app import create_app


def test_repo_and_run_routes(tmp_path, monkeypatch) -> None:
    def finish_index(engine, repo_id, data_root):
        from sqlalchemy.orm import Session
        with Session(engine) as db:
            record = db.get(api_module.RepoRecord, repo_id)
            record.status = "ready"
            record.commit = "abcdef1234567"
            db.commit()

    def finish_run(engine, params, data_root):
        from sqlalchemy.orm import Session
        with Session(engine) as db:
            record = db.get(api_module.RunRecord, params[0])
            record.status = "completed"
            record.report = "{}"
            db.commit()

    monkeypatch.setattr(api_module, "_index_repository", finish_index)
    monkeypatch.setattr(api_module, "_run_agent", finish_run)
    client = TestClient(create_app(f"sqlite:///{tmp_path / 'test.db'}"))
    repo = client.post("/repos", json={"url": "https://github.com/example/repo"})
    assert repo.status_code == 202
    repo_id = repo.json()["id"]
    assert client.get(f"/repos/{repo_id}/status").status_code == 200
    run = client.post(f"/repos/{repo_id}/ask", json={"issue_text": "Fix empty input", "fail_tests": ["tests/test_input.py"]})
    assert run.status_code == 202
    assert client.get(f"/runs/{run.json()['run_id']}").status_code == 200


def test_analysis_api_persists_stages_and_accepts_url_only(tmp_path, monkeypatch) -> None:
    from repo_agent.agents import discovery

    def finish_analysis(repo_url, ref, issue_number, focus_text, *, workspace_root, on_update,
                        provider=None, agent_runner=None, baseline_runner=None):
        del repo_url, ref, issue_number, focus_text, workspace_root, provider, agent_runner, baseline_runner
        on_update("cloning", "running", [], None)
        finding = {"finding_id": "finding-1", "title": "Known failing test", "status": "could not fix"}
        on_update("reporting", "completed", [finding], "No verified patch.")
        return {"status": "completed", "stage": "reporting", "findings": [finding],
                "commit": "abcdef1234567", "message": "No verified patch."}

    monkeypatch.setattr(discovery, "run_discovery", finish_analysis)
    client = TestClient(create_app(f"sqlite:///{tmp_path / 'analysis.db'}"))

    created = client.post("/analyses", json={"repo_url": "https://github.com/example/repo"})
    assert created.status_code == 202
    analysis_id = created.json()["analysis_id"]
    response = client.get(f"/analyses/{analysis_id}")
    assert response.status_code == 200
    assert response.json()["status"] == "completed"
    assert response.json()["stage"] == "reporting"
    assert response.json()["findings"][0]["title"] == "Known failing test"
    assert client.get(f"/analyses/{analysis_id}/events").headers["content-type"].startswith(
        "text/event-stream")


def test_analysis_rejects_non_github_url(tmp_path) -> None:
    client = TestClient(create_app(f"sqlite:///{tmp_path / 'invalid.db'}"))

    response = client.post("/analyses", json={"repo_url": "https://example.com/repo"})

    assert response.status_code == 422

