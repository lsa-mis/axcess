.PHONY: real-pages skills-check help site site-install site-dev site-check site-test setup run run-stable serve protected-maintenance test test-unit test-integration test-ui quality-gate detection-evals suggest-eval lint lint-fix typecheck migrate migrate-rollback fetch-models fixture-site a11y-check clean frontend-install frontend-lint frontend-build frontend-dev alfa-install desktop-install desktop-setup desktop-run desktop-test desktop-backend desktop-browsers desktop-ocr desktop-package

PY := uv run
DB := data/audit.db
MIGRATIONS := src/audit/db/migrations
FRONTEND := src/audit/web/frontend
FRONTEND_DEPS := $(FRONTEND)/node_modules/.package-lock.json
ALFA_RUNNER := src/audit/alfa_runner
# The agent skills' own tests. `make lint`, `make test` and CI leave them out;
# `make skills-check` runs them (AGENTS.md, "Agent skills", rule 7).
SKILL_TESTS := $(wildcard tests/*/test_skill_*.py)
DESKTOP := desktop
HOST ?= 127.0.0.1
PORT ?= 8765

help:
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  %-20s %s\n", $$1, $$2}' $(MAKEFILE_LIST)

SITE_DEPS := site/node_modules/.package-lock.json

$(SITE_DEPS): site/package-lock.json
	cd site && npm ci

site-install: $(SITE_DEPS) ## Install the public site's locked npm packages (Astro, Starlight)

site: $(SITE_DEPS) ## Build the public site into site/dist (exports coverage data first)
	$(PY) python site/export_data.py
	cd site && npm run build

site-dev: $(SITE_DEPS) ## Serve the public site with live reload on 127.0.0.1:4321
	$(PY) python site/export_data.py
	cd site && npm run dev

site-check: $(SITE_DEPS) ## Type-check the public site's pages and components (astro check)
	$(PY) python site/export_data.py
	cd site && npm run check

site-test: site ## Build the public site and run its tests (structure, links, axe, no-JavaScript)
	AXCESS_SITE_REQUIRED=1 $(PY) pytest tests/public_site

setup: ## Install deps, Playwright chromium, and prepare data dirs
	uv sync
	uv run playwright install chromium
	mkdir -p data/blobs data/logs
	@echo "Setup complete. Run 'make migrate' then 'make fetch-models'."

migrate: ## Apply database migrations
	mkdir -p data
	$(PY) yoyo apply --database sqlite:///$(DB) --batch $(MIGRATIONS)

migrate-rollback: ## Roll back the last migration
	$(PY) yoyo rollback --database sqlite:///$(DB) --batch $(MIGRATIONS)

fetch-models: ## Pull VLM models via Ollama (qwen3-vl:2b-instruct, moondream:2b)
	@command -v ollama >/dev/null 2>&1 || { echo "ollama not installed; see https://ollama.com"; exit 1; }
	ollama pull qwen3-vl:2b-instruct || true
	ollama pull moondream:2b || true

fetch-analyzer-models: ## Pull every model the analyzer_models.yaml recommends (required + recommended tiers)
	@command -v ollama >/dev/null 2>&1 || { echo "ollama not installed; see https://ollama.com"; exit 1; }
	@$(PY) python -c "from audit.analyzer.model_registry import all_fetch_tags; [print(t) for t in all_fetch_tags()]" \
		| while read tag; do echo ">>> ollama pull $$tag"; ollama pull "$$tag" || true; done

list-analyzer-models: ## Print the model recommendation matrix (per criterion)
	@$(PY) python -m audit.analyzer.model_registry_dump

fixture-site: ## Serve tests/fixtures/site on :8000 for crawler tests
	$(PY) python scripts/run_fixture_site.py

run: ## Start the review UI on http://$(HOST):$(PORT) (local dev, auto-reload)
	$(PY) uvicorn audit.web.server:app --host $(HOST) --port $(PORT) --reload

run-stable: ## Start the local review UI without reloads (safe for long login scans)
	$(PY) uvicorn audit.web.server:app --host $(HOST) --port $(PORT)

# SERVE_HOST defaults to 0.0.0.0 so other devices on your LAN / Tailscale
# net can reach it. Set AUDIT_ACCESS_TOKEN first — see docs/hosting.md.
SERVE_HOST ?= 0.0.0.0
serve: ## Host for LAN/Tailscale: no reload, binds 0.0.0.0 (set AUDIT_ACCESS_TOKEN!)
	@if [ -z "$$AUDIT_ACCESS_TOKEN" ]; then \
	  echo "WARNING: AUDIT_ACCESS_TOKEN is unset — the instance will be open to"; \
	  echo "         anyone who can reach $(SERVE_HOST):$(PORT). See docs/hosting.md."; \
	  echo "         Export a token, e.g.: export AUDIT_ACCESS_TOKEN=$$(openssl rand -hex 16)"; \
	  echo ""; \
	fi
	$(PY) uvicorn audit.web.server:app --host $(SERVE_HOST) --port $(PORT)

protected-maintenance: ## Run required managed-KMS retention cleanup for protected reports
	$(PY) audit protected-maintenance

frontend-install: $(FRONTEND_DEPS) ## Install React SPA dependencies when needed

$(FRONTEND_DEPS): $(FRONTEND)/package.json $(FRONTEND)/package-lock.json
	cd $(FRONTEND) && npm ci

frontend-lint: ## Run JSX accessibility and React lint rules
	cd $(FRONTEND) && npm run lint

frontend-build: frontend-install ## Build the React SPA into dist/ (served by FastAPI at /app/)
	cd $(FRONTEND) && npm run build

frontend-dev: ## Run Vite dev server on :5173 (proxies /api to FastAPI)
	cd $(FRONTEND) && npm run dev

alfa-install: ## Install the optional, pinned Siteimprove Alfa local runner
	cd $(ALFA_RUNNER) && npm ci

# npm 12 refuses git-sourced dependencies by default (allow-git=none). Forge's
# @electron/rebuild pulls @electron/node-gyp from a git URL, and because that is
# a transitive dep the narrower --allow-git=root does not cover it. The flag is
# kept here, on the one command that needs it, rather than in a desktop/.npmrc
# that would relax the rule for every npm invocation in that directory.
# Electron 43 also ships no postinstall, so its binary must be fetched by hand;
# without this the shell installs "successfully" and then cannot launch.
desktop-install: ## Install the Electron desktop-shell dependencies
	cd $(DESKTOP) && npm ci --allow-git=all
	cd $(DESKTOP) && node node_modules/electron/install.js

desktop-setup: frontend-install alfa-install desktop-install ## Prepare desktop development
	uv sync --group desktop

desktop-run: frontend-build desktop-install ## Start Axcess as a desktop application
	cd $(DESKTOP) && npm start

desktop-test: ## Run desktop launcher and migration tests
	cd $(DESKTOP) && npm test
	$(PY) pytest tests/unit/test_desktop_server.py tests/unit/test_alfa_scan_engine.py

desktop-backend: frontend-build alfa-install ## Bundle the Python/React/Alfa backend sidecar
	uv sync --group desktop
	$(PY) pyinstaller --clean --noconfirm --distpath $(DESKTOP)/backend-dist --workpath build/desktop-pyinstaller $(DESKTOP)/backend.spec

desktop-browsers: ## Bundle the platform-matched Chromium used by Playwright
	PLAYWRIGHT_BROWSERS_PATH="$(CURDIR)/$(DESKTOP)/playwright-browsers" $(PY) playwright install chromium

desktop-ocr: ## Bundle the platform-matched relocatable Tesseract OCR runtime
ifeq ($(OS),Windows_NT)
	powershell -NoProfile -ExecutionPolicy Bypass -File "$(DESKTOP)/scripts/bundle-tesseract-windows.ps1"
else ifeq ($(shell uname -s),Linux)
	$(DESKTOP)/scripts/bundle-tesseract-linux.sh
else
	$(DESKTOP)/scripts/bundle-tesseract-macos.sh
endif

desktop-package: desktop-install desktop-backend desktop-browsers desktop-ocr ## Build this platform's installer
ifeq ($(OS),Windows_NT)
	cd $(DESKTOP) && npm run make:windows
else ifeq ($(shell uname -s),Linux)
	cd $(DESKTOP) && npm run make:linux
else
	cd $(DESKTOP) && npm run make
endif

test: ## Run full test suite
	$(PY) pytest

test-unit: ## Run unit tests only
	$(PY) pytest tests/unit

test-integration: ## Run integration tests only
	$(PY) pytest tests/integration -m integration

real-pages: ## Score the form error and document checks on their labelled real pages and files (visits outside sites)
	AXCESS_REAL_PAGES=1 $(PY) pytest tests/real_pages -s -p no:randomly

skills-check: frontend-build ## Lint and test the agent skills in skills/ (not part of lint, test or CI: run it before you change a skill or move its pinned version)
	$(PY) ruff check skills $(SKILL_TESTS)
	$(PY) ruff format --check skills $(SKILL_TESTS)
	AXCESS_SKILL_TESTS=1 $(PY) pytest $(SKILL_TESTS)

test-ui: ## Run UI tests (Playwright + axe-core)
	$(PY) pytest tests/ui -m ui

quality-gate: ## Enforce the versioned labeled detector precision gate (<5% corpus FDR)
	$(PY) python -m audit.quality_benchmark tests/quality/corpora/detection_precision_v1.json
	$(PY) pytest tests/quality

detection-evals: ## Evaluate detector efficacy plus evidence-path efficiency and scale
	$(PY) python -m audit.detection_evals \
		--config tests/quality/detection_eval_config.json \
		--output-dir artifacts/detection-evals

suggest-eval: ## Measure AI fix suggestions on sample cases (needs Ollama + the suggestion model)
	$(PY) python -m audit.suggest.evals

a11y-check: ## Run axe-core accessibility checks against the UI
	$(PY) pytest tests/ui -m ui -k axe

lint: ## Check lint + format
	$(PY) ruff check src tests scripts
	$(PY) ruff format --check src tests scripts
	cd $(FRONTEND) && npm run lint

lint-fix: ## Apply lint + format fixes
	$(PY) ruff check --fix src tests scripts
	$(PY) ruff format src tests scripts
	cd $(FRONTEND) && npm run lint:fix

typecheck: site-check ## Run mypy strict on src/, and type-check the frontend and public site
	$(PY) mypy
	cd $(FRONTEND) && npm run typecheck

clean: ## Remove database and blob storage (irreversible)
	rm -rf data/audit.db data/audit.db-wal data/audit.db-shm data/blobs data/logs
