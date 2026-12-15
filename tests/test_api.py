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
