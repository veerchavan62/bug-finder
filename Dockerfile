FROM python:3.11.11-slim-bookworm
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir '.[dev,vectors]'
EXPOSE 8000
CMD ["sh", "-c", "uvicorn repo_agent.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]

