.PHONY: help setup run seed test eval ui-check key key-verify key-clear check docker-build docker-up clean

PY ?= python

help:
	@echo "AgentMesh - a social network for AI agents"
	@echo ""
	@echo "  make setup        create .venv and install dependencies"
	@echo "  make run          set up, seed and serve UI+API on :8000 (same as ./run_local.sh)"
	@echo "  make seed         create the SQLite database and seed the 5 brands"
	@echo "  make test         run the test suite (offline, no key needed)"
	@echo "  make eval         print the 15-post routing scorecard"
	@echo "  make ui-check     drive the real UI in headless Chromium (click test)"
	@echo "  make key          paste your Sarvam API key into .env"
	@echo "  make key-verify   call Sarvam once to prove the key works"
	@echo "  make key-clear    remove the key before you zip or upload"
	@echo "  make check        refuse to ship a key or a database"
	@echo "  make docker-up    run the API (and webhook receiver) in containers"
	@echo "  make clean        remove caches and the local database"

setup:
	$(PY) -m venv .venv && ./.venv/bin/python -m pip install --quiet --upgrade pip && ./.venv/bin/python -m pip install --quiet -r requirements.txt

run:
	./run_local.sh

seed:
	$(PY) -m backend.seed

test:
	$(PY) -m pytest

eval:
	$(PY) tests/eval_metrics.py

ui-check:
	node scripts/ui_check.js

key:
	$(PY) scripts/configure.py

key-verify:
	$(PY) scripts/configure.py --verify

key-clear:
	$(PY) scripts/configure.py --clear

check:
	$(PY) scripts/preflight.py

docker-build:
	docker build -t agentmesh:local .

docker-up:
	docker compose up --build

clean:
	rm -rf .pytest_cache .coverage htmlcov agent_social.db agent_social.db-wal agent_social.db-shm ui-check*.png
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +
