.PHONY: install dev test update clean-data lint

install:
	pip install -e .

dev:
	pip install -e ".[dev]"

test:
	pytest -q

# Incremental pull + clean (requires EDGAR_USER_AGENT and network access to SEC).
update:
	edgarpull -v update

# Remove the local warehouse and caches (does NOT touch source).
clean-data:
	rm -rf data exports

lint:
	python -m py_compile edgarpull/*.py
