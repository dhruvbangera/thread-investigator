.DEFAULT_GOAL := help
.PHONY: help demo dev check test test-ui replay record image smoke-local plan deploy rollback live smoke-live load evaluate inventory destroy

CONFIRM_FLAG = $(if $(CONFIRM),--confirm $(CONFIRM))

help: ## List commands
	@grep -hE '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F ':.*## ' '{printf "  %-13s %s\n", $$1, $$2}'

web/node_modules: web/package-lock.json
	cd web && npm ci --no-fund --no-audit
	@touch $@

demo: web/node_modules ## Serve the credential-free replay at http://localhost:4173
	cd web && npm run build:replay && npm run preview

dev: web/node_modules ## Run the local API and UI with a scripted model at http://localhost:8000
	cd web && npm run build:app
	uv run python -m devkit.dev_server

check: web/node_modules ## Lint, type-check, test and build everything offline
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy
	uv run pytest
	uv run python scripts/export_replay.py --check
	cd web && npm run check && npm run build:app && npm run build:replay

test-ui: web/node_modules ## Browser checks of all four views, phone to desktop
	cd web && npx playwright install chromium && npm run build:app && npm run build:replay && npx playwright test

replay: ## Regenerate the simulated replay bundle
	uv run python scripts/export_replay.py

record: ## Add the last live smoke run to the demo, scrubbed and marked Recorded
	uv run python scripts/export_replay.py --record

image: ## Build the ARM64 runtime image
	docker build --platform linux/arm64 -t thread-investigator:local .

smoke-local: image ## Check the container contract with a scripted model
	docker build --platform linux/arm64 --target smoke -t thread-investigator:smoke .
	uv run python scripts/smoke_local.py

plan: ## Show AWS resources and costs without creating anything
	uv run python scripts/aws.py plan

deploy: ## Create or update the AWS stack (asks first, costs money)
	uv run python scripts/aws.py deploy $(CONFIRM_FLAG)

rollback: ## Point the runtime at the previous image (asks first)
	uv run python scripts/aws.py rollback $(CONFIRM_FLAG)

live: web/node_modules ## Run the authenticated client against the deployed runtime
	cd web && npm run build:app
	uv run python -m api.main

smoke-live: ## One real investigation plus its trace, audit and isolation checks (costs money)
	uv run python scripts/live_checks.py smoke $(CONFIRM_FLAG)

load: ## Bounded concurrency check. Offline by default, LIVE=1 for AWS (costs money)
	uv run python scripts/live_checks.py load $(if $(LIVE),--live) $(CONFIRM_FLAG)

evaluate: ## Score the 30 labelled cases against Ergo on Bedrock (asks first, costs money)
	uv run python scripts/evaluate.py $(CONFIRM_FLAG)

inventory: ## List this project's AWS resources
	uv run python scripts/aws.py inventory

destroy: ## Delete this project's AWS resources (asks first)
	uv run python scripts/aws.py destroy $(CONFIRM_FLAG)
