FROM python:3.11.11-slim-bookworm
RUN useradd --create-home --uid 10001 runner
WORKDIR /workspace
USER 10001:10001
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
