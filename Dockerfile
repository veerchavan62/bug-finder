FROM python:3.11.11-slim-bookworm
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir '.[vectors]'
EXPOSE 8000
CMD ["sh", "-c", "uvicorn repo_agent.api.app:app --host 0.0.0.0 --port ${PORT:-8000}"]
