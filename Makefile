.PHONY: install dev build start test sandbox

install:
	python3 -m venv .venv
	.venv/bin/pip install -r requirements.txt
	cd ui && npm ci

# API on :8001 with reload, UI on http://localhost:5000
dev:
	@trap 'kill 0' EXIT; \
	.venv/bin/uvicorn app.main:app --port 8001 --reload --reload-dir app & \
	(cd ui && npm run dev) & \
	wait

build:
	cd ui && npm run build

# One process serving the API and the built UI on http://localhost:8001
start: build
	.venv/bin/uvicorn app.main:app --port 8001

test:
	.venv/bin/python -m pytest -q
	cd ui && npm run build

# The image that tests run in when bubblewrap is not available, such as on a Mac
sandbox:
	docker build -t ai-sdlc-sandbox - < sandbox.Dockerfile
