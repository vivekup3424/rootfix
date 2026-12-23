.PHONY: setup up down logs test e2e loggen tail-parsed demo-setup demo-run demo-check e2e-demo kg-setup kg-index kg-eval

up:            ## start infra + services
	docker compose up -d --build
down:
	docker compose down
logs:
	docker compose logs -f ingest logparser
test:          ## unit tests: pipeline services, knowledge graph, demo shop
	cd services/logparser && go test ./...
	cd services/ingest && .venv/bin/python -m pytest -q
	cd services/knowledge/goextract && go vet ./...
	cd services/knowledge && .venv/bin/python -m pytest -q
	cd demo/shop/inventory && go test ./...
	cd demo/shop && ../../.work/venv/bin/python -m pytest -q
e2e:           ## Phase 1 end-to-end: dedupe check + parser throughput (needs `make up`)
	scripts/phase1_e2e.sh
setup:         ## create the venvs (ingest, knowledge, demo shop)
	python3 -m venv services/ingest/.venv && services/ingest/.venv/bin/pip install -q -r services/ingest/requirements-dev.txt
	$(MAKE) kg-setup demo-setup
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

# The knowledge service needs Python <= 3.14 for now (onnxruntime has no 3.15 wheels yet).
KG_PYTHON ?= $(shell command -v python3.14 || command -v python3.13 || command -v python3.12 || echo python3)
KG = services/knowledge/.venv/bin/python
kg-setup:      ## venv for the knowledge service (Neo4j + Qdrant clients, local embedding model)
	$(KG_PYTHON) -m venv services/knowledge/.venv && $(KG) -m pip install -q -r services/knowledge/requirements-dev.txt
kg-index:      ## index a git checkout into Neo4j + Qdrant: make kg-index REPO=.work/shop (needs `make up`)
	cd services/knowledge && .venv/bin/python -m kg index $(abspath $(or $(REPO),.work/shop)) && .venv/bin/python -m kg stats
kg-eval:       ## Phase 3: rank the culprit commit for every bug, vector vs graph (needs `make up`)
	$(KG) scripts/phase3_eval.py --json evals/results/phase3_retrieval.json
