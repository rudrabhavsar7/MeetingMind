# ===========================================================================
# MeetingMind — Root Makefile
#
# Orchestrates lint, typecheck, test, format, and build across all apps.
# Run `make help` for the full list.
# ===========================================================================

.DEFAULT_GOAL := help
SHELL := /bin/bash

# ---- Paths ---------------------------------------------------------------
BACKEND  := apps/backend
FRONTEND := apps/frontend
EXTENSION := apps/extension

# ---- Convenience ----------------------------------------------------------
.PHONY: help
help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*##' $(MAKEFILE_LIST) | \
	  awk 'BEGIN {FS = ":.*## "}; {printf "  \033[36m%-22s\033[0m %s\n", $$1, $$2}'

# ===========================================================================
# Lint
# ===========================================================================
.PHONY: lint lint-backend lint-frontend lint-extension

lint: lint-backend lint-frontend lint-extension ## Lint all projects

lint-backend: ## Ruff lint + format check
	cd $(BACKEND) && poetry run ruff check . && poetry run ruff format --check .

lint-frontend: ## ESLint (Next.js)
	cd $(FRONTEND) && npm run lint

lint-extension: ## ESLint (Extension)
	cd $(EXTENSION) && npm run lint

# ===========================================================================
# Type-check
# ===========================================================================
.PHONY: typecheck typecheck-backend typecheck-frontend typecheck-extension

typecheck: typecheck-backend typecheck-frontend typecheck-extension ## Type-check all projects

typecheck-backend: ## MyPy strict
	cd $(BACKEND) && poetry run mypy app

typecheck-frontend: ## tsc --noEmit
	cd $(FRONTEND) && npm run typecheck

typecheck-extension: ## tsc --noEmit
	cd $(EXTENSION) && npm run typecheck

# ===========================================================================
# Test
# ===========================================================================
.PHONY: test test-backend

test: test-backend ## Run all tests

test-backend: ## pytest
	cd $(BACKEND) && poetry run pytest --tb=short -q

# ===========================================================================
# Format (auto-fix)
# ===========================================================================
.PHONY: format format-backend

format: format-backend ## Auto-format all projects

format-backend: ## Ruff format + isort
	cd $(BACKEND) && poetry run ruff format . && poetry run ruff check --fix .

# ===========================================================================
# Build
# ===========================================================================
.PHONY: build build-frontend build-extension

build: build-frontend build-extension ## Build all frontend artifacts

build-frontend: ## Next.js production build
	cd $(FRONTEND) && npm run build

build-extension: ## Vite extension build
	cd $(EXTENSION) && npm run build

# ===========================================================================
# All checks (mirrors CI)
# ===========================================================================
.PHONY: ci
ci: lint typecheck test build ## Run the full CI check suite locally

# ===========================================================================
# Docker Compose
# ===========================================================================
.PHONY: demo-up demo-url demo-seed demo-down demo-rotate-password env up up-prod up-gpu down destroy ps logs migrate seed docker-build

env: ## Create .env with generated secrets (never overwrites an existing one)
	@./scripts/init-env.sh

.env:
	@./scripts/init-env.sh

up: .env ## Build and start the whole stack (dev profile), wait until every service is healthy
	./scripts/compose-up.sh
	@echo
	@echo "MeetingMind is up: $$(grep -E '^MEETINGMIND_PUBLIC_URL=' .env | cut -d= -f2)"

up-prod: .env ## Same stack without docker-compose.override.yml (no dev ports, no hot reload)
	./scripts/compose-up.sh -f docker-compose.yml

up-gpu: .env ## Build the backend with CUDA PyTorch and run Whisper on the GPU
	TORCH_VARIANT=cu126 MEETINGMIND_STT_DEVICE=cuda ./scripts/compose-up.sh

demo-up: ## Public demo: slim images, Groq, Cloudflare Tunnel; prints the URL (see DEPLOYMENT.md)
	@./scripts/demo.sh up

demo-url: ## Show the demo's current public address and check that it works
	@./scripts/demo.sh url

demo-seed: ## Add real meetings from public-domain audio to the running demo
	@./scripts/demo.sh seed

demo-down: ## Stop the demo (its data is kept)
	@./scripts/demo.sh down

demo-rotate-password: ## Give the demo viewer a new password and sign out its sessions
	@./scripts/demo.sh rotate

down: ## Stop all services (data volumes are kept)
	docker compose down

destroy: ## Stop everything AND delete all data volumes (asks for confirmation)
	@read -r -p "This deletes the database, recordings and model caches. Type 'yes' to continue: " a && [ "$$a" = yes ]
	docker compose down -v

ps: ## Show service status and health
	docker compose ps -a

logs: ## Tail service logs
	docker compose logs -f --tail=100

migrate: ## Re-run Alembic migrations (they also run automatically on `make up`)
	docker compose run --rm migrate

seed: ## Re-run the (idempotent) first-run seed
	docker compose run --rm seed

docker-build: ## Build all Docker images
	docker compose build
