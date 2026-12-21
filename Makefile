.PHONY: setup up down logs test e2e loggen tail-parsed demo-setup demo-run demo-check e2e-demo

up:            ## start infra + services
	docker compose up -d --build
down:
	docker compose down
logs:
	docker compose logs -f ingest logparser
test:          ## unit tests: pipeline services + demo shop
	cd services/logparser && go test ./...
	cd services/ingest && .venv/bin/python -m pytest -q
	cd demo/shop/inventory && go test ./...
	cd demo/shop && ../../.work/venv/bin/python -m pytest -q
e2e:           ## Phase 1 end-to-end: dedupe check + parser throughput (needs `make up`)
	scripts/phase1_e2e.sh
setup:         ## create the test venvs (ingest + demo shop)
	python3 -m venv services/ingest/.venv && services/ingest/.venv/bin/pip install -q -r services/ingest/requirements-dev.txt
	$(MAKE) demo-setup
loggen:
	python3 scripts/loggen.py --n 2000
tail-parsed:   ## show parsed events
	docker compose exec redpanda rpk topic consume logs.parsed -f '%v\n' -o start

demo-setup:    ## venv for the demo shop's Python services
	python3 -m venv .work/venv && .work/venv/bin/pip install -q -r demo/shop/requirements.txt
demo-run:      ## run the shop with a bug and summarize its errors: make demo-run BUG=payments-float-fee
	scripts/shop.py run $(BUG)
demo-check:    ## Phase 2: every bug shows its symptoms; hidden tests fail with it, pass without
	scripts/shop.py check
e2e-demo:      ## Phase 2 through the pipeline: one fingerprint per symptom (needs `make up`)
	scripts/phase2_e2e.py
