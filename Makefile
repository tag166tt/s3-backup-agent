.PHONY: help init sync lock lint black isort flake8 doc

help:
	@sed -ne '/@sed/!s/## //p' $(MAKEFILE_LIST)

init: ## Initialize Python project environment using uv
	python -m pip install --upgrade pip
	python -m pip install --upgrade uv
	uv sync --frozen

sync: ## Sync dependencies from uv.lock (use --frozen for reproducibility)
	uv sync --frozen

lock: ## Update uv.lock from pyproject.toml (dependency resolution)
	uv lock

lint: black isort flake8 ## Apply successively commands black, isort and flake8

black: ## Apply Black linter in place
	uv run black .

isort: ## Sort imports in Python files in place
	uv run isort .

flake8: ## Run flake8 checks
	uv run flake8

doc: ## Generate Sphinx documentation
	uv run make -C doc html

clean: ## Remove local virtual environment(s)
	rm -rf .venv
