.PHONY: up down logs test loggen tail-parsed

up:            ## start infra + services
	docker compose up -d --build
down:
	docker compose down
logs:
	docker compose logs -f ingest logparser
test:
	cd services/logparser && go test ./...
	cd services/ingest && python3 -m pytest -q
loggen:
	python3 scripts/loggen.py --n 2000
tail-parsed:   ## show parsed events
	docker compose exec redpanda rpk topic consume logs.parsed -f '%v\n' -o start
