.PHONY: setup up down logs test e2e loggen tail-parsed

up:            ## start infra + services
	docker compose up -d --build
down:
	docker compose down
logs:
	docker compose logs -f ingest logparser
test:
	cd services/logparser && go test ./...
	cd services/ingest && .venv/bin/python -m pytest -q
e2e:           ## Phase 1 end-to-end: dedupe check + parser throughput (needs `make up`)
	scripts/phase1_e2e.sh
setup:         ## create the ingest test venv
	python3 -m venv services/ingest/.venv && services/ingest/.venv/bin/pip install -q -r services/ingest/requirements-dev.txt
loggen:
	python3 scripts/loggen.py --n 2000
tail-parsed:   ## show parsed events
	docker compose exec redpanda rpk topic consume logs.parsed -f '%v\n' -o start
