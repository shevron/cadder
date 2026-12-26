# Common development commands for cadder itself. Setup: CONTRIBUTING.md.

.DEFAULT_GOAL := help
.PHONY: help develop clean check typecheck format lint test test-docs test-cpsk-core test-new-project docs-site cli-reference freecad-addon studio studio-check studio-format studio-run

PYTHON_VERSION := $(shell cat .python-version)
UV_RUN := uv run --all-extras
# processes `make test` spreads the tests over (0: all in one)
TEST_WORKERS ?= 4
FREECAD_PYTHON ?= $(or $(CADDER_FREECAD_BIN_DIR),/Applications/FreeCAD.app/Contents/Resources/bin)/python
FREECAD_MOD ?= $(HOME)/Library/Application Support/FreeCAD/v1-1/Mod

help:  ## List the available commands
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  make %-15s %s\n", $$1, $$2}'

develop:  ## Set up the development environment (.venv on pyenv's Python, all extras, CalculiX)
	pyenv install --skip-existing $(PYTHON_VERSION)
	test -d .venv || uv venv --python "$$(pyenv which python)"
	uv sync --all-extras
	$(UV_RUN) cadder fem-setup

clean:  ## Remove caches and build output; keeps .venv
	rm -rf build dist .pytest_cache .ruff_cache .mypy_cache
	find . -path ./.venv -prune -o -path ./studio-app/node_modules -prune -o -name __pycache__ -type d -exec rm -rf {} +

check: typecheck  ## Run the static code checks (ruff lint + formatting, mypy, deptry)
	$(UV_RUN) ruff check .
	$(UV_RUN) ruff format --check .
	$(UV_RUN) deptry .

typecheck:  ## Run the type checks (mypy)
	$(UV_RUN) mypy

format:  ## Re-format the code (ruff format)
	$(UV_RUN) ruff format .

lint:  ## Run ruff linting and apply its automatic fixes
	$(UV_RUN) ruff check --fix .

test:  ## Run the tests (pytest, on the fixture project; TEST_WORKERS=0: not in parallel)
	$(UV_RUN) python -m pytest -n $(TEST_WORKERS) --dist worksteal

test-docs:  ## Run only the tests of the documentation, the RFCs and the Claude Code plugin
	$(UV_RUN) python -m pytest tests/test_documentation.py tests/test_claude_plugin.py

test-cpsk-core:  ## Run cpsk_core's tests on FreeCAD's Python 3.11 (FREECAD_PYTHON=...), the oldest it supports
	PYTHONPATH=src uv run --no-project --python "$(FREECAD_PYTHON)" --with pytest \
		python -m pytest tests/test_cpsk_core.py --noconftest -p no:cacheprovider

test-new-project:  ## Check and test a new project (cadder init) on the newest packages it can install, not uv.lock's
	folder=$$(mktemp -d) && $(UV_RUN) cadder init "$$folder/widget" --cadder-path . && \
		cd "$$folder/widget" && git init --quiet && uv sync && uv run cadder check && $(MAKE) check test

docs-site:  ## Build the documentation site, warnings as errors (docs -> build/docs-site/index.html)
	$(UV_RUN) --group site sphinx-build --fail-on-warning --keep-going --quiet --jobs auto \
		--doctree-dir build/docs-site-doctrees docs build/docs-site

cli-reference:  ## Write docs/reference/cli.md from the commands' help
	$(UV_RUN) python docs/cli_reference.py

freecad-addon:  ## Link the CPSK FreeCAD addon into FreeCAD's Mod folder (FREECAD_MOD=...); restart FreeCAD after
	mkdir -p "$(FREECAD_MOD)"
	@if [ -e "$(FREECAD_MOD)/CPSK" ] && [ ! -L "$(FREECAD_MOD)/CPSK" ]; then \
		echo "$(FREECAD_MOD)/CPSK exists and is not a link; remove it first" >&2; exit 1; fi
	ln -sfn "$(CURDIR)/freecad-addon/CPSK" "$(FREECAD_MOD)/CPSK"

studio:  ## Build cadder studio's front end and the diff report's page (needs Node.js; studio-app -> src/cadder/studio/static)
	cd studio-app && npm ci && npm run build

studio-check:  ## Run the checks of the studio's front end (Prettier, Oxlint, types, tests; needs Node.js)
	cd studio-app && npm ci && npm run check

studio-format:  ## Re-format the studio's front end (Prettier; needs Node.js)
	cd studio-app && npm ci && npm run format

studio-run: studio  ## Build and start cadder studio on the fixture project (http://127.0.0.1:8766/)
	cd tests/fixture && PYTHONPATH=src $(UV_RUN) --project ../.. cadder studio
