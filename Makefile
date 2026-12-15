.PHONY: test test-docker lint

test:
	python -m pytest -q -m "not docker"

test-docker:
	python -m pytest -q -m docker

lint:
	python -m ruff check src tests
	python -m mypy src
