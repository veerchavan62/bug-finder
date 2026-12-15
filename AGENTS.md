# repo-agent contributor rules

- Python 3.11+, FastAPI, LangGraph, ChromaDB, NetworkX, SQLite, Docker, and pytest.
- Keep functions small, typed, and documented. Use Pydantic at API and task boundaries.
- Run `pytest -q -m 'not docker'`, `ruff check src tests`, and `mypy src` before completing a change.
- Run `pytest -q -m docker` when Docker is available.
- Never execute benchmark repository code on the host; run it only in `sandbox/`.
- Tests must use fixtures and make no network calls. Keep GitHub and model providers mocked.
- Keep provider calls behind `repo_agent.llm.client` and list dependencies in `pyproject.toml`.
- Changes to `docs/ARCHITECTURE.md` require review with downstream callers.
