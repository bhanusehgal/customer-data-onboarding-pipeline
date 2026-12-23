# Common tasks. On Windows use Git Bash (or run the commands by hand).
PY ?= backend/.venv/bin/python
ifeq ($(OS),Windows_NT)
PY := backend/.venv/Scripts/python
endif

.PHONY: setup api portal test lint eval eval-hybrid data migrate docker

setup:            ## create the venv and install backend + frontend dependencies
	python -m venv backend/.venv
	$(PY) -m pip install -e "backend[dev]"
	cd frontend && npm ci

api:              ## run the API on :8000 (reload on change)
	cd backend && ../$(PY) -m uvicorn app.main:app --reload --port 8000

portal:           ## run the portal on :5173 (proxies /api to :8000)
	cd frontend && npm run dev

test:
	cd backend && ../$(PY) -m pytest

lint:
	cd backend && ../$(PY) -m ruff check app tests ../eval ../data/generator
	cd frontend && npm run lint

data:             ## regenerate the messy sample datasets and ground truth
	$(PY) data/generator/generate.py --scenario all

eval:             ## offline evaluation (heuristic mapper), writes eval/reports/latest.*
	$(PY) eval/run_eval.py

eval-hybrid:      ## evaluation including Claude (costs money; needs `ant auth login` or ANTHROPIC_API_KEY)
	$(PY) eval/run_eval.py --modes heuristic,hybrid

migrate:          ## apply migrations to DB_URL
	cd backend && ../$(PY) -m alembic upgrade head

docker:
	docker compose up --build
