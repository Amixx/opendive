.PHONY: check check-agent check-host

check: check-agent check-host

check-agent:
	cd agent && uv run ruff check src tests
	cd agent && uv run ruff format --check src tests
	cd agent && uv run mypy src
	cd agent && uv run vulture
	cd agent && uv run deptry .
	cd agent && uv run pytest -q

check-host:
	cd host && ./build.sh
