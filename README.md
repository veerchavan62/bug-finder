# repo-agent

An experimental Python issue-to-patch system with a reproducible benchmark, code graph,
lexical/vector retrieval, a Docker test boundary, a bounded retry loop, and a small API.
The codebase contains the pipeline interfaces and local components; a provider-specific
LLM adapter and a validated real issue corpus still need to be configured before
benchmark scores can be reported.

## Architecture

```mermaid
flowchart LR
  Issue --> TaskBuilder --> Ingest --> Graph --> Retrieval --> Localizer --> Patcher
  Patcher --> Sandbox --> Tester
  Tester -->|pass| Report
  Tester -->|fail, attempts below 3| Debugger --> Patcher
```

## Quickstart

Use Python 3.11+, Git, and Docker. Install with `python -m pip install -e '.[dev,vectors]'`,
then run `make test` and `make lint`. Start the API and UI with `docker compose up --build`.
The API is at `http://localhost:8000`; the UI is at `http://localhost:8080`.
For live runs, configure `OPENAI_API_KEY`, `OPENAI_MODEL`, and the model's input/output
prices through `LLM_INPUT_USD_PER_MILLION` and `LLM_OUTPUT_USD_PER_MILLION`.

## Vercel hosting

The Vercel configuration builds and hosts the frontend from `frontend/`. Set
`VITE_API_BASE_URL` in the Vercel project to the public base URL of the separately
hosted Python API. Set `REPO_AGENT_CORS_ORIGINS` on that API to the Vercel site's exact
origin. The API and Docker-based test runner need a host that supports persistent
storage and Docker; they do not run as part of this static Vercel deployment.

## Benchmark workflow

1. Choose a repository from the [official GSoC organization list](https://summerofcode.withgoogle.com/programs/2026/organizations).
2. Verify its repository is primarily Python and its documented test setup uses pytest.
   One checked candidate is `ioos/ioos_qc`: IOOS appears in the 2026 GSoC program, and
   [`ioos_qc` declares pytest as a test dependency](https://github.com/ioos/ioos_qc/blob/main/pyproject.toml).
   Recheck its active test setup before building a corpus.
3. Build candidates with `python -m repo_agent.eval.build_tasks --repo owner/name --limit 30`.
4. Validate candidates with `python scripts/validate_tasks.py data/tasks/owner-name.jsonl data/tasks/owner-name.gold.jsonl`.
5. Run a configured evaluator with `python -m repo_agent.eval.run_benchmark --tasks data/tasks/owner-name.validated.jsonl --runner your_module:run_task`.

The task JSONL excludes gold patches. Evaluator-only gold data is stored separately.
The current candidate builder uses close/fix references and timeline cross references;
inspect its output and manually audit the issue/PR relationship before publishing data.
Only report metrics from validated tasks, and retain model, retrieval, budget, cost, and
time details with each result.

## Evaluation and limitations

The harness can compare no retrieval, vector, hybrid, and hybrid plus graph modes, with
and without the retry loop. The deterministic hash embedder is only a local fallback;
it does not provide semantic embeddings. Supply a semantic embedding function for a fair
vector baseline. The source parser currently uses Python's built-in AST rather than
tree-sitter. The API dispatches runs in a background task, so production use requires a
reliable worker and persistent storage. Real issues, agent providers, and benchmark
results have not been validated in this checkout, so no solve-rate claims are made.

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/EXAMPLES.md](docs/EXAMPLES.md).
